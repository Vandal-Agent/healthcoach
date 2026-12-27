"""Effective-dated scoring references, separate from health goals."""
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from food import database
from food.daily_coaching import number, DAILY_PROTEIN_GOAL_G

DEFAULT_TARGETS = {"protein": DAILY_PROTEIN_GOAL_G, "steps": 12000, "sleep": 7}
_PACIFIC = ZoneInfo("America/Los_Angeles")


def _day(value):
    if type(value) is date:
        return value
    if isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() == value:
                return parsed
        except ValueError:
            pass
    raise ValueError("A valid YYYY-MM-DD date is required.")


def validate_targets(targets):
    """Normalize the complete set of references or reject invalid input."""
    if not hasattr(targets, "keys") or set(targets.keys()) != set(DEFAULT_TARGETS):
        raise ValueError("Protein, steps and sleep scoring references are required.")
    protein = number(targets["protein"])
    steps = number(targets["steps"])
    sleep = number(targets["sleep"])
    if protein is None or not 30 <= protein <= 250:
        raise ValueError("Protein scoring reference must be 30–250g.")
    if steps is None or not 1000 <= steps <= 20000 or not steps.is_integer():
        raise ValueError("Steps scoring reference must be a whole number from 1,000–20,000.")
    if sleep is None or not 6 <= sleep <= 10 or not (sleep * 2).is_integer():
        raise ValueError("Sleep scoring reference must be 6–10 hours in half-hour increments.")
    return {"protein": int(protein) if protein.is_integer() else protein,
            "steps": int(steps), "sleep": int(sleep) if sleep.is_integer() else sleep}


def _connect(mode):
    path = Path(database.DATABASE_PATH).resolve()
    if not path.is_file():
        raise FileNotFoundError("Food Ledger unavailable.")
    # Explicit modes avoid creating an empty replacement if the DB disappears.
    return sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True)


def _exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='score_targets'").fetchone() is not None


def _versions(conn, end):
    if not _exists(conn):
        return []
    return [(_day(day), validate_targets({"protein": protein, "steps": steps, "sleep": sleep}))
            for day, protein, steps, sleep in conn.execute(
                "SELECT effective_day, protein, steps, sleep FROM score_targets "
                "WHERE effective_day <= ? ORDER BY effective_day", (end.isoformat(),))]


def _resolved(versions, day):
    return next((dict(targets) for effective, targets in reversed(versions)
                 if effective <= day), dict(DEFAULT_TARGETS))


def load_targets_for_range(start, end):
    """Resolve every day in an inclusive range from one read-only snapshot."""
    start, end = _day(start), _day(end)
    count = (end-start).days + 1
    if not 1 <= count <= 366:
        raise ValueError("Scoring reference date range must contain 1–366 days.")
    with closing(_connect("ro")) as conn:
        conn.execute("BEGIN")
        versions = _versions(conn, end)
        return {start + timedelta(days=i): _resolved(versions, start + timedelta(days=i))
                for i in range(count)}


def load_targets_for_day(day):
    day = _day(day)
    return load_targets_for_range(day, day)[day]


def save_targets(*, effective_day, targets, expected, today=None):
    """Atomically save tomorrow's references, rejecting stale forms and past-day edits."""
    effective_day = _day(effective_day)
    today = datetime.now(_PACIFIC).date() if today is None else _day(today)
    if (effective_day-today).days != 1:
        raise ValueError("Scoring reference changes take effect tomorrow only.")
    targets, expected = validate_targets(targets), validate_targets(expected)
    with closing(_connect("rw")) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if _resolved(_versions(conn, effective_day), effective_day) != expected:
            raise ValueError("Scoring references changed. Refresh and review before saving.")
        conn.execute("""CREATE TABLE IF NOT EXISTS score_targets (
            effective_day TEXT PRIMARY KEY,
            protein REAL NOT NULL, steps INTEGER NOT NULL, sleep REAL NOT NULL
        )""")
        conn.execute("""INSERT INTO score_targets(effective_day, protein, steps, sleep)
            VALUES (?, ?, ?, ?) ON CONFLICT(effective_day) DO UPDATE SET
            protein=excluded.protein, steps=excluded.steps, sleep=excluded.sleep""",
            (effective_day.isoformat(), targets["protein"], targets["steps"], targets["sleep"]))
    return targets
