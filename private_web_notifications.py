"""Account-local, opt-in Web Push and notification settings."""
import base64
from contextlib import closing
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from flask import request, render_template, send_from_directory, redirect, url_for, abort, flash
import requests

from food import database

MAX_DEVICES = 10
TEST_INTERVAL = 15
_PROVIDER_HOSTS = {"fcm.googleapis.com", "updates.push.services.mozilla.com"}
_GENERIC_TEST = {"title": "HealthCoach", "body": "Test notification received.", "url": "/"}
REMINDER_KINDS = frozenset({
    "checkin-both", "checkin-weight", "checkin-sleep",
    "meals-both", "meals-breakfast", "meals-lunch",
    "steps-low", "goals-both", "goals-personal", "goals-workout",
})


def _decode(value, size):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+={0,2}", value):
        raise ValueError("Invalid subscription key.")
    decoded = base64.urlsafe_b64decode(value.rstrip("=") + "=" * (-len(value.rstrip("=")) % 4))
    if len(decoded) != size:
        raise ValueError("Invalid subscription key.")
    return decoded


def _encode(value):
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _endpoint(value):
    if not isinstance(value, str) or len(value) > 2048 or not re.fullmatch(r"https://[A-Za-z0-9.-]+/[A-Za-z0-9_./~%+:-]+", value):
        raise ValueError("Invalid push endpoint.")
    parts = urlsplit(value)
    host = parts.hostname
    if (host not in _PROVIDER_HOSTS and not (host and host.endswith(".push.apple.com"))) or parts.netloc != host:
        raise ValueError("Unsupported push provider.")
    return value


def validate_subscription(data):
    if not isinstance(data, dict) or not isinstance(data.get("keys"), dict):
        raise ValueError("Invalid subscription.")
    endpoint = _endpoint(data.get("endpoint"))
    public = _decode(data["keys"].get("p256dh"), 65)
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public)
    auth = _decode(data["keys"].get("auth"), 16)
    return {"endpoint": endpoint, "keys": {"p256dh": _encode(public), "auth": _encode(auth)}}


def _device_id(endpoint):
    return hashlib.sha256(endpoint.encode()).hexdigest()


@dataclass(frozen=True)
class PushConfig:
    private_key: str = field(repr=False)
    subject: str
    path: Path
    public_key: str = field(init=False)
    cipher: Fernet = field(init=False, repr=False)

    def __post_init__(self):
        raw = _decode(self.private_key, 32)
        key = ec.derive_private_key(int.from_bytes(raw, "big"), ec.SECP256R1())
        object.__setattr__(self, "private_key", _encode(raw))
        object.__setattr__(self, "public_key", _encode(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)))
        object.__setattr__(self, "cipher", Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"HealthCoach push storage v1\0"+raw).digest())))
        object.__setattr__(self, "path", Path(self.path))

    def connect(self, mode="ro"):
        # This intentionally bypasses the shared-catalog connection. Only the
        # current account's existing database is opened, never the peer's.
        return sqlite3.connect(self.path.resolve().as_uri()+"?mode="+mode, uri=True, timeout=3)


def configuration(env):
    key = env.get("HEALTH_WEB_PUSH_PRIVATE_KEY", "").strip()
    if not key:
        return None
    try:
        from pywebpush import webpush  # validate dependency only when enabled
        return PushConfig(key, "https://"+env["HEALTH_PRIVATE_WEB_HOST"], database.DATABASE_PATH)
    except (ImportError, KeyError, ValueError, TypeError):
        # Don't take the main application offline for an optional integration.
        return None


class _NoRedirectSession(requests.Session):
    def request(self, method, url, **kwargs):
        _endpoint(url)
        kwargs["allow_redirects"] = False
        return super().request(method, url, **kwargs)


def deliver_test(config, subscription):
    return _deliver(config, subscription, _GENERIC_TEST, ttl=60)


def deliver_reminder(config, subscription, kind):
    if kind not in REMINDER_KINDS:
        raise ValueError("Unknown reminder message.")
    return _deliver(config, subscription, {"kind": kind}, ttl=600)


def _deliver(config, subscription, payload, ttl):
    from pywebpush import webpush, WebPushException
    subscription = validate_subscription(subscription)
    with _NoRedirectSession() as client:
        try:
            response = webpush(subscription, json.dumps(payload), vapid_private_key=config.private_key,
                               vapid_claims={"sub": config.subject}, ttl=ttl, timeout=8,
                               requests_session=client, verbose=False)
            return response.status_code
        except WebPushException as exc:
            return exc.response.status_code if exc.response is not None else 502


