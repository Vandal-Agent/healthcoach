"""Shared weight goal records: read-only planning and atomic explicit web save."""
from datetime import date, timedelta
from hashlib import sha256
from json import dumps
from pathlib import Path

from food import database, goals
from food.daily_coaching import DAILY_PROTEIN_GOAL_G, calorie_range, number

CALC_FIELDS = (
    "calculation_date", "current_weight", "average_daily_burn", "burn_days",
    "days_remaining", "required_weekly_loss", "required_daily_deficit",
    "planned_daily_deficit", "calorie_target_low", "calorie_target_high",
    "safely_reachable", "projected_weight", "limiting_reason",
)

def stamp(value):
    return sha256(dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()

def _state(conn):
    row = conn.execute("SELECT * FROM weight_goals WHERE status='active'").fetchone()
    goal = dict(row) if row else None
    calc = None
    if goal:
        row = conn.execute("""SELECT * FROM weight_goal_calculations WHERE weight_goal_id=?
            ORDER BY weight_goal_calculation_id DESC LIMIT 1""", (goal["weight_goal_id"],)).fetchone()
        calc = dict(row) if row else None
    return {"goal":goal,"calculation":calc}

def goal_state():
    if not Path(database.DATABASE_PATH).is_file():
        raise FileNotFoundError("Food database unavailable.")
    with database.get_connection(database.DATABASE_PATH) as conn:
        conn.execute("BEGIN")
        return _state(conn)

def health_inputs(report, today):
    """Latest valid official weight, up to seven distinct positive completed burn days."""
    if not report or not report.get("sheet_available"):
        raise ValueError("Health Tracker is unavailable. Try again after syncing.")
    records = (report.get("completed") or {}).get("records_by_date") or {}
    rows = {}
    for key, metrics in records.items():
        try:
            day = date.fromisoformat(str(key))
        except ValueError:
            continue
        if today-timedelta(days=29) <= day <= today and isinstance(metrics,dict):
            rows[day] = metrics
    weights = [(d,number(r.get("weight"))) for d,r in sorted(rows.items(),reverse=True)]
    weights = [(d,w) for d,w in weights if w is not None and 50<=w<=700]
    burns = [(d,number(r.get("total_burn"))) for d,r in sorted(rows.items(),reverse=True) if d<today]
    burns = [(d,b) for d,b in burns if b is not None and 0<b<=10000][:7]
    if not weights:
        raise ValueError("Record a recent official weight first.")
    if len(burns)<goals.MINIMUM_BURN_DAYS:
        raise ValueError("At least 3 completed days of positive total-burn data are needed. Your saved targets are unchanged.")
    return {"weight_date":weights[0][0].isoformat(),"current_weight":weights[0][1],
            "burn_days":len(burns),"average_daily_burn":sum(b for _,b in burns)/len(burns),
            "burn_readings":[(d.isoformat(),b) for d,b in burns]}

def calculate_plan(state, inputs, target_weight, target_date, today):
    weight=number(target_weight)
    if weight is None or not 75<=weight<=700:
        raise ValueError("Enter a goal weight between 75 and 700 lb.")
    goal=state["goal"]
    starting=goal["start_weight"] if goal else inputs["current_weight"]
    if weight>=starting or weight>=inputs["current_weight"]:
        raise ValueError("Choose a weight-loss goal below your current and starting weight.")
    if target_date<=today or target_date>today+timedelta(days=3650):
        raise ValueError("Choose a future goal date within ten years.")
    calculation=goals.calculate_weight_goal(current_date=today,current_weight=inputs["current_weight"],
        target_weight=weight,target_date=target_date,average_daily_burn=inputs["average_daily_burn"],
        burn_days=inputs["burn_days"])
    return {"target_weight":weight,"target_date":target_date.isoformat(),"inputs":inputs,
            "calculation":calculation}

def suggested_targets(calculation):
    """Editable illustrative split; sums equal range midpoint and existing protein goal."""
    low,high=calorie_range(calculation)
    if low is None:
        return None
    midpoint=(low+high)/2
    calories=[round(midpoint*part/5)*5 for part in (.25,.30,.35)]
    calories.append(midpoint-sum(calories))
    protein=[round(DAILY_PROTEIN_GOAL_G*part/130) for part in (35,40,40)]
    protein.append(DAILY_PROTEIN_GOAL_G-sum(protein))
    return {meal:{"calories":cal,"protein":p} for meal,cal,p in
            zip(("breakfast","lunch","dinner","snack"),calories,protein)}

def save_confirmed_plan(plan, expected):
    """Atomically save the chosen goal and its exact previewed calculation."""
    calc=plan["calculation"]
    timestamp=database.current_timestamp()
    with database.get_connection(database.DATABASE_PATH) as conn:
        conn.execute("BEGIN IMMEDIATE")
        state=_state(conn)
        if stamp(state)!=expected:
            raise ValueError("Your goal changed. Reopen the editor to preview again.")
        goal=state["goal"]
        if goal:
            goal_id=goal["weight_goal_id"]
            conn.execute("""UPDATE weight_goals SET target_weight=?,target_date=?,updated_at=?
              WHERE weight_goal_id=? AND status='active'""",
                (plan["target_weight"],plan["target_date"],timestamp,goal_id))
        else:
            cursor=conn.execute("""INSERT INTO weight_goals(start_date,start_weight,target_weight,target_date,
                status,created_at,updated_at) VALUES (?,?,?,?,'active',?,?)""",
                (calc["calculation_date"],calc["current_weight"],plan["target_weight"],
                 plan["target_date"],timestamp,timestamp))
            goal_id=cursor.lastrowid
        fields="weight_goal_id,"+",".join(CALC_FIELDS)+",created_at"
        values=[goal_id]+[int(calc[k]) if k=="safely_reachable" else calc[k] for k in CALC_FIELDS]+[timestamp]
        conn.execute(f"INSERT INTO weight_goal_calculations ({fields}) VALUES ({','.join('?' for _ in values)})",values)
