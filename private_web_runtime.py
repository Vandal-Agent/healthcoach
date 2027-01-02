"""Opt-in production entry point for the separate private loopback listener."""
import logging
import re
import threading
from datetime import datetime, timedelta
from private_web import create_app
from private_web_reports import make_reports_reader

def read_private_metrics(bot, day):
    rows = bot.get_recent_rows_read_only(reference_date=day, days_back=0)
    if not rows:
        return None
    readings = dict(bot.row_to_metrics(rows[-1]) or {})
    # Reuse the same already-read rows and historical report's latest-valid
    # per-metric semantics for points only; leave other health displays alone.
    try:
        report = bot.build_completed_day_report_data(
            reference_date=day+timedelta(days=1), days=7, rows=rows)
        by_date = report.get("records_by_date") or {}
        record = by_date.get(day) or by_date.get(day.isoformat()) or {}
        readings["_game_readings"] = {key:record.get(key) for key in ("steps","sleep_hours")}
    except Exception:
        readings["_game_readings"] = {}
    return readings

def make_live_app(bot, env):
    if env.get("HEALTH_PRIVATE_WEB_ENABLED") != "1":
        return None
    host = env.get("HEALTH_PRIVATE_WEB_HOST","")
    if not re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?",host) or "." not in host:
        raise ValueError("A dedicated HTTPS hostname is required.")
    secret = env.get("HEALTH_PRIVATE_WEB_SECRET", "")
    password_hash = env.get("HEALTH_PRIVATE_WEB_PASSWORD_HASH", "")
    if len(secret) < 32 or not password_hash:
        raise ValueError("Private web credentials are missing.")
    def metrics(day):
        return read_private_metrics(bot, day)
    def record_health(day, kind, value):
        setter = bot.set_today_sleep if kind == "sleep" else bot.set_today_weight
        return setter(value, expected_date=day)
    # Existing automatic OpenAI provider only; never silently switch to Gemini.
    photo_reader = None
    barcode_lookup = None
    restaurant_search = restaurant_photo = None
    if (env.get("HEALTH_AUTO_PHOTO_PROVIDER", "").strip().lower() == "openai"
            and env.get("HEALTH_OPENAI_PHOTO_API_KEY", "").strip()):
        from food.menu_photo_advisor import analyze_automatic_food_photo
        from food.barcode_provider import lookup_barcode_nutrition
        photo_reader = analyze_automatic_food_photo
        barcode_lookup = lookup_barcode_nutrition
        from food.openai_restaurant import search_restaurant_openai, analyze_menu_photo_openai
        restaurant_search = search_restaurant_openai
        restaurant_photo = analyze_menu_photo_openai
    isolated = env.get("HEALTH_INSTANCE_MODE") == "isolated"
    sync_token = env.get("HEALTH_SYNC_TOKEN")
    if (isolated or env.get("HEALTH_LEGACY_WEBHOOK_DISABLED") == "1") and not sync_token:
        raise ValueError("Isolated health sync token is required.")
    from private_web_together import configuration
    together_config=configuration(env)
    from private_web_notifications import configuration as notification_configuration
    notifications = notification_configuration(env)
    reports = make_reports_reader(bot)
    web = create_app(secret=secret,password_hash=password_hash,metrics=metrics,
        sync=bot.sync_food_ledger_totals_to_sheet,mutation_lock=bot.TELEGRAM_UPDATE_LOCK,
        sync_status=bot.format_last_apple_health_sync,secure=True,
        yesterday_sync_status=getattr(bot, "format_yesterday_activity_sync", None),
        record_health=record_health,health_lock=bot.HEALTH_ROW_LOCK,
        photo_reader=photo_reader, barcode_lookup=barcode_lookup,
        report_reader=reports, restaurant_search=restaurant_search,
        restaurant_photo=restaurant_photo,
        health_sync_handler=bot.webhook if sync_token else None,
        health_sync_token=sync_token or None,
        body_composition_reader=getattr(bot,"read_body_composition",None),together_config=together_config,
        activity_receipts=getattr(bot,"read_yesterday_activity_receipt",None),
        notification_config=notifications)
    if notifications is not None:
        from private_web_reminders import PACIFIC, evaluate_rule, run_due
        step_sync = getattr(bot, "read_last_steps_sync", lambda: None)
        web.extensions["reminders_due"] = lambda: run_due(notifications, datetime.now(PACIFIC),
            lambda rule, now: evaluate_rule(rule, now, metrics, reports, step_sync, together_config is not None))
    web.config["TRUSTED_HOSTS"] = [host]
    return web

def make_private_server(web, port=5080):
    from waitress import create_server
    from private_web_photo import MAX_PHOTO_BODY
    return create_server(web, host="127.0.0.1", port=port,
        max_request_body_size=MAX_PHOTO_BODY, inbuf_overflow=MAX_PHOTO_BODY + 64*1024, connection_limit=16,
        threads=2, trusted_proxy="127.0.0.1",
        trusted_proxy_headers={"x-forwarded-proto"}, clear_untrusted_proxy_headers=True)


def start_competition_closer(web):
    due=web.extensions.get("competition_close_due")
    if due is None:
        return None
    def run():
        wait=threading.Event()
        while True:
            try:
                due()
            except Exception:
                logging.warning("Competition finalization unavailable; retry later.")
            wait.wait(1800)
    thread=threading.Thread(target=run,daemon=True,name="competition-close")
    thread.start()
    return thread


def start_reminder_scheduler(web):
    due = web.extensions.get("reminders_due")
    if due is None:
        return None
    def run():
        wait = threading.Event()
        while True:
            try:
                due()
            except Exception:
                logging.warning("Web reminder scheduler unavailable.")
            wait.wait(60)
    thread = threading.Thread(target=run, daemon=True, name="web-reminders")
    thread.start()
    return thread


def start_private_listener(bot, env):
    """Start only on explicit opt-in; failures do not stop the Telegram service."""
    if env.get("HEALTH_PRIVATE_WEB_ENABLED") != "1":
        return None
    try:
        web = make_live_app(bot, env)
        server = make_private_server(web)
        start_competition_closer(web)
        start_reminder_scheduler(web)
        thread = threading.Thread(target=server.run,daemon=True,name="private-healthcoach-web")
        thread.start()
        logging.info("Private HealthCoach web listener started on loopback.")
        return server
    except Exception:
        logging.error("Private HealthCoach web listener unavailable; Telegram remains enabled.")
        return None
