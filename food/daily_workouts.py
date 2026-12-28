"""Fixed beginner-friendly workout rotation and self-reported daily check-ins.

Links were checked against the DAREBEE workout pages on 2026-12-26.
No routine content is copied, and neither lookup nor logging uses the network.
The duration is the suggested time budget, not a demand to finish all sets.
"""
from datetime import date, datetime
from pathlib import Path

from food import database

CATALOG_VERSION = 1
_ROTATION_START = date(2026, 12, 26)
_BASE = "https://darebee.com/workouts/"
# Alternate low-impact cardio, strength and mobility, with regular recovery.
# All linked pages explicitly identify no equipment and Light/Easy difficulty.
# Some use floor movements; the interface should offer recovery instead when
# any movement is unsuitable. A short comfortable session is enough.
_CATALOG = (
    ("start-here", "Start Here", "cardio"),
    ("arms-and-shoulders", "Arms & Shoulders", "strength"),
    ("morning-stretch", "Morning Stretch", "mobility"),
    ("low-impact-cardio", "Low Impact Cardio", "cardio"),
    ("day-one", "Day One", "strength"),
    ("walk-it-off", "Walk It Off", "cardio"),
    ("recovery", "Recovery", "recovery"),
    ("easy-does-it", "Easy Does It", "cardio"),
    ("easy-abs", "Easy Abs", "strength"),
    ("shoulder-stretch", "Shoulder Stretching", "mobility"),
    ("fundamentals", "Fundamentals", "cardio"),
    ("back-and-core", "Back & Core", "strength"),
    ("posture", "Posture", "mobility"),
    ("unwind", "Unwind", "recovery"),
)
_KINDS = {"workout", "recovery"}


def _date(value):
    if isinstance(value, datetime):
        raise ValueError("Choose an exact local calendar date.")
    if isinstance(value, date):
        result = value
    elif isinstance(value, str):
        result = date.fromisoformat(value)
        if result.isoformat() != value:
            raise ValueError("Choose an exact local ISO date.")
    else:
        raise ValueError("Choose a valid date.")
    if result < date(1900, 1, 1):
        raise ValueError("Choose a valid date on or after 1900-01-01.")
    return result


def workout_for_day(day):
    """Same exact date always produces the same suggestion for catalog v1."""
    day = _date(day)
    slug, title, category = _CATALOG[(day - _ROTATION_START).days % len(_CATALOG)]
    return {
        "id": f"v{CATALOG_VERSION}-{slug}",
        "title": title, "url": f"{_BASE}{slug}-workout.html",
        "category": category,
        "duration": "5–10 min at your pace",
    }


def _connection():
    # Never silently create a blank Food DB if the configured store is missing.
    path = Path(database.DATABASE_PATH)
    if not path.is_file():
        raise FileNotFoundError("Food database is unavailable.")
    return database.get_connection(path)


def _exists(connection):
    return connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily_workout_completions'"
    ).fetchone() is not None


def _read_checkoffs(connection,start,end):
    if not _exists(connection):
        return {}
    rows = connection.execute(
        "SELECT day, kind FROM daily_workout_completions WHERE day BETWEEN ? AND ? ORDER BY day",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    result = {}
    for row in rows:
        if row["kind"] not in _KINDS:
            raise ValueError("Unexpected workout completion value.")
        result[_date(row["day"])] = row["kind"]
    return result


def read_daily_checkoffs(start,end):
    """Original independent workout/recovery check-offs."""
    start,end=_date(start),_date(end)
    if start>end:
        raise ValueError("Workout date range is reversed.")
    with _connection() as connection:
        return _read_checkoffs(connection,start,end)


def read_workout_completions(start, end):
    """Inclusive effective completion; either source awards the existing points once."""
    from food.strength_training import completion_days
    start,end=_date(start),_date(end)
    if start>end:
        raise ValueError("Workout date range is reversed.")
    with _connection() as connection:
        result=_read_checkoffs(connection,start,end)
        result.update({day:"workout" for day in completion_days(connection,start,end)})
        return result


def set_workout_completion(day, kind):
    """Set or undo one local day's self-report; repeats cannot add extra credit."""
    day = _date(day)
    if kind is not None and (not isinstance(kind, str) or kind not in _KINDS):
        raise ValueError("Choose workout, recovery, or undo.")
    with _connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        if kind is None:
            if _exists(connection):
                connection.execute("DELETE FROM daily_workout_completions WHERE day=?", (day.isoformat(),))
            return
        connection.execute("""CREATE TABLE IF NOT EXISTS daily_workout_completions (
            day TEXT PRIMARY KEY,
            kind TEXT NOT NULL CHECK(kind IN ('workout','recovery'))
        )""")
        connection.execute("""INSERT INTO daily_workout_completions(day,kind) VALUES (?,?)
            ON CONFLICT(day) DO UPDATE SET kind=excluded.kind WHERE kind!=excluded.kind""",
            (day.isoformat(), kind))