def _table_exists(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='web_push_devices'").fetchone())


def _row(conn, device):
    if not _table_exists(conn):
        return None
    return conn.execute("SELECT encrypted_subscription,last_test FROM web_push_devices WHERE device=?",(device,)).fetchone()


def _save(config, device, subscription):
    encrypted = config.cipher.encrypt(json.dumps(subscription, separators=(",", ":")).encode())
    with closing(config.connect("rw")) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS web_push_devices (device TEXT PRIMARY KEY, encrypted_subscription BLOB NOT NULL, last_test INTEGER NOT NULL DEFAULT 0)")
        if _row(conn,device) is None and conn.execute("SELECT count(*) FROM web_push_devices").fetchone()[0] >= MAX_DEVICES:
            return False
        # Idempotent enable retains the send cooldown.
        conn.execute("INSERT INTO web_push_devices(device,encrypted_subscription) VALUES (?,?) ON CONFLICT(device) DO UPDATE SET encrypted_subscription=excluded.encrypted_subscription",(device,encrypted))
        return True


def _remove(config, device):
    with closing(config.connect("rw")) as conn, conn:
        if _table_exists(conn):
            conn.execute("DELETE FROM web_push_devices WHERE device=?",(device,))


def _reserve_test(config, device):
    with closing(config.connect("rw")) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        row = _row(conn,device)
        if row is None:
            return None,404
        now = int(time.time())
        if now - row[1] < TEST_INTERVAL:
            return None,429
        try:
            subscription = validate_subscription(json.loads(config.cipher.decrypt(row[0])))
        except (InvalidToken, ValueError, TypeError):
            conn.execute("DELETE FROM web_push_devices WHERE device=?",(device,))
            return None,410
        conn.execute("UPDATE web_push_devices SET last_test=? WHERE device=?",(now,device))
        return subscription,200


def register_notification_routes(app, config):
    @app.get("/notification-worker.js")
    def notification_worker():
        return send_from_directory(app.static_folder, "notification_worker.js", mimetype="application/javascript")

    @app.get("/settings/notifications")
    def notification_settings():
        from private_web_reminders import RULES, load_schedule
        schedule = None
        if config:
            try:
                schedule = load_schedule(config)
            except (sqlite3.Error, OSError):
                pass
        return render_template("notification_settings.html", push_public_key=config.public_key if config else "",
                               reminder_rules=RULES, reminder_schedule=schedule)

    @app.post("/settings/notifications/schedule")
    def notification_schedule():
        if config is None:
            abort(503, "Notifications are not configured.")
        from private_web_reminders import RULES, save_schedule
        try:
            schedule = {}
            for rule in RULES:
                enabled = request.form.get(rule+"-enabled")
                if enabled not in (None,"yes"):
                    raise ValueError("Invalid reminder choice.")
                schedule[rule] = (enabled=="yes",request.form.get(rule+"-time"))
            save_schedule(config,schedule)
        except ValueError:
            abort(400,"Choose a valid reminder time.")
        except (sqlite3.Error,OSError):
            abort(503,"Reminder settings are temporarily unavailable.")
        flash("Reminder schedule saved.","success")
        return redirect(url_for("notification_settings"),code=303)

    @app.post("/settings/notifications/<action>")
    def notification_action(action):
        # Login, HTTPS and CSRF run in the main private-app guard.
        if action not in ("enable","disable","status","test"):
            return {"error":"Unknown notification action."},404
        if config is None:
            return {"error":"Notifications are not configured."},503
        try:
            incoming = json.loads(request.form.get("subscription",""))
            if not isinstance(incoming,dict):
                raise ValueError()
            endpoint = _endpoint(incoming.get("endpoint"))
            device = _device_id(endpoint)
            if action == "enable":
                subscription = validate_subscription(incoming)
        except (ValueError,TypeError):
            return {"error":"Invalid notification subscription."},400
        try:
            if action == "enable":
                if not _save(config,device,subscription):
                    return {"error":"Too many devices. Disable an old device first."},409
                return {"enabled":True}
            if action == "disable":
                _remove(config,device)
                return {"enabled":False}
            if action == "status":
                with closing(config.connect()) as conn:
                    return {"enabled":_row(conn,device) is not None}
            subscription,status = _reserve_test(config,device)
            if status != 200:
                messages={404:"Enable notifications on this device first.",410:"Subscription expired. Enable again.",429:"Wait a few seconds before trying again."}
                return {"error":messages[status]},status
            try:
                status = deliver_test(config,subscription)
            except Exception:
                # Transport exceptions may contain confidential push URLs.
                return {"error":"The push service is unavailable. Try again later."},502
            if status in (404,410):
                _remove(config,device)
                return {"error":"Subscription expired. Enable again."},410
            if status not in (200,201,202):
                return {"error":"The push service did not accept the test."},502
            return {"accepted":True}
        except (sqlite3.Error, OSError):
            return {"error":"Notification settings are temporarily unavailable."},503
