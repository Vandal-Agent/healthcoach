"""Private single-user mobile interface. No bot polling or scheduler of its own."""
from collections import OrderedDict
from datetime import datetime, timedelta
from math import isfinite
import os
import re
from secrets import token_urlsafe, compare_digest
from threading import RLock
from time import monotonic
from zoneinfo import ZoneInfo

from flask import Flask, abort, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash

from food import finder, ledger, goals
from food.daily_coaching import calorie_range, nutrient_summary, number, DAILY_PROTEIN_GOAL_G

MEALS = ("before breakfast", "breakfast", "school snack", "lunch", "afternoon snack", "dinner", "dessert")
CORE = ("breakfast", "lunch", "dinner", "afternoon snack")
PACIFIC = ZoneInfo("America/Los_Angeles")


def create_app(*, secret, password_hash, metrics, sync=None, today=None,
               secure=True, mutation_lock=None, sync_status=None, preview=False,
               record_health=None, health_lock=None, photo_reader=None, barcode_lookup=None,
               report_reader=None, restaurant_search=None, restaurant_photo=None,
               online_food_candidates=None, online_food_detail=None,
               health_sync_handler=None, health_sync_token=None, body_composition_reader=None,
               together_config=None, yesterday_sync_status=None, activity_receipts=None,
               notification_config=None):
    if not isinstance(secret, str) or len(secret) < 32 or not isinstance(password_hash, str) or not password_hash.startswith(("scrypt:", "pbkdf2:")):
        raise ValueError("Private HealthCoach requires an independent secret and password hash.")
    if sync is not None and secure and mutation_lock is None:
        raise ValueError("Production food mutations require a shared bot mutation lock.")
    if record_health is not None and secure and (health_lock is None or mutation_lock is None):
        raise ValueError("Production health mutations require shared bot and health locks.")
    if health_sync_handler is not None or health_sync_token is not None:
        if (not secure or not callable(health_sync_handler) or
                not isinstance(health_sync_token, str) or
                not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", health_sync_token) or
                health_sync_token == secret or health_lock is None or mutation_lock is None):
            raise ValueError("Health sync requires HTTPS, a separate token and shared locks.")
    health_lock = health_lock or RLock()
    app = Flask(__name__, template_folder="web_templates", static_folder="web_static")
    from private_web_photo import MemoryUploadRequest, MAX_PHOTO_BODY, register_photo_routes
    app.request_class = MemoryUploadRequest
    if sync is None:
        photo_reader = None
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

    from private_web_history import parse_history_day, register_history_routes
    register_history_routes(app, today=today)

    def selected_day(value=None):
        current = today()
        return parse_history_day(current.isoformat() if value is None else value, current)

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
                "health_writable":record_health is not None, "photo_enabled":photo_reader is not None,
                "shared_household":bool(os.environ.get("HEALTH_SHARED_CATALOG_PATH","").strip()),
                "together_enabled":together_config is not None, "composition_enabled":body_composition_reader is not None,
                "fmt":lambda x: "Not recorded" if x is None else f"{float(x):,.1f}".rstrip("0").rstrip(".")}

    @app.before_request
    def protect():
        if request.routing_exception is not None:
            return "Invalid request.", request.routing_exception.code
        if request.endpoint in ("together_peer","competition_peer") and together_config is not None:
            return  # Exact endpoint enforces local HTTP, independent token and opt-in.
        if secure and not request.is_secure:
            return "Use the private HTTPS address.", 400
        if request.endpoint == "isolated_health_webhook" and health_sync_handler is not None:
            return  # The exact POST route checks its own bearer credential.
        if request.endpoint in ("static", "manifest", "login", "notification_worker"):
            if request.method == "POST":
                verify_csrf()
            return
        with login_lock:
            expires = active_sessions.get(session.get("sid"), 0)
        if expires <= monotonic():
            session.clear()
            return redirect(url_for("login"))
        if request.method == "POST":
            if ((request.endpoint == "photo_upload" and photo_reader is not None) or
                    (request.endpoint == "restaurant_photo" and restaurant_photo is not None)):
                request.max_content_length = MAX_PHOTO_BODY
                request.max_form_parts = 8
            verify_csrf()

    if health_sync_handler is not None:
        @app.post("/webhook", endpoint="isolated_health_webhook")
        def isolated_health_webhook():
            supplied = request.headers.get("Authorization", "")
            if not compare_digest(supplied.encode("utf-8"), ("Bearer " + health_sync_token).encode("ascii")):
                return {"status": "unauthorized"}, 401
            request.max_content_length = 16 * 1024
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict) or not payload:
                return {"status": "invalid_json"}, 400
            with mutation_lock, health_lock:
                return health_sync_handler()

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
                forget_photo(session.get("sid"))
                forget_restaurant(session.get("sid"))
                forget_online(session.get("sid"))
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
        forget_photo(sid)
        forget_restaurant(sid)
        forget_online(sid)
        session.clear()
        return redirect(url_for("login"), code=303)

    @app.get("/manifest.webmanifest")
    def manifest():
        return {"name":"HealthCoach", "short_name":"HealthCoach", "start_url":"/", "display":"standalone",
                "background_color":"#f4f7f3", "theme_color":"#123c33",
                "icons":[{"src":"/web_static/icon.svg","sizes":"any","type":"image/svg+xml","purpose":"any"},
                         {"src":"/web_static/icon.png","sizes":"192x192","type":"image/png"}]}

    @app.get("/food")
    def food_home():
        return home()

    @app.get("/food/tools")
    def food_tools():
        return render_template("food_tools.html", day=selected_day(request.args.get("day")))

    @app.get("/log-food")
    def log_food():
        return render_template("log_food.html", day=selected_day(request.args.get("day")))

    @app.get("/inputs")
    def daily_inputs():
        if request.args.get("section") == "workout":
            return redirect(url_for("exercise_home")+"#workout")
        return home()

    @app.get("/find")
    def find_tools():
        from private_web_find import tool_groups
        goal_names = []
        if together_config is not None:
            try:
                from food.competition import load_settings, week_start
                goal_names = [g["name"] for g in load_settings(week_start(today()))["goals"]]
            except Exception:
                pass
        query = request.args.get("q", "").strip()[:100]
        groups = tool_groups(query, writable=sync is not None, health=record_health is not None,
                             competition=together_config is not None, photo=photo_reader is not None,
                             composition=body_composition_reader is not None, goals=goal_names,
                             reports=report_reader is not None)
        return render_template("find_tools.html", groups=groups, query=query)

    @app.get("/exercise")
    def exercise_home():
        return home()

    from private_web_notifications import register_notification_routes
    register_notification_routes(app, notification_config)

    @app.get("/settings")
    def navigation_settings():
        return render_template("navigation_settings.html", goal_editor_available=sync is not None and report_reader is not None)

    @app.get("/")
    def home():
        day = today() if request.endpoint == "daily_inputs" else selected_day(request.args.get("day"))
        entries = ledger.list_food_entries(entry_date=day)
        def totals(rows, key):
            amount, incomplete = nutrient_summary(rows, key)
            known = any(number(e.get(key)) is not None for e in rows)
            return {"value": amount if known else None, "partial": incomplete, "logged": bool(rows)}

        from private_web_meal_targets import dashboard_meal_targets
        meal_progress, meal_targets_available = dashboard_meal_targets(entries)
        calories = totals(entries, "calories")
        protein = totals(entries, "protein_g")
        groups = []
        for meal in MEALS:
            meal_entries = [e for e in entries if e["meal_category"] == meal]
            groups.append((meal, meal_entries, totals(meal_entries, "calories")))
        metrics_available = True
        try:
            readings = metrics(day) or {}
        except Exception:
            metrics_available = False
            readings = {}
        steps = number(readings.get("steps"))
        weight = number(readings.get("weight"))
        if weight is not None and not 50 <= weight <= 700:
            weight = None
        try:
            low, high = calorie_range(goals.get_latest_weight_goal_calculation())
        except Exception:
            low, high = None, None
        from private_web_game import game_state
        game = game_state(day,today(),entries,readings.get("_game_readings",readings),sync is not None,issue)
        competition_card = None
        activity = set()
        input_goals = []
        input_actions = {}
        goals_available = False
        if together_config is not None:
            from food.competition import START, daily_points, load_settings, get_checkoffs, week_start, stretch_for_day, ACTIVITIES, _auto
            if day >= START:
                try:
                    checkoffs = set(get_checkoffs(day,day).get(day,set()))
                    activity = checkoffs & ACTIVITIES.keys()
                    if game and game["strength"] and game["strength"]["completed"]:
                        activity.add("home_strength")
                    settings = load_settings(week_start(day))
                    parts = daily_points(entries,readings.get("_game_readings",readings), settings["targets"],activity)
                    for goal in settings["goals"]:
                        key = "goal:"+goal["id"]
                        checked = key in checkoffs if goal["source"]=="manual" else _auto(goal["source"],activity,parts)
                        input_goals.append({**goal,"checked":checked,"key":key})
                        if request.endpoint=="daily_inputs" and sync is not None and goal["source"]=="manual":
                            input_actions[key]=issue(("competition-check",str(day),key,checked))
                    if request.endpoint=="exercise_home" and day==today() and sync is not None:
                        for key in ACTIVITIES:
                            if key!="home_strength":
                                input_actions[key]=issue(("competition-check",str(day),key,key in activity))
                    goals_available=True
                    competition_card = {"parts":parts,"total":sum(x for x in parts if x is not None),
                                        "stretch":stretch_for_day(day)}
                except Exception:
                    competition_card = {"parts":[None]*5,"total":None,"stretch":stretch_for_day(day)}
        # Explicit dates and old tools links retain the existing detailed view.
        if request.endpoint == "daily_inputs":
            template = "daily_inputs.html"
        elif request.endpoint == "exercise_home":
            template = "exercise_home.html"
        elif request.endpoint == "food_home" or request.args.get("day") is not None or request.args.get("tools") is not None:
            template = "home.html"
        else:
            template = "landing.html"
        actions = {}
        if request.endpoint == "daily_inputs" and record_health is not None and metrics_available:
            actions = {kind:issue(health_binding(day,kind,readings)) for kind in ("sleep","weight")}
        return render_template(template, game=game, competition_card=competition_card, day=day, current=today(), previous=today()-timedelta(days=1),
            input_goals=input_goals, input_actions=input_actions, goals_available=goals_available,
            input_activities=ACTIVITIES if together_config is not None else {}, actions=actions,
            exercise_review_week=week_start(day) if together_config is not None and day>=START else None,
            sleep_text=display_sleep(readings), metrics_available=metrics_available,
            activity=activity,
            calories=calories, protein=protein, groups=groups, readings=readings, steps=steps, weight=weight,
            low=low, high=high, protein_goal=DAILY_PROTEIN_GOAL_G,
            meal_progress=meal_progress, meal_targets_available=meal_targets_available,
            sync_text=sync_status() if sync_status else None,
            diary_review=diary_review_state(day,today(),entries,sync is not None,issue))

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

    def display_sleep(readings):
        sleep=number(readings.get("sleep_hours"))
        if sleep is None or not 0<sleep<=24:
            return "Not recorded"
        minutes=round(sleep*60)
        return f"{minutes//60}h {minutes%60:02d}m"

    def calorie_balance(day, readings):
        """Compare the same dated ledger and tracker readings, never guessed zeros."""
        try:
            entries = ledger.list_food_entries(entry_date=day)
        except Exception:
            entries = None
        known = [number(entry.get("calories")) for entry in entries or []]
        partial = any(value is None for value in known)
        eaten = sum(value for value in known if value is not None) if any(value is not None for value in known) else None
        burn = number(readings.get("total_cals"))
        if burn is not None and burn <= 0:
            burn = None
        balance = burn - eaten if burn is not None and eaten is not None and not partial else None
        return {"eaten": eaten, "burn": burn, "balance": balance, "partial": partial,
                "food_available": entries is not None, "logged": bool(entries)}

    def safe_sync_text(reader):
        try:
            return reader() or None if reader else None
        except Exception:
            return None

    @app.get("/health")
    def health():
        if record_health is None:
            abort(403, "Manual health entry is not enabled.")
        day = today()
        readings = health_readings(day)
        sleep_text = display_sleep(readings)
        composition = None
        if body_composition_reader is not None:
            try:
                composition = body_composition_reader()
            except Exception:
                pass  # A separate optional report never blocks sleep/weight entry.
        previous = day - timedelta(days=1)
        try:
            previous_readings = metrics(previous) or {}
        except Exception:
            previous_readings = {}
        prior_balance = calorie_balance(previous, previous_readings)
        try:
            previous_burn_received = (prior_balance["burn"] is not None and activity_receipts is not None
                                      and "total_calories" in (activity_receipts(previous) or ()))
        except Exception:
            previous_burn_received = False
        return render_template("health.html", day=day, readings=readings, sleep_text=sleep_text,
                               composition=composition, composition_enabled=body_composition_reader is not None,
                               today_balance=calorie_balance(day, readings), previous=previous,
                               previous_balance=prior_balance, previous_burn_received=previous_burn_received,
                               sync_text=safe_sync_text(sync_status),
                               previous_sync_text=safe_sync_text(yesterday_sync_status))

    @app.post("/health/<kind>")
    def save_health(kind):
        if record_health is None:
            abort(403, "Manual health entry is not enabled.")
        if kind not in ("sleep","weight"):
            abort(404)
        day = today()
        if request.form.get("day") != str(day):
            abort(409, "The date changed. Reopen Daily Inputs before recording a value.")
        value = health_value(kind, request.form.get("value",""))
        with mutation_lock, health_lock:
            if today() != day:
                abort(409, "The date changed. Reopen Daily Inputs before recording a value.")
            readings = health_readings(day)
            consume(health_binding(day, kind, readings))
            try:
                ok, message = record_health(day, kind, value)
            except Exception:
                abort(503, "Could not confirm the health entry. Check the current value before retrying.")
            if not ok:
                abort(409, "The value could not be saved. Reopen Daily Inputs and try again.")
            flash(message, "success")
        return redirect(url_for("daily_inputs")+"#"+kind+"-entry",code=303)

    def photo_session_active(sid):
        with login_lock:
            return active_sessions.get(sid, 0) > monotonic()

    forget_photo = register_photo_routes(app, reader=photo_reader, barcode_lookup=barcode_lookup,
        today=today, selected_day=selected_day, meal_value=meal_value, issue=issue, consume=consume,
        mutation_lock=mutation_lock, sync_after=sync_after, session_active=photo_session_active)

    @app.route("/add", methods=["GET", "POST"])
    def add():
        if request.method == "POST" and request.form.get("action") and not request.form.get("day"):
            abort(400, "Choose the date to log.")
        if request.args.get("day") and request.form.get("day") and request.args["day"] != request.form["day"]:
            abort(400, "The logged date differs from the selected date.")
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

    from private_web_batch import register_batch_routes
    register_batch_routes(app, selected_day=selected_day, meal_value=meal_value,
        issue=issue, consume=consume, mutation_lock=mutation_lock,
        sync_after=sync_after, writable=sync is not None)

    # A favorite is a shortcut, not a ledger entry. Managing it must never
    # create a food log or call the nutrition synchronization callback.
    def favorite_menu(meal):
        meal = meal_value(meal)
        return meal if meal in CORE else "afternoon snack"

    def favorite_ready(food):
        return (ready(food) and isinstance(food.get("calories"), (float, int))
                and isfinite(food["calories"]) and food["calories"] >= 0)

    def favorite_in_menu(favorite, meal):
        return favorite_menu(favorite["meal_category"]) == meal

    def favorite_exists(favorites, food_id, meal):
        return any(f["food_id"] == food_id and favorite_in_menu(f, meal)
                   for f in favorites)

    def favorite_add_binding(day, meal, food):
        return ("favorite-add", str(day), meal, food["food_id"],
                food["active_nutrition_version_id"])

    def favorite_edit_binding(day, meal, favorite, food, operation):
        return ("favorite-edit", str(day), meal, operation,
                favorite["food_favorite_id"], favorite["food_id"],
                favorite["quantity"], favorite["meal_category"], favorite["updated_at"],
                food.get("active_nutrition_version_id") if food else None)

    @app.route("/favorites", methods=["GET", "POST"])
    def favorites():
        day = selected_day(request.args.get("day"))
        meal = favorite_menu(request.args.get("meal", "breakfast"))
        if sync is None:
            abort(403, "Favorite management is disabled until safe logging is configured.")
        with mutation_lock:
            saved = ledger.list_food_favorites()
            if request.method == "POST" and request.form.get("action"):
                try:
                    food_id = int(request.form["food_id"])
                except (KeyError, ValueError):
                    abort(400, "Choose a saved food.")
                food = finder.get_food_location(food_id)
                if not favorite_ready(food):
                    abort(409, "That saved food is no longer available with nutrition.")
                quantity = amount()
                consume(favorite_add_binding(day, meal, food))
                if favorite_exists(saved, food_id, meal):
                    abort(409, "That food is already in this meal's favorites. Edit its amount instead.")
                ledger.save_food_favorite(food_id=food_id, quantity=quantity, meal_category=meal)
                flash("Favorite saved. Nothing was logged.", "success")
                return redirect(url_for("favorites", day=day, meal=meal), code=303)

            query = search_query()
            favorites_here = [f for f in saved if favorite_in_menu(f, meal)]
            cards = []
            if query:
                results = finder.search_food_locations(query, limit=30)
                # Pantry display names can differ from the canonical library name.
                # Include linked Pantry aliases without guessing nutrition.
                ids = {f["food_id"] for f in results}
                for food in finder.list_food_locations():
                    if (food.get("pantry_count") and food["food_id"] not in ids
                            and query.casefold() in str(food.get("pantry_locations") or "").casefold()):
                        results.append(food)
                        ids.add(food["food_id"])
                for food in results:
                    if not favorite_ready(food):
                        continue
                    exists = favorite_exists(saved, food["food_id"], meal)
                    token = None if exists else issue(favorite_add_binding(day, meal, food))
                    cards.append((food, token, exists))
                    if len(cards) >= 30:
                        break

        return render_template("favorites.html", day=day, meal=meal, core_meals=CORE,
                               current_favorites=favorites_here, cards=cards, query=query)

    @app.route("/favorites/<int:favorite_id>", methods=["GET", "POST"])
    def favorite_edit(favorite_id):
        day = selected_day(request.args.get("day"))
        meal = favorite_menu(request.args.get("meal", "breakfast"))
        if sync is None:
            abort(403, "Favorite management is disabled until safe logging is configured.")
        operations = ("amount", "move", "copy", "remove")
        with mutation_lock:
            saved = ledger.list_food_favorites()
            favorite = next((f for f in saved if f["food_favorite_id"] == favorite_id
                             and favorite_in_menu(f, meal)), None)
            if favorite is None:
                abort(409 if request.method == "POST" else 404,
                      "That favorite no longer exists in this meal menu.")
            food = finder.get_food_location(favorite["food_id"])
            if request.method == "POST":
                operation = request.form.get("operation")
                if operation not in operations:
                    abort(400, "Choose a favorite action.")
                kwargs = {}
                if operation != "remove" and not favorite_ready(food):
                    abort(409, "That food is no longer available with usable nutrition. Remove the shortcut instead.")
                if operation == "amount":
                    kwargs["quantity"] = amount()
                elif operation in ("move", "copy"):
                    destination = request.form.get("destination")
                    if destination not in CORE or destination == meal:
                        abort(400, "Choose a different meal menu.")
                    kwargs["meal_category"] = destination
                elif request.form.get("confirm") != "yes":
                    abort(400, "Confirm removal of this shortcut first.")
                consume(favorite_edit_binding(day, meal, favorite, food, operation))
                if operation in ("move", "copy") and favorite_exists(saved, favorite["food_id"], destination):
                    abort(409, "That food is already in the destination meal. Nothing changed.")
                try:
                    ledger.manage_food_favorite(favorite_id, action=operation, **kwargs)
                except ValueError:
                    abort(409, "That favorite changed or another shortcut already exists. Refresh the menu.")
                notices = {"amount": "Default amount updated.", "move": "Favorite moved.",
                           "copy": "Favorite copied.", "remove": "Favorite removed."}
                flash(notices[operation] + " Nothing was logged.", "success")
                return redirect(url_for("favorites", day=day, meal=meal), code=303)
            actions = {operation: issue(favorite_edit_binding(day, meal, favorite, food, operation))
                       for operation in operations}
        return render_template("favorite_edit.html", day=day, meal=meal,
                               core_meals=CORE, favorite=favorite, actions=actions,
                               available=favorite_ready(food))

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

    from private_web_restaurant_log import register_restaurant_log_routes
    cache_restaurant_result, forget_restaurant = register_restaurant_log_routes(app, writable=sync is not None,
        today=today, selected_day=selected_day, meal_value=meal_value, issue=issue, consume=consume,
        mutation_lock=mutation_lock, sync_after=sync_after, session_active=photo_session_active)
    from private_web_restaurant import register_restaurant_routes
    register_restaurant_routes(app, today=today, selected_day=selected_day, meal_value=meal_value,
        issue=issue, consume=consume, writable=sync is not None,
        online_reader=restaurant_search, photo_reader=restaurant_photo, cache_result=cache_restaurant_result)

    from private_web_quick_calorie import register_quick_calorie_routes
    register_quick_calorie_routes(app, writable=sync is not None, today=today,
        selected_day=selected_day, meal_value=meal_value, issue=issue, consume=consume,
        mutation_lock=mutation_lock, sync_after=sync_after)

    from private_web_patterns import register_pattern_routes, diary_review_state
    register_pattern_routes(app, today=today, selected_day=selected_day,
        consume=consume, mutation_lock=mutation_lock, writable=sync is not None)

    from private_web_nutrition import register_nutrition_routes
    register_nutrition_routes(app, selected_day=selected_day)

    from private_web_game import register_game_routes
    register_game_routes(app, today=today, selected_day=selected_day, reader=report_reader,
        writable=sync is not None, issue=issue, consume=consume, mutation_lock=mutation_lock)
    if together_config is not None:
        from private_web_together import register_together_routes
        register_together_routes(app,config=together_config,today=today,reader=report_reader,
            issue=issue,consume=consume,mutation_lock=mutation_lock,writable=sync is not None)
        from private_web_competition import register_competition_routes
        register_competition_routes(app,config=together_config,today=today,reader=report_reader,
            issue=issue,consume=consume,mutation_lock=mutation_lock,writable=sync is not None,
            activity_receipts=activity_receipts,body_composition_reader=body_composition_reader)
    from private_web_strength import register_strength_routes
    register_strength_routes(app, today=today, selected_day=selected_day,
        writable=sync is not None, issue=issue, consume=consume, mutation_lock=mutation_lock,
        competition_review=together_config is not None)
    from private_web_reports import register_report_routes
    register_report_routes(app, reader=report_reader, today=today)
    from private_web_adaptive_coaching import register_adaptive_coaching_routes
    register_adaptive_coaching_routes(app, reader=report_reader, today=today)
    from private_web_sync_diagnostics import register_sync_diagnostics_routes
    register_sync_diagnostics_routes(app, reader=report_reader, today=today, sync_status=sync_status,
                                     yesterday_sync_status=yesterday_sync_status)
    from private_web_goal_editor import register_goal_editor
    register_goal_editor(app, reader=report_reader, today=today, issue=issue, consume=consume,
        mutation_lock=mutation_lock, writable=sync is not None)

    from private_web_repeat import register_repeat_routes
    register_repeat_routes(app, writable=sync is not None, today=today, selected_day=selected_day,
        meal_value=meal_value, issue=issue, consume=consume, mutation_lock=mutation_lock, sync_after=sync_after)

    from private_web_online_food import register_online_food_routes
    forget_online = register_online_food_routes(app, writable=sync is not None, today=today,
        selected_day=selected_day, meal_value=meal_value, issue=issue, consume=consume,
        mutation_lock=mutation_lock, sync_after=sync_after,
        candidate_reader=online_food_candidates, detail_reader=online_food_detail)

    from private_web_meal_targets import register_meal_target_routes
    register_meal_target_routes(app, issue=issue, consume=consume,
        mutation_lock=mutation_lock, writable=sync is not None)

    from private_web_saved_meals import register_saved_meal_routes
    register_saved_meal_routes(app, selected_day=selected_day, meal_value=meal_value,
        issue=issue, consume=consume, mutation_lock=mutation_lock,
        sync_after=sync_after, writable=sync is not None)

    from private_web_library import register_library_routes
    from private_web_recipes import register_recipe_routes
    register_library_routes(app, issue=issue, consume=consume,
        mutation_lock=mutation_lock, writable=sync is not None)
    register_recipe_routes(app, writable=sync is not None, today=today,
        selected_day=selected_day, meal_value=meal_value, issue=issue,
        consume=consume, mutation_lock=mutation_lock, sync_after=sync_after,
        candidate_reader=online_food_candidates,detail_reader=online_food_detail)

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(409)
    @app.errorhandler(413)
    @app.errorhandler(422)
    @app.errorhandler(429)
    @app.errorhandler(503)
    def error(exc):
        return render_template("error.html", message=exc.description), exc.code

    return app
