"""Private weekly competition. No peer storage access, no assumed measurements."""
from contextlib import closing
from datetime import date, timedelta
from math import isfinite
from pathlib import Path
import json
import re
import sqlite3

from food import database
from food.daily_coaching import number
from food.day_reviews import read_reviewed_food_days
from food.score_targets import load_targets_for_day, validate_targets
from food.strength_training import completion_days

START = date(2026, 12, 28)
ACTIVITIES = {
    "home_cardio":"Home cardio", "home_strength":"Home strength",
    "home_flexibility":"Home flexibility", "kroc_cardio":"Kroc cardio",
    "kroc_strength":"Kroc strength", "kroc_flexibility":"Kroc flexibility",
}
GOAL_SOURCES = {
    "manual":"Manual checkmark", "strength":"Any strength session", "cardio":"Any cardio session",
    "flexibility":"Any flexibility session", "kroc":"Kroc visit", "meals":"All three meals logged",
    "protein":"Protein target", "steps":"Step target", "sleep":"Sleep target",
}
PARTS = ("Meals", "Protein", "Steps", "Sleep", "Exercise")
MAXIMUM = (12.5,12.5,12.5,12.5,50)


def week_start(day):
    return day - timedelta(days=day.weekday())


def select_week(raw, current):
    day = week_start(current) if raw is None else date.fromisoformat(raw)
    if (raw is not None and raw != str(day)) or day != week_start(day) or not START <= day <= week_start(current):
        raise ValueError("Choose a valid Competition week.")
    return day


def editable_day(day, current):
    return START <= day <= current and current <= week_start(day)+timedelta(days=7)


def _connect(mode="ro"):
    path=Path(database.DATABASE_PATH).resolve()
    conn=sqlite3.connect(f"{path.as_uri()}?mode={mode}",uri=True,timeout=10)
    conn.row_factory=sqlite3.Row
    return conn


def _exists(conn, table):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone())


def _default(start):
    return {"goals":[], "targets":load_targets_for_day(start), "pizza_loss":1.0,"higher_loss":1.5}


def _settings(conn,start):
    if _exists(conn,"competition_settings"):
        row=conn.execute("SELECT settings FROM competition_settings WHERE week<=? ORDER BY week DESC LIMIT 1",(str(start),)).fetchone()
        if row:
            return json.loads(row[0])
    return _default(start)


def load_settings(start):
    with closing(_connect()) as conn:
        return _settings(conn,start)


def validate_goals(goals):
    if not isinstance(goals,list) or len(goals)>10:
        raise ValueError("Choose up to 10 personal goals.")
    ids=set(); names=set(); result=[]
    for g in goals:
        if not isinstance(g,dict) or set(g)!={"id","name","days","source"}:
            raise ValueError("Invalid goal.")
        ident,name,days,source=(g[k] for k in ("id","name","days","source"))
        if (not isinstance(ident,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,32}",ident)
                or ident in ids or not isinstance(name,str) or not name.strip() or len(name.strip())>64
                or any(ord(c)<32 for c in name) or name.strip().casefold() in names
                or type(days) is not int or not 1<=days<=7 or source not in GOAL_SOURCES):
            raise ValueError("Each goal needs a unique name and a target of 1–7 days.")
        ids.add(ident); names.add(name.strip().casefold())
        result.append({"id":ident,"name":name.strip(),"days":days,"source":source})
    return result


def validate_loss(low,high):
    low,high=number(low),number(high)
    if low is None or high is None or not 0.5<=low<=high<=2:
        raise ValueError("Choose weight-change thresholds from 0.5 to 2 lb, higher at least lower.")
    return low,high


