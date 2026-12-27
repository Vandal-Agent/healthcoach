"""Explicit per-process storage and fail-closed configuration for additional accounts."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat

LEGACY_ROOT = Path("/home/vandal/bots/healthcoach")
SOURCE_ROOT = Path(__file__).resolve().parent


def _value(env, name):
    value = env.get(name, "")
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing configuration: {name}")
    return value.strip()


def storage_root(default, env=None):
    env = os.environ if env is None else env
    mode = env.get("HEALTH_INSTANCE_MODE", "legacy")
    if mode == "legacy":
        if env.get("HEALTH_INSTANCE_ROOT"):
            raise ValueError("Explicit instance storage requires isolated mode.")
        return Path(default)
    if mode != "isolated":
        raise ValueError("Invalid instance mode.")
    raw = Path(_value(env, "HEALTH_INSTANCE_ROOT"))
    if not raw.is_absolute() or raw.resolve() != raw:
        raise ValueError("Instance root must be an absolute, non-symlink path.")
    if any(raw.is_relative_to(p) or p.is_relative_to(raw)
           for p in (LEGACY_ROOT, SOURCE_ROOT)):
        raise ValueError("Instance data cannot overlap the legacy or source tree.")
    if not raw.is_dir():
        raise ValueError("Instance root must already exist.")
    metadata = raw.stat()
    if metadata.st_uid != os.getuid() or stat.S_IMODE(metadata.st_mode) & 0o077:
        raise ValueError("Instance root must be private and owned by the service user.")
    # Reject redirected data paths (including SQLite sidecars and backup directories).
    for name in ("data", "logs", "backups", "goals.json"):
        path = raw / name
        if path.is_symlink() or (path.exists() and not path.resolve().is_relative_to(raw)):
            raise ValueError("Instance storage must not contain redirects.")
        if path.is_dir():
            for child in path.rglob("*"):
                if child.is_symlink():
                    raise ValueError("Instance storage must not contain symlinks.")
    return raw


def daily_protein_goal(env=None):
    env = os.environ if env is None else env
    value = env.get("HEALTH_DAILY_PROTEIN_GOAL_G", "130")
    if env.get("HEALTH_INSTANCE_MODE") == "isolated":
        value = _value(env, "HEALTH_DAILY_PROTEIN_GOAL_G")
    if not re.fullmatch(r"[0-9]{2,3}", value) or not 30 <= int(value) <= 250:
        raise ValueError("Daily protein target must be an approved whole number from 30 to 250.")
    return int(value)


@dataclass(frozen=True)
class IsolatedConfig:
    root: Path
    port: int
    telegram: bool


def validate_isolated(env):
    """Validate before importing bot code, opening databases or listening."""
    if _value(env, "HEALTH_INSTANCE_MODE") != "isolated":
        raise ValueError("Isolated mode is required.")
    root = storage_root(LEGACY_ROOT, env)
    key = Path(_value(env, "HEALTH_GOOGLE_JSON_PATH"))
    expected = _value(env, "HEALTH_GOOGLE_SERVICE_ACCOUNT_EMAIL")
    if not key.is_absolute() or not key.is_file() or key.is_symlink():
        raise ValueError("Missing separate Google credential file.")
    if stat.S_IMODE(key.stat().st_mode) & 0o077:
        raise ValueError("Separate Google credential must not be group/world readable.")
    try:
        with key.open() as stream:
            email = json.load(stream).get("client_email")
    except (OSError, ValueError, AttributeError) as exc:
        raise ValueError("Invalid Google credential file.") from exc
    if email != expected:
        raise ValueError("Google service account identity does not match.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,}", _value(env,"HEALTH_GOOGLE_SHEET_ID")):
        raise ValueError("An explicit spreadsheet ID is required.")
    if _value(env,"HEALTH_PRIVATE_WEB_ENABLED") != "1":
        raise ValueError("Private web must be enabled.")
    host = _value(env,"HEALTH_PRIVATE_WEB_HOST")
    if not re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?",host) or "." not in host or host.lower() == "healthcoach.tcpbotlab.com":
        raise ValueError("A separate private HTTPS hostname is required.")
    raw_port = _value(env,"HEALTH_PRIVATE_WEB_PORT")
    if not raw_port.isascii() or not raw_port.isdecimal():
        raise ValueError("Invalid separate private web port.")
    port = int(raw_port)
    if not 1024 <= port <= 65535 or port in (5000,5080):
        raise ValueError("Choose an unused dedicated port, not the legacy ports.")
    secret = _value(env,"HEALTH_PRIVATE_WEB_SECRET")
    password_hash = _value(env,"HEALTH_PRIVATE_WEB_PASSWORD_HASH")
    token = _value(env,"HEALTH_SYNC_TOKEN")
    if len(secret) < 32 or not password_hash.startswith(("scrypt:","pbkdf2:")):
        raise ValueError("Separate private web credentials are required.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}",token) or token == secret:
        raise ValueError("A unique high-entropy sync token is required.")
    telegram_flag = _value(env,"HEALTH_TELEGRAM_ENABLED")
    if telegram_flag not in ("0","1"):
        raise ValueError("Telegram must be explicitly enabled or disabled.")
    telegram = telegram_flag == "1"
    if telegram:
        _value(env,"HEALTH_TELEGRAM_TOKEN")
        if not re.fullmatch(r"[0-9]+", _value(env,"HEALTH_CHAT_ID")):
            raise ValueError("Separate private Telegram chat ID required.")
    elif env.get("HEALTH_TELEGRAM_TOKEN") or env.get("HEALTH_CHAT_ID"):
        raise ValueError("Do not load Telegram credentials when disabled.")
    daily_protein_goal(env)
    return IsolatedConfig(root, port, telegram)
