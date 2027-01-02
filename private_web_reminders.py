"""Account-local conditional web push reminders, with durable daily deduplication."""
from contextlib import closing
from datetime import datetime, timedelta
import json
import logging
import re
import sqlite3
from zoneinfo import ZoneInfo

from cryptography.fernet import InvalidToken
from food.daily_coaching import number
from private_web_notifications import validate_subscription, _table_exists, _remove, REMINDER_KINDS

PACIFIC = ZoneInfo("America/Los_Angeles")
RULES = {
    "checkin": ("Missing weight or sleep", "09:00"),
    "meals": ("Missing breakfast or lunch", "13:00"),
    "steps": ("Below half of step goal", "14:00"),
    "goals": ("Unfinished personal goals or workout", "16:00"),
}
DUE_MINUTES = 10
FRESH_STEPS = timedelta(minutes=90)


def _exists(db, name):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _schedule(db):
    result = {rule: (False, clock) for rule, (_, clock) in RULES.items()}
    if _exists(db, "web_push_reminder_settings"):
        for rule, enabled, clock in db.execute("SELECT rule,enabled,clock FROM web_push_reminder_settings"):
            if rule in RULES:
                result[rule] = (bool(enabled), clock)
    return result


def load_schedule(config):
    with closing(config.connect()) as db:
        return _schedule(db)