def save_settings(current,goals,targets,pizza_loss,higher_loss):
    goals=validate_goals(goals); targets=validate_targets(targets)
    low,high=validate_loss(pizza_loss,higher_loss)
    settings={"goals":goals,"targets":targets,"pizza_loss":low,"higher_loss":high}
    with closing(_connect("rw")) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS competition_settings (week TEXT PRIMARY KEY,settings TEXT NOT NULL)")
        first=not conn.execute("SELECT 1 FROM competition_settings LIMIT 1").fetchone()
        effective=week_start(current)+(timedelta(days=0) if first else timedelta(days=7))
        conn.execute("INSERT INTO competition_settings VALUES (?,?) ON CONFLICT(week) DO UPDATE SET settings=excluded.settings",
                     (str(effective),json.dumps(settings,ensure_ascii=False)))
    return effective


def sharing():
    try:
        with closing(_connect()) as conn:
            row=conn.execute("SELECT scores,weights FROM competition_sharing WHERE id=1").fetchone() if _exists(conn,"competition_sharing") else None
            return {"scores":bool(row and row[0]),"weights":bool(row and row[0] and row[1])}
    except (OSError,sqlite3.Error):
        return {"scores":False,"weights":False}


def set_sharing(scores,weights):
    if type(scores) is not bool or type(weights) is not bool or weights and not scores:
        raise ValueError("Choose explicit sharing settings.")
    with closing(_connect("rw")) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("CREATE TABLE IF NOT EXISTS competition_sharing (id INTEGER PRIMARY KEY CHECK(id=1),scores INTEGER NOT NULL,weights INTEGER NOT NULL)")
        conn.execute("INSERT INTO competition_sharing VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET scores=excluded.scores,weights=excluded.weights",(int(scores),int(weights)))


def get_checkoffs(start,end):
    with closing(_connect()) as conn:
        if not _exists(conn,"competition_checkoff"):
            return {}
        result={}
        for day,key in conn.execute("SELECT day,key FROM competition_checkoff WHERE day BETWEEN ? AND ?",(str(start),str(end))):
            result.setdefault(date.fromisoformat(day),set()).add(key)
        return result


def set_checkoff(day,current,key,checked):
    if not editable_day(day,current) or type(checked) is not bool:
        raise ValueError("This day is outside the review window.")
    with closing(_connect("rw")) as conn,conn:
        conn.execute("BEGIN IMMEDIATE")
        allowed=set(ACTIVITIES)-{"home_strength"}
        allowed.update("goal:"+g["id"] for g in _settings(conn,week_start(day))["goals"] if g["source"]=="manual")
        if key not in allowed:
            raise ValueError("Choose your own manual goal or workout.")
        conn.execute("CREATE TABLE IF NOT EXISTS competition_checkoff (day TEXT NOT NULL,key TEXT NOT NULL,PRIMARY KEY(day,key))")
        if checked:
            conn.execute("INSERT OR IGNORE INTO competition_checkoff VALUES (?,?)",(str(day),key))
        else:
            conn.execute("DELETE FROM competition_checkoff WHERE day=? AND key=?",(str(day),key))


def _part(value, reference):
    return None if value is None or reference is None else min(value/reference,1)*12.5


def daily_points(entries, readings, targets, activities):
    meals=None
    protein=None
    if entries is not None:
        groups={str(e.get("meal_category","")).lower() for e in entries}
        meals=12.5*len(groups & {"breakfast","lunch","dinner"})/3
        values=[number(e.get("protein_g")) for e in entries]
        protein=sum(values) if values and None not in values else None
    readings=readings or {}
    sleep=number(readings.get("sleep_hours"))
    if sleep is not None and not 0<sleep<=24: sleep=None
    refs=targets or {}
    return [meals,_part(protein,refs.get("protein")),_part(number(readings.get("steps")),refs.get("steps")),
            _part(sleep,refs.get("sleep")),None if activities is None else (50 if activities else 0)]


def personal_points(goals,checks):
    if not goals: return 0
    return sum(min(len(set(checks.get(g["id"],[])))/g["days"],1) for g in goals)*20/len(goals)


