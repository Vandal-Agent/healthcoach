"""Single read-only scoring history used by both web and scheduled recap."""
from datetime import date, timedelta

from food.daily_score import daily_score
from food.daily_workouts import read_workout_completions
from food.day_reviews import read_reviewed_food_days
from food.score_targets import load_targets_for_range

SCORE_START = date(2026, 12, 26)
RECORD_DAYS = 90


def score_with_state(entries, readings, completion, workout_available, targets):
    score = daily_score(entries, readings, bool(completion), targets=targets)
    if not workout_available:
        part = next(p for p in score["parts"] if p["label"] == "Workout / recovery")
        part.update(points=None, detail="Pending: workout records unavailable.")
    if targets is None:
        for part in score["parts"]:
            if part["label"] in ("Protein","Steps","Sleep"):
                part.update(points=None, detail="Pending: scoring references unavailable.")
        score.update(protein_goal_met=False,step_goal_met=False,targets=None)
    score.update(total=sum(p["points"] for p in score["parts"] if p["points"] is not None),
                 complete=all(p["points"] is not None for p in score["parts"]))
    return score


def normalize_tracker(metrics):
    return {"steps": metrics.get("steps"), "sleep_hours": metrics.get("sleep_hours"),
            "active_cals": metrics.get("active_calories"), "total_cals": metrics.get("total_burn"),
            "exercise_minutes": metrics.get("exercise_minutes"), "sleep_score": metrics.get("sleep_score")}


def build_game_history(current, reader):
    end = current - timedelta(days=1)
    start = end - timedelta(days=RECORD_DAYS-1)
    report = {}
    if reader is not None:
        try:
            report = reader(current, "progress", RECORD_DAYS) or {}
        except Exception:
            pass
    health_available = bool(report.get("sheet_available"))
    records = (report.get("completed") or {}).get("records_by_date") or {}
    try:
        food, _ = read_reviewed_food_days(start,end)
        food_available = True
    except Exception:
        food, food_available = {}, False
    try:
        completions = read_workout_completions(start,end)
        workout_available = True
    except Exception:
        completions, workout_available = {}, False
    try:
        targets = load_targets_for_range(start,end)
        targets_available = True
    except Exception:
        targets, targets_available = {}, False
    rows = []
    for offset in range(RECORD_DAYS):
        day = end - timedelta(days=offset)
        readings = normalize_tracker(records.get(day) or records.get(str(day)) or {}) if health_available else {}
        completion = completions.get(day)
        entries = food.get(day, [])
        score = score_with_state(entries, readings, completion, workout_available, targets.get(day))
        if day < SCORE_START or not food_available or not health_available:
            score["complete"] = False
        rows.append({"day":day,"readings":readings,"score":score,"completion":completion,
                     "food_logged":bool(entries),"scoring_started":day>=SCORE_START})
    return {"start":start,"end":end,"rows":rows,"health_available":health_available,
            "food_available":food_available,"workout_available":workout_available,
            "targets_available":targets_available}
