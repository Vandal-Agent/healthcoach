"""Shared Tower 200 program; personal sessions reside only in the instance Food DB."""
from datetime import date, datetime
import json
from pathlib import Path

from food import database

PROGRAM_START = date(2026,12,28)
VERSION = "tower200-v1"

def _exercise(key, name, instruction):
    return {"id":key,"name":name,"instruction":instruction}

PRESS = _exercise("chest-press","Standing chest press","Use comfortable handles at chest height or the closest suitable anchor; face away, elbows slightly below shoulders, press forward without locking elbows. Wall push-ups are an alternative.")
PULL = _exercise("pulldown","Lat pulldown","Face the high anchor. Pull handles toward upper chest, keeping shoulders down. Stay upright; do not pull behind your head.")
ROW = _exercise("row","Low cable row","Face the lower anchor, stand in a stable stance or sit securely. Draw elbows back close to ribs without rocking.")
CURL = _exercise("curl","Biceps curl","Face the low anchor; keep elbows near ribs and curl handles slowly.")
TRICEPS = _exercise("pushdown","Triceps pushdown","Face the high anchor. Keep elbows at your sides, straighten arms down, then return slowly.")
SQUAT = _exercise("chair-squat","Chair squat","Sit toward a sturdy chair and stand, keeping knees comfortable. Start bodyweight; use light resistance only if stable.")
HINGE = _exercise("hinge","Hip hinge","Use low handles if stable, or bodyweight. Soften knees, push hips back, keep a neutral back, and stand tall.")
EXTENSION = _exercise("hip-extension","Standing hip extension","Hold a sturdy support. With an appropriate ankle cuff at a low anchor, move one leg slightly backward without arching your back. Bodyweight works too.")
CALF = _exercise("calf-raise","Supported calf raise","Hold a sturdy support, rise onto toes slowly and lower. Start with bodyweight.")
DEADBUG = _exercise("dead-bug","Dead bug","Lie on your back, knees bent. Slowly extend opposite arm and leg within a comfortable range. Keep your back supported; shorten the range as needed.")
SHOULDER = _exercise("shoulder-press","Shoulder press","Use light low-anchored resistance with a stable stance; press upward only through comfortable range. Substitute wall push-ups if overhead movement hurts.")
SPLIT = _exercise("split-squat","Supported split squat","Hold a stable support, stagger feet and bend knees slightly. Stand back up; use a shallow comfortable range, bodyweight first.")
LEG_CURL = _exercise("leg-curl","Standing leg curl","With an appropriate low-anchored ankle cuff and sturdy support, bend one knee without moving the thigh. Without a cuff, do the movement unweighted.")
ABDUCTION = _exercise("hip-abduction","Standing hip abduction","Hold sturdy support. With a suitable low-anchored ankle cuff, move one leg sideways slightly, without leaning. Bodyweight is fine.")
BIRD = _exercise("bird-dog","Bird dog","On hands and knees, extend opposite arm and leg slowly without twisting. Shorten the reach or do one limb at a time.")

_PLANS = {
    1:("upper-a","Upper body A",(PRESS,PULL,ROW,CURL,TRICEPS)),
    2:("lower-a","Lower body A",(SQUAT,HINGE,EXTENSION,CALF,DEADBUG)),
    3:("upper-b","Upper body B",(ROW,SHOULDER,PRESS,CURL,TRICEPS)),
    4:("lower-b","Lower body B",(SPLIT,LEG_CURL,ABDUCTION,CALF,BIRD)),
}

def _day(value):
    if not isinstance(value,date) or isinstance(value,datetime):
        raise ValueError("Choose an exact local date.")
    return value

def _plan(number):
    key,title,exercises = _PLANS[number]
    return {"id":f"{VERSION}-{key}","number":number,"title":title,
            "exercises":[dict(e) for e in exercises]}

def _number(plan_id):
    for number in _PLANS:
        if _plan(number)["id"]==plan_id:
            return number
    raise ValueError("Unknown strength workout.")