def weekly_points(days,personal):
    return sum(sum(v for v in parts if v is not None) for parts in days if parts is not None)*.8/7+personal


def reward_status(points,loss,final,low=1.0,high=1.5):
    return [{"name":name,"threshold":n,"loss":required,
             "eligible":bool(final and loss is not None and points>=n and loss+1e-9>=required)}
            for name,n,required in (("Pizza",100,low),("Movie",150,low),("Casino reward · $100",180,high),("Casino reward · $200",200,high))]


_STRETCHES=(
    ("Neck and shoulders","Gentle neck turns","Shoulder rolls","Doorway chest stretch","Seated upper-back reach","Wrist circles"),
    ("Hips and legs","Supported hip circles","Standing calf stretch","Seated hamstring stretch","Supported hip flexor stretch","Ankle circles"),
    ("Full body mobility","Shoulder circles","Standing side reach","Seated trunk rotation","Supported calf stretch","Gentle seated figure-four"),
    ("Back and posture","Wall slides","Gentle chin tucks","Seated side bend","Standing chest opener","Supported hip hinge"),
    ("Balance and mobility","Ankle circles","Supported heel-to-toe stance","Standing hip circles","Shoulder rolls","Seated hamstring stretch"),
    ("Lower body recovery","Easy marching","Supported calf stretch","Seated figure-four","Supported hip flexor stretch","Ankle circles"),
    ("Gentle recovery","Slow breathing","Shoulder circles","Seated trunk rotation","Standing side reach","Calf stretch"),
)
def stretch_for_day(day):
    title,*moves=_STRETCHES[(day-START).days%len(_STRETCHES)]
    return {"title":title,"duration":"15–20 min at your pace","moves":moves}


def _mean_weight(records, start, end):
    values=[]
    for i in range((end-start).days+1):
        day=start+timedelta(days=i)
        value=number((records.get(day) or records.get(str(day)) or {}).get("weight"))
        if value is not None and 50<=value<=700: values.append(value)
    return (sum(values)/len(values) if values else None,len(values))


def _auto(source,activities,parts):
    if source in ("strength","cardio","flexibility"):
        return any(a.endswith("_"+source) for a in activities)
    if source=="kroc": return any(a.startswith("kroc_") for a in activities)
    return parts[{"meals":0,"protein":1,"steps":2,"sleep":3}[source]]==12.5


def _snapshot(conn,start):
    if _exists(conn,"competition_final"):
        row=conn.execute("SELECT snapshot FROM competition_final WHERE week=?",(str(start),)).fetchone()
        if row: return json.loads(row[0])
    return None


def has_final(start):
    with closing(_connect()) as conn:
        return _snapshot(conn,start) is not None