def save_schedule(config, schedule):
    if set(schedule) != set(RULES):
        raise ValueError("Choose a time for each reminder.")
    for enabled, clock in schedule.values():
        if type(enabled) is not bool or not isinstance(clock,str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",clock):
            raise ValueError("Choose a valid time for each reminder.")
    with closing(config.connect("rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS web_push_reminder_settings (rule TEXT PRIMARY KEY, enabled INTEGER NOT NULL, clock TEXT NOT NULL)")
        db.executemany("INSERT INTO web_push_reminder_settings VALUES (?,?,?) ON CONFLICT(rule) DO UPDATE SET enabled=excluded.enabled,clock=excluded.clock",
                       ((rule,int(enabled),clock) for rule,(enabled,clock) in schedule.items()))


def _claimed(db, rule, day):
    return _exists(db,"web_push_reminder_runs") and bool(db.execute(
        "SELECT 1 FROM web_push_reminder_runs WHERE rule=? AND day=?", (rule,str(day))).fetchone())


def _devices(db):
    if not _table_exists(db):
        return []
    return [row[0] for row in db.execute("SELECT device FROM web_push_devices")]


def _claim(config, rule, day, setting):
    """Record a single evaluation before delivery, even if it finds nothing to send."""
    with closing(config.connect("rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        if _schedule(db)[rule] != setting or _claimed(db,rule,day):
            return []
        devices = _devices(db)
        if not devices:
            return []
        db.execute("CREATE TABLE IF NOT EXISTS web_push_reminder_runs (rule TEXT NOT NULL, day TEXT NOT NULL, PRIMARY KEY(rule,day))")
        db.execute("INSERT INTO web_push_reminder_runs VALUES (?,?)", (rule,str(day)))
        return devices


def run_due(config, now, evaluate, deliver=None):
    """At most one evaluation/attempt per rule and local day, within a short window."""
    if now.tzinfo is None:
        raise ValueError("Reminder clock must include a timezone.")
    now = now.astimezone(PACIFIC)
    day = now.date()
    minute = now.hour*60 + now.minute
    if deliver is None:
        from private_web_notifications import deliver_reminder as deliver
    with closing(config.connect()) as db:
        if not _devices(db):
            return
        pending = []
        for rule, setting in _schedule(db).items():
            enabled, clock = setting
            hours, minutes = map(int,clock.split(":"))
            if enabled and 0<=minute-(hours*60+minutes)<DUE_MINUTES and not _claimed(db,rule,day):
                pending.append((rule,setting))
    for rule, setting in pending:
        try:
            kind = evaluate(rule,now)
            if kind is not None and (kind not in REMINDER_KINDS or not kind.startswith(rule+"-")):
                raise ValueError("Unknown reminder message.")
            devices = _claim(config,rule,day,setting)
            if kind is None:
                continue
            for device in devices:
                # Recheck enrollment and settings just before each attempt.
                with closing(config.connect()) as db:
                    if _schedule(db)[rule] != setting:
                        break
                    row = db.execute("SELECT encrypted_subscription FROM web_push_devices WHERE device=?",(device,)).fetchone()
                if not row:
                    continue
                try:
                    sub = validate_subscription(json.loads(config.cipher.decrypt(row[0])))
                except (InvalidToken,ValueError,TypeError):
                    _remove(config,device)
                    continue
                try:
                    status = deliver(config,sub,kind)
                    if status in (404,410):
                        _remove(config,device)
                except Exception:
                    # No endpoint, health value or goal name in logs. Don't retry
                    # ambiguous sends; a provider may already have accepted them.
                    logging.warning("Web reminder delivery unavailable.")
        except Exception:
            logging.warning("Web reminder evaluation unavailable.")


def checkin_message(readings):
    if readings is None:
        return None
    weight, sleep = number(readings.get("weight")), number(readings.get("sleep_hours"))
    missing_weight = weight is None or not 50<=weight<=700
    missing_sleep = sleep is None or not 0<sleep<=24
    if missing_weight and missing_sleep:
        return "checkin-both"
    return "checkin-weight" if missing_weight else "checkin-sleep" if missing_sleep else None


def meal_message(entries):
    if entries is None:
        return None
    logged = {entry.get("meal_category","") for entry in entries}
    missing = {"breakfast","lunch"}-logged
    return "meals-both" if len(missing)==2 else "meals-"+next(iter(missing)) if missing else None


def fresh_steps(received, now):
    return (isinstance(received,datetime) and received.tzinfo is not None
            and received.astimezone(PACIFIC).date()==now.astimezone(PACIFIC).date()
            and timedelta(0)<=now-received<=FRESH_STEPS)


def step_message(steps, target, received, now):
    steps,target = number(steps),number(target)
    return "steps-low" if fresh_steps(received,now) and steps is not None and target and steps<target/2 else None


def goal_message(snapshot, day, steps_current):
    """Use the current week's own scoring state, never a peer snapshot."""
    parts = (snapshot["days"][day.weekday()] or {}).get("parts")
    if not parts or parts[4] is None:
        return None  # checkoff store unavailable
    workout_missing = parts[4]==0
    personal_missing = False
    for goal in snapshot["goals"]:
        source = goal["source"]
        if str(day) in goal["checked"] or len(set(goal["checked"]))>=goal["days"]:
            continue
        if source in ("meals","protein","steps","sleep"):
            idx = {"meals":0,"protein":1,"steps":2,"sleep":3}[source]
            if parts[idx] is None or (source=="steps" and not steps_current):
                continue
        personal_missing = True
    if workout_missing and personal_missing:
        return "goals-both"
    return "goals-workout" if workout_missing else "goals-personal" if personal_missing else None


def evaluate_rule(rule, now, metrics, report_reader, steps_sync, competition):
    """Read only today's account and its current-week competition settings."""
    from food.competition import week_start, load_settings, build_week, START
    from food.day_reviews import read_reviewed_food_days
    from food.score_targets import load_targets_for_day
    day = now.date()
    if rule=="checkin":
        report = report_reader(day+timedelta(days=1),"progress",7)
        if not report or not report.get("sheet_available"):
            return None
        # Reconcile today's latest valid weight and sleep across duplicates.
        records = (report.get("completed") or {}).get("records_by_date") or {}
        return checkin_message(records.get(day) or records.get(str(day)) or {})
    if rule=="meals":
        grouped,_ = read_reviewed_food_days(day,day)
        return meal_message(grouped.get(day,[]))
    if rule=="steps":
        received = steps_sync()
        if not fresh_steps(received,now):
            return None
        reading = metrics(day) or {}
        targets = load_settings(week_start(day))["targets"] if competition and day>=START else load_targets_for_day(day)
        return step_message(reading.get("_game_readings",reading).get("steps"),targets["steps"],received,now)
    if rule=="goals":
        if competition and day>=START:
            snapshot = build_week(week_start(day),day,report_reader)
            return goal_message(snapshot,day,fresh_steps(steps_sync(),now))
        from food.daily_workouts import read_daily_checkoffs
        from food.strength_training import read_session
        session = read_session(day)
        if read_daily_checkoffs(day,day).get(day) or (session and session["completed"]):
            return None
        return "goals-workout"
    raise ValueError("Unknown reminder rule.")
