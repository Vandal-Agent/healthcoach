"""Private single-user mobile interface. No bot polling or scheduler of its own."""
from collections import OrderedDict
from datetime import datetime, timedelta
from math import isfinite
import re
from secrets import token_urlsafe, compare_digest
from threading import RLock
from time import monotonic
from zoneinfo import ZoneInfo

from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from food import finder, ledger, goals
from food.daily_coaching import calorie_range, nutrient_summary, DAILY_PROTEIN_GOAL_G

MEALS = ("before breakfast", "breakfast", "school snack", "lunch", "afternoon snack", "dinner", "dessert")
CORE = ("breakfast", "lunch", "dinner", "afternoon snack")
PACIFIC = ZoneInfo("America/Los_Angeles")


def create_app(*, secret, password_hash, metrics, sync=None, today=None,
               secure=True, mutation_lock=None, sync_status=None, preview=False,
               record_health=None, health_lock=None):
    if not isinstance(secret, str) or len(secret) < 32 or not isinstance(password_hash, str) or not password_hash.startswith(("scrypt:", "pbkdf2:")):
        raise ValueError("Private HealthCoach requires an independent secret and password hash.")
    if sync is not None and secure and mutation_lock is None:
        raise ValueError("Production food mutations require a shared bot mutation lock.")
    if record_health is not None and secure and (health_lock is None or mutation_lock is None):
        raise ValueError("Production health mutations require shared bot and health locks.")
    health_lock = health_lock or RLock()
    app = Flask(__name__, template_folder="web_templates", static_folder="web_static")
    app.config.update(SECRET_KEY=secret, SESSION_COOKIE_SECURE=secure,
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Strict",
        SESSION_COOKIE_NAME="healthcoach_private", PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
        SESSION_REFRESH_EACH_REQUEST=False, MAX_CONTENT_LENGTH=16*1024)
    today = today or (lambda: datetime.now(PACIFIC).date())
    mutation_lock = mutation_lock or RLock()
    tokens = OrderedDict()
    token_lock = RLock()
    active_sessions = OrderedDict()
    failed_logins = []
    login_lock = RLock()

    def selected_day(value=None):
        current = today()
        value = value or current.isoformat()
        if value not in (current.isoformat(), (current-timedelta(days=1)).isoformat()):
            abort(400, "Choose today or yesterday. Refresh if the date changed.")
        return datetime.strptime(value, "%Y-%m-%d").date()

    def csrf():
        if "csrf" not in session:
            session["csrf"] = token_urlsafe(32)
        return session["csrf"]

    def verify_csrf():
        received = request.form.get("csrf", "")
        expected = session.get("csrf", "")
        if not expected or not compare_digest(received, expected):
            abort(400, "This form expired. Reopen the page.")

    def issue(binding):
        with token_lock:
            now = monotonic()
            while tokens and (len(tokens) >= 2000 or next(iter(tokens.values()))[2] < now):
                tokens.popitem(last=False)
            token = token_urlsafe(32)
            tokens[token] = (session["sid"], binding, now + 900)
            return token

    def consume(binding):
        with token_lock:
            value = tokens.pop(request.form.get("action", ""), None)
        if not value or value[:2] != (session["sid"], binding) or value[2] < monotonic():
            abort(409, "This action expired or was already submitted. Refresh the page.")

    def ready(food):
        return food and food.get("verification_source") != "archived_user_food" and food.get("calories") is not None and food.get("active_nutrition_version_id")

    def search_query():
        query = request.form.get("query", "").strip()[:150]
        if len(query) == 1:
            abort(400, "Search for at least two characters.")
        return query

    def amount():
        try:
            q = float(request.form.get("quantity", ""))
        except ValueError:
            abort(400, "Enter a number of servings.")
        if not isfinite(q) or not 0 < q <= 100:
            abort(400, "Enter a serving amount between 0 and 100.")
        return q

    def meal_value(value):
        if value not in MEALS:
            abort(400, "Choose a meal.")
        return value

    def entry_for(day, entry_id):
        result = next((e for e in ledger.list_food_entries(entry_date=day) if e["food_entry_id"] == entry_id), None)
        if result is None:
            abort(404, "That food entry does not belong to this date.")
        return result

    def fingerprint(entry):
        return (entry["food_entry_id"], entry["quantity"], entry["meal_category"], entry["nutrition_version_id"], entry["updated_at"])

    def sync_after(day):
        try:
            sync(day)
        except Exception:
            # The ledger already committed. Never repeat the mutation just to retry Sheets.
            flash("Saved to HealthCoach. Tracker synchronization needs attention.", "warning")
        else:
            flash("Food log updated.", "success")

    @app.context_processor
    def common():
        return {"csrf":csrf, "preview":preview, "writable":sync is not None, "meals":MEALS,
                "health_writable":record_health is not None,
                "fmt":lambda x: "Not recorded" if x is None else f"{float(x):,.1f}".rstrip("0").rstrip(".")}

    @app.before_request
    def protect():
        if request.routing_exception is not None:
            return "Invalid request.", request.routing_exception.code
        if secure and not request.is_secure:
            return "Use the private HTTPS address.", 400
        if request.endpoint in ("static", "manifest", "login"):
            if request.method == "POST":
                verify_csrf()
            return
        with login_lock:
            expires = active_sessions.get(session.get("sid"), 0)
        if expires <= monotonic():
            session.clear()
            return redirect(url_for("login"))
        if request.method == "POST":
            verify_csrf()

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store, private"
        response.headers["Pragma"] = "no-cache"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self'; style-src 'self'; script-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'"
        if secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.route("/login", methods=["GET","POST"])
    def login():
        if request.method == "POST":
            with login_lock:
                now = monotonic()
                failed_logins[:] = [t for t in failed_logins if now-t < 300]
                if len(failed_logins) >= 8:
                    abort(429, "Too many sign-in attempts. Try again in five minutes.")
                password = request.form.get("password", "")
                if len(password) > 512 or not check_password_hash(password_hash, password):
                    failed_logins.append(now)
                    return render_template("login.html", error="Incorrect password."), 401
                failed_logins.clear()
                active_sessions.pop(session.get("sid"), None)
                while active_sessions and (len(active_sessions) >= 32 or next(iter(active_sessions.values())) <= now):
                    active_sessions.popitem(last=False)
                session.clear()
                session.permanent = True
                session["sid"] = token_urlsafe(32)
                active_sessions[session["sid"]] = now + 12*3600
                csrf()
            return redirect(url_for("home"), code=303)
        return render_template("login.html", error=None)

    @app.post("/logout")
    def logout():
        sid = session.get("sid")
        with login_lock:
            active_sessions.pop(sid, None)
        with token_lock:
            for token in [t for t,v in tokens.items() if v[0] == sid]:
                tokens.pop(token)
        session.clear()
        return redirect(url_for("login"), code=303)

    @app.get("/manifest.webmanifest")
    def manifest():
        return {"name":"HealthCoach", "short_name":"HealthCoach", "start_url":"/", "display":"standalone",
                "background_color":"#f4f7f3", "theme_color":"#123c33",
                "icons":[{"src":"/web_static/icon.svg","sizes":"any","type":"image/svg+xml","purpose":"any"},
                         {"src":"/web_static/icon.png","sizes":"192x192","type":"image/png"}]}

    @app.get("/")
    def home():
        day = selected_day(request.args.get("day"))
        entries = ledger.list_food_entries(entry_date=day)
        calories, incomplete_cal = nutrient_summary(entries, "calories")
        protein, incomplete_protein = nutrient_summary(entries, "protein_g")
        groups = [(meal, [e for e in entries if e["meal_category"] == meal]) for meal in MEALS]
        try:
            readings = metrics(day) or {}
        except Exception:
            readings = {}
        try:
            low, high = calorie_range(goals.get_latest_weight_goal_calculation())
        except Exception:
            low, high = None, None
        return render_template("home.html", day=day, current=today(), previous=today()-timedelta(days=1),
            calories=calories, protein=protein, incomplete=incomplete_cal or incomplete_protein,
            groups=groups, readings=readings, low=low, high=high, protein_goal=DAILY_PROTEIN_GOAL_G,
            sync_text=sync_status() if sync_status else None)

    def health_readings(day):
        try:
            return metrics(day) or {}
        except Exception:
            abort(503, "Health Tracker is unavailable. Try again shortly.")

    def health_value(kind, raw):
        raw = raw.strip()
        if kind == "sleep":
            match = re.fullmatch(r"(\d{1,2}):(\d{1,2})", raw)
            if match:
                hours, minutes = map(int, match.groups())
                if minutes < 60 and 0 < hours + minutes/60 <= 24:
                    return f"{hours}:{minutes:02d}"
            else:
                try:
                    hours = float(raw)
                    if isfinite(hours) and 0 < hours <= 24:
                        return raw
                except (ValueError, OverflowError):
                    pass
            abort(400, "Enter sleep as hours:minutes (for example 7:15), or decimal hours.")
        try:
            weight = float(raw)
            if isfinite(weight) and 50 <= weight <= 700:
                return weight
        except (ValueError, OverflowError):
            pass
        abort(400, "Enter weight in pounds between 50 and 700.")

    def health_binding(day, kind, readings):
        key = "sleep_hours" if kind == "sleep" else "weight"
        return ("health", str(day), kind, readings.get(key))

    @app.get("/health")
    def health():
        if record_health is None:
            abort(403, "Manual health entry is not enabled.")
        day = today()
        readings = health_readings(day)
        actions = {kind: issue(health_binding(day, kind, readings)) for kind in ("sleep","weight")}
        sleep = readings.get("sleep_hours")
        sleep_text = "Not recorded"
        if sleep is not None:
            minutes = round(sleep * 60)
            sleep_text = f"{minutes // 60}h {minutes % 60:02d}m"
        return render_template("health.html", day=day, readings=readings, actions=actions, sleep_text=sleep_text)

    @app.post("/health/<kind>")
    def save_health(kind):
        if record_health is None:
            abort(403, "Manual health entry is not enabled.")
        if kind not in ("sleep","weight"):
            abort(404)
        day = today()
        if request.form.get("day") != str(day):
            abort(409, "The date changed. Reopen Health before recording a value.")
        value = health_value(kind, request.form.get("value",""))
        with mutation_lock, health_lock:
            if today() != day:
                abort(409, "The date changed. Reopen Health before recording a value.")
            readings = health_readings(day)
            consume(health_binding(day, kind, readings))
            try:
                ok, message = record_health(day, kind, value)
            except Exception:
                abort(503, "Could not confirm the health entry. Check the current value before retrying.")
            if not ok:
                abort(409, "The value could not be saved. Reopen Health and try again.")
            flash(message, "success")
        return redirect(url_for("health"), code=303)

    @app.route("/add", methods=["GET", "POST"])
    def add():
        day = selected_day(request.values.get("day"))
        meal = meal_value(request.values.get("meal", "breakfast"))
        if sync is None:
            abort(403, "Logging is disabled until safe synchronization is configured.")
        if request.method == "POST" and request.form.get("action"):
            try:
                food_id = int(request.form["food_id"])
            except (KeyError, ValueError):
                abort(400, "Choose a saved food.")
            q = amount()
            with mutation_lock:
                food = finder.get_food_location(food_id)
                if not ready(food):
                    abort(409, "This food no longer has active nutrition. Choose another.")
                consume(("add", str(day), meal, food_id, food["active_nutrition_version_id"]))
                ledger.add_food_entry(entry_date=day, meal_category=meal, food_id=food_id,
                    quantity=q, logging_source="manual", nutrition_version_id=food["active_nutrition_version_id"])
                sync_after(day)
            return redirect(url_for("home", day=day), code=303)
        query = search_query()
        if query:
            foods = [(f,1.0) for f in finder.search_food_locations(query,limit=30) if ready(f)]
        else:
            foods = []
            for favorite in ledger.list_food_favorites():
                m = favorite["meal_category"]
                if m == meal or (meal == "afternoon snack" and m in ("before breakfast","school snack","dessert")):
                    food = finder.get_food_location(favorite["food_id"])
                    if ready(food):
                        foods.append((food, float(favorite["quantity"])))
        cards = [(f,q,issue(("add",str(day),meal,f["food_id"],f["active_nutrition_version_id"]))) for f,q in foods]
        return render_template("add.html", day=day, meal=meal, query=query, cards=cards)

    @app.route("/entry/<int:entry_id>", methods=["GET","POST"])
    def entry(entry_id):
        day = selected_day(request.args.get("day"))
        if sync is None:
            abort(403, "Editing is disabled until safe synchronization is configured.")
        with mutation_lock:
            existing = entry_for(day, entry_id)
            binding = ("entry",str(day),fingerprint(existing))
            if request.method == "POST":
                op = request.form.get("operation")
                if op == "edit":
                    q = amount()
                    meal = meal_value(request.form.get("meal"))
                elif op != "delete" or request.form.get("confirm") != "yes":
                    abort(400, "Confirm deletion first.")
                consume(binding)
                if op == "edit":
                    ledger.update_food_entry(entry_id, quantity=q, meal_category=meal)
                else:
                    ledger.delete_food_entry(entry_id)
                sync_after(day)
                return redirect(url_for("home",day=day),code=303)
            token = issue(binding)
        return render_template("entry.html", day=day, entry=existing, action=token)

    @app.route("/library", methods=["GET","POST"])
    def library_view():
        kind = request.values.get("kind","library")
        if kind not in ("library","pantry"):
            abort(400)
        query = search_query()
        foods = finder.search_food_locations(query,limit=150) if query else finder.list_food_locations()
        foods = [f for f in foods if f.get("verification_source") != "archived_user_food" and (kind=="library" or f.get("pantry_count"))]
        return render_template("library.html", kind=kind, query=query, foods=foods)

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(409)
    @app.errorhandler(429)
    def error(exc):
        return render_template("error.html", message=exc.description), exc.code

    return app