def build_week(start,current,reader,activity_receipts=None):
    """Build own score from private data only. Final snapshots never change."""
    start=select_week(str(start),current)
    with closing(_connect()) as conn:
        cached=_snapshot(conn,start)
    if cached is not None:
        return validate_snapshot(cached,start,current)
    end=min(start+timedelta(days=6),current)
    settings=load_settings(start)
    try:
        # The completed-day report supports 7 or 30 days, not 14.
        # Read 30 to cover both the selected and prior week in one batch.
        report=reader(end+timedelta(days=1),"progress",30) or {} if reader else {}
    except Exception:
        report={}
    available=bool(report.get("sheet_available"))
    records=(report.get("completed") or {}).get("records_by_date") or {} if available else {}
    try:
        food,_=read_reviewed_food_days(start,end)
    except Exception:
        food=None
    try:
        checks=get_checkoffs(start,end)
        with closing(_connect()) as conn:
            strength=set(completion_days(conn,start,end))
        workouts_available=True
    except Exception:
        checks,strength,workouts_available={},set(),False
    goals=settings["goals"]
    goals_checks={g["id"]:[] for g in goals}
    days=[]
    burns={}
    finalized_activity=True
    for i in range(7):
        day=start+timedelta(days=i)
        if day>end:
            days.append(None); continue
        readings=records.get(day) or records.get(str(day)) or {}
        activities=sorted({x for x in checks.get(day,set()) if x in ACTIVITIES}|({"home_strength"} if day in strength else set()))
        parts=daily_points(food.get(day,[]) if food is not None else None,readings,settings["targets"],activities if workouts_available else None)
        received=set(activity_receipts(day) or []) if activity_receipts and day<current else set()
        activity_final=day<current and {"steps","total_calories","active_calories","exercise_minutes"}<=received
        if not activity_final: finalized_activity=False
        burn=number(readings.get("total_burn"))
        if activity_final and burn and burn<20000: burns[str(day)]=burn
        for goal in goals:
            if goal["source"]=="manual":
                complete="goal:"+goal["id"] in checks.get(day,set())
            else:
                complete=_auto(goal["source"],activities,parts)
            if complete: goals_checks[goal["id"]].append(str(day))
        days.append({"parts":parts,"activities":activities,"activity_final":activity_final})
    personal=personal_points(goals,goals_checks)
    past=start+timedelta(days=7)<current
    avg,count=_mean_weight(records,start,end)
    prior,prior_count=_mean_weight(records,start-timedelta(days=7),start-timedelta(days=1))
    loss=prior-avg if count>=3 and prior_count>=3 else None
    # Missing individual readings remain pending and award no points; they
    # do not erase known points. Require functioning data sources and all
    # dated activity receipts before declaring reward eligibility.
    complete=bool(past and available and food is not None and workouts_available and finalized_activity)
    snapshot={"days":days,"goals":[{**g,"checked":goals_checks[g["id"]]} for g in goals],
        "personal":personal,"weekly":weekly_points([d["parts"] if d else None for d in days],personal),
        "closed":past,"complete":complete,"weight":{"average":avg,"prior_average":prior,"count":count,
        "prior_count":prior_count,"loss":loss},"burn":{"average":sum(burns.values())/len(burns) if burns else None,"count":len(burns),"by_day":burns},
        "thresholds":[settings["pizza_loss"],settings["higher_loss"]]}
    validate_snapshot(snapshot,start,current)
    if past and available and food is not None and workouts_available:
        with closing(_connect("rw")) as conn,conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS competition_final (week TEXT PRIMARY KEY,snapshot TEXT NOT NULL)")
            conn.execute("INSERT OR IGNORE INTO competition_final VALUES (?,?)",(str(start),json.dumps(snapshot)))
            return validate_snapshot(_snapshot(conn,start),start,current)
    return snapshot


def _bounded(v,maximum,minimum=0):
    return type(v) in (int,float) and isfinite(v) and minimum<=v<=maximum