def _plan_for_day(connection,day):
    if day < PROGRAM_START:
        return None
    if _exists(connection):
        same=connection.execute("SELECT plan_id FROM strength_sessions WHERE day=?",(str(day),)).fetchone()
        if same:
            return _plan(_number(same["plan_id"]))
        previous=connection.execute("SELECT plan_id FROM strength_sessions WHERE day<? AND completed=1 ORDER BY day DESC LIMIT 1",(str(day),)).fetchone()
        if previous:
            return _plan(_number(previous["plan_id"]) % 4 + 1)
    return _plan(1)

def plan_for_day(day):
    """Keep the logged workout on its date; otherwise advance only after completion."""
    day=_day(day)
    if day < PROGRAM_START:
        return None
    with _connection() as connection:
        return _plan_for_day(connection,day)

def _connection():
    path = Path(database.DATABASE_PATH)
    if not path.is_file():
        raise FileNotFoundError("Food database is unavailable.")
    return database.get_connection(path)

def _exists(connection):
    return bool(connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='strength_sessions'").fetchone())

def _row(row):
    return {"day":date.fromisoformat(row["day"]),"plan_id":row["plan_id"],
            "completed":bool(row["completed"]),"sets":json.loads(row["sets_json"]),
            "number":_number(row["plan_id"])}

def read_session(day):
    day = _day(day)
    with _connection() as c:
        if not _exists(c):
            return None
        row = c.execute("SELECT * FROM strength_sessions WHERE day=?",(str(day),)).fetchone()
        return _row(row) if row else None

def history(end, limit=30):
    end = _day(end)
    if type(limit) is not int or not 1 <= limit <= 365:
        raise ValueError("Invalid history limit.")
    with _connection() as c:
        if not _exists(c):
            return []
        return [_row(row) for row in c.execute("SELECT * FROM strength_sessions WHERE day<=? ORDER BY day DESC LIMIT ?",(str(end),limit))]

def completion_days(connection, start, end):
    """Read effective strength completions on the existing game connection."""
    if not _exists(connection):
        return []
    return [date.fromisoformat(row["day"]) for row in connection.execute(
        "SELECT day FROM strength_sessions WHERE completed=1 AND day BETWEEN ? AND ?",(str(start),str(end)))]

def _validated_sets(plan, sets, completed):
    if not isinstance(sets,dict) or type(completed) is not bool:
        raise ValueError("Invalid workout record.")
    allowed={e["id"] for e in plan["exercises"]}
    result={}
    for key,record in sets.items():
        if key not in allowed or not isinstance(record,dict) or set(record)!={"resistance","reps"}:
            raise ValueError("Choose an exercise from today's workout.")
        resistance=record["resistance"]
        reps=record["reps"]
        if not isinstance(resistance,str) or not resistance.strip() or len(resistance.strip())>48 or any(ord(c)<32 for c in resistance):
            raise ValueError("Enter a resistance description (up to 48 characters).")
        if not isinstance(reps,list) or not 1<=len(reps)<=3 or any(type(rep) is not int or not 1<=rep<=50 for rep in reps):
            raise ValueError("Enter 1 to 3 sets of 1 to 50 reps.")
        result[key]={"resistance":resistance.strip(),"reps":list(reps)}
    if completed and not result:
        raise ValueError("Record at least one exercise before completing a workout.")
    return result

def save_session(day, sets, completed):
    day=_day(day)
    with _connection() as c:
        c.execute("BEGIN IMMEDIATE")
        plan=_plan_for_day(c,day)
        if not plan:
            raise ValueError("No strength workout is available for that date.")
        values=_validated_sets(plan,sets,completed)
        if not values:
            if _exists(c):
                c.execute("DELETE FROM strength_sessions WHERE day=?",(str(day),))
            return
        c.execute("""CREATE TABLE IF NOT EXISTS strength_sessions (
            day TEXT PRIMARY KEY, plan_id TEXT NOT NULL, sets_json TEXT NOT NULL,
            completed INTEGER NOT NULL CHECK(completed IN (0,1))
        )""")
        c.execute("""INSERT INTO strength_sessions(day,plan_id,sets_json,completed) VALUES(?,?,?,?)
            ON CONFLICT(day) DO UPDATE SET plan_id=excluded.plan_id,sets_json=excluded.sets_json,completed=excluded.completed""",
            (str(day),plan["id"],json.dumps(values,sort_keys=True),int(completed)))
