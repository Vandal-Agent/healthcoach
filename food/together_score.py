"""Bounded points-only snapshots and private, revocable sharing consent."""
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
import sqlite3

from food import database
from food.day_reviews import read_reviewed_food_days
from food.daily_workouts import read_workout_completions
from food.game_history import SCORE_START, score_with_state
from food.score_targets import load_targets_for_range

PARTS = (("Food logging",25),("Protein",20),("Steps",20),
         ("Workout / recovery",20),("Sleep",15))


def week_start(day):
    return day-timedelta(days=day.weekday())


def select_week(raw,current):
    if raw is None:
        return week_start(current)
    day=date.fromisoformat(raw)
    if raw != day.isoformat() or day != week_start(day) or not week_start(SCORE_START)<=day<=week_start(current):
        raise ValueError("Choose a scored Monday, no later than this week.")
    return day


def _connect(mode):
    path=Path(database.DATABASE_PATH).resolve()
    return sqlite3.connect(f"{path.as_uri()}?mode={mode}",uri=True)


def sharing_enabled():
    """Absent or unreadable settings never grant consent."""
    try:
        with closing(_connect("ro")) as conn:
            row=conn.execute("SELECT enabled FROM together_sharing WHERE id=1").fetchone()
            return bool(row and row[0]==1)
    except (OSError,sqlite3.Error):
        return False


def set_sharing(enabled):
    if type(enabled) is not bool:
        raise ValueError("Explicit sharing choice required.")
    with closing(_connect("rw")) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS together_sharing (id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL CHECK(enabled IN (0,1)))")
        conn.execute("INSERT INTO together_sharing VALUES (1,?) ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled",(int(enabled),))


def local_week(start,current,reader):
    """Compute existing points without copying raw readings or food entries."""
    start=select_week(str(start),current)
    end=min(start+timedelta(days=6),current)
    report={}
    try:
        report=reader(end+timedelta(days=1),"progress",7) or {} if reader else {}
    except Exception:
        pass
    records=(report.get("completed") or {}).get("records_by_date") or {} if report.get("sheet_available") else {}
    try:
        food,_=read_reviewed_food_days(start,end)
    except Exception:
        food={}
    try:
        workouts=read_workout_completions(start,end)
        workout_available=True
    except Exception:
        workouts,workout_available={},False
    try:
        targets=load_targets_for_range(start,end)
    except Exception:
        targets={}
    result={}
    for offset in range(7):
        day=start+timedelta(days=offset)
        if day>end or day<SCORE_START:
            result[str(day)]=None
            continue
        readings=records.get(day) or records.get(str(day)) or {}
        score=score_with_state(food.get(day,[]),readings,workouts.get(day),workout_available,targets.get(day))
        result[str(day)]=[part["points"] for part in score["parts"]]
    return validate_week(result,start,current)


def validate_week(rows,start,current):
    """Require the exact seven date keys, five bounded integers/null, no extra fields."""
    days=[start+timedelta(days=i) for i in range(7)]
    if not isinstance(rows,dict) or set(rows)!={str(day) for day in days}:
        raise ValueError("Invalid score dates.")
    for day in days:
        parts=rows[str(day)]
        if parts is None:
            continue
        if day>current or day<SCORE_START or not isinstance(parts,list) or len(parts)!=len(PARTS):
            raise ValueError("Invalid score row.")
        for points,(_,maximum) in zip(parts,PARTS):
            if points is not None and (type(points) is not int or not 0<=points<=maximum):
                raise ValueError("Invalid points.")
    return rows