def validate_snapshot(s,start,current):
    """Strict value and key allowlist for every nested peer field."""
    if not isinstance(s,dict) or set(s)!={"days","goals","personal","weekly","closed","complete","weight","burn","thresholds"}: raise ValueError("Invalid snapshot")
    if not isinstance(s["days"],list) or len(s["days"])!=7: raise ValueError("Days")
    for i,d in enumerate(s["days"]):
        day=start+timedelta(days=i)
        if d is None:
            if day<=current: raise ValueError("Missing day")
            continue
        if day>current or not isinstance(d,dict) or set(d)!={"parts","activities","activity_final"}: raise ValueError("Day")
        if not isinstance(d["parts"],list) or len(d["parts"])!=5 or any(v is not None and not _bounded(v,m) for v,m in zip(d["parts"],MAXIMUM)): raise ValueError("Points")
        if not isinstance(d["activities"],list) or len(d["activities"])>6 or any(a not in ACTIVITIES for a in d["activities"]) or len(set(d["activities"]))!=len(d["activities"]): raise ValueError("Activity")
        if type(d["activity_final"]) is not bool or (day==current and d["activity_final"]): raise ValueError("Receipt")
    if not isinstance(s["goals"],list): raise ValueError("Goals")
    validate_goals([{k:g[k] for k in ("id","name","days","source")} for g in s["goals"]])
    for goal in s["goals"]:
        if set(goal)!={"id","name","days","source","checked"} or not isinstance(goal["checked"],list) or len(goal["checked"])>7 or len(set(goal["checked"]))!=len(goal["checked"]) or any(not isinstance(d,str) or d not in [str(start+timedelta(days=i)) for i in range(7) if start+timedelta(days=i)<=current] for d in goal["checked"]): raise ValueError("Goal days")
    if not _bounded(s["personal"],20) or not _bounded(s["weekly"],100.0000001): raise ValueError("Total")
    if abs(s["personal"]-personal_points(s["goals"],{g["id"]:g["checked"] for g in s["goals"]}))>1e-7 or abs(s["weekly"]-weekly_points([d["parts"] if d else None for d in s["days"]],s["personal"]))>1e-7: raise ValueError("Invalid total")
    if type(s["closed"]) is not bool or s["closed"]!=(start+timedelta(days=7)<current) or type(s["complete"]) is not bool or s["complete"] and (not s["closed"] or any(d is None or not d["activity_final"] for d in s["days"])): raise ValueError("Week state")
    weight=s["weight"]
    if weight is not None:
        if not isinstance(weight,dict) or set(weight)!={"average","prior_average","count","prior_count","loss"}: raise ValueError("Weight")
        if any(weight[k] is not None and not _bounded(weight[k],700,50) for k in ("average","prior_average")) or any(type(weight[k]) is not int or not 0<=weight[k]<=7 for k in ("count","prior_count")) or weight["loss"] is not None and not _bounded(weight["loss"],650,-650): raise ValueError("Weight")
        if weight["loss"] is not None and (weight["count"]<3 or weight["prior_count"]<3 or weight["average"] is None or weight["prior_average"] is None or abs(weight["prior_average"]-weight["average"]-weight["loss"])>1e-7): raise ValueError("Loss")
    burn=s["burn"]
    if burn is not None and (not isinstance(burn,dict) or set(burn)!={"average","count","by_day"} or type(burn["count"]) is not int or not 0<=burn["count"]<=7 or burn["average"] is not None and not _bounded(burn["average"],20000)): raise ValueError("Burn")
    if burn is not None:
        by_day=burn["by_day"]
        if not isinstance(by_day,dict) or len(by_day)!=burn["count"] or any(k not in [str(start+timedelta(days=i)) for i in range(7)] or not _bounded(v,20000) for k,v in by_day.items()):
            raise ValueError("Burn dates")
    if not isinstance(s["thresholds"],list) or len(s["thresholds"])!=2: raise ValueError("Thresholds")
    if any(not _bounded(v,2,.5) for v in s["thresholds"]):
        raise ValueError("Thresholds")
    validate_loss(*s["thresholds"])
    return s

def format_competition_recap(current,reader,receipts=None,host="healthcoach.tcpbotlab.com"):
    yesterday=current-timedelta(days=1)
    if yesterday<START:
        return ""
    week=build_week(week_start(yesterday),current,reader,receipts)
    row=week["days"][yesterday.weekday()]
    total=sum(v for v in row["parts"] if v is not None) if row else 0
    lines=["Competition",f"Yesterday: {total:.1f}".rstrip("0").rstrip(".")+"/100 points."]
    if not row or not row["activity_final"] or None in row["parts"]:
        lines.append("Some readings are pending; points shown are provisional.")
    stretch=stretch_for_day(current)
    lines.extend([f"Stretching today: {stretch['title']} ({stretch['duration']}).",
        "Choose cardio, Tower strength, stretching, or a Kroc workout at your pace.",
        f"Check off here: https://{host}/competition"])
    return "\n".join(lines)
