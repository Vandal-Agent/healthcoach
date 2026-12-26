"""Read-only check-in based on comparable completed days, not a prescription."""
from datetime import date, timedelta
from statistics import mean

from food.daily_coaching import calorie_range, number

_DAYS_PER_WEEK = 7
_MIN_WEIGHT_DAYS = 3
_MIN_BURN_DAYS = 5
_PACE_REVIEW_LB = 0.5
_BURN_REVIEW_KCAL = 200


def _rows(report, today):
    if not isinstance(report, dict) or not report.get("sheet_available"):
        return {}
    completed = report.get("completed") or {}
    source = completed.get("records_by_date") or {}
    if not isinstance(source, dict):
        return {}
    rows, conflicts = {}, set()
    for key, values in source.items():
        try:
            day = date.fromisoformat(str(key))
        except ValueError:
            continue
        if not today - timedelta(days=14) <= day < today or not isinstance(values, dict):
            continue
        weight = number(values.get("weight"))
        burn = number(values.get("total_burn"))
        pair = (
            weight if weight is not None and 50 <= weight <= 700 else None,
            burn if burn is not None and 0 < burn <= 10000 else None,
        )
        if day in rows and rows[day] != pair:
            conflicts.add(day)
        rows[day] = pair
    for day in conflicts:
        rows.pop(day, None)
    return rows


def _window(rows, end):
    start = end - timedelta(days=_DAYS_PER_WEEK-1)
    pairs = [pair for day,pair in rows.items() if start <= day <= end]
    weights = [w for w,_ in pairs if w is not None]
    burns = [b for _,b in pairs if b is not None]
    return {"start":start,"end":end,
            "weight_count":len(weights),"weight_avg": mean(weights) if weights else None,
            "burn_count":len(burns),"burn_avg": mean(burns) if burns else None}


def build_check_in(report, state, today):
    """Return descriptive observations; never infer intake or modify saved targets."""
    rows = _rows(report, today)
    latest = _window(rows, today-timedelta(days=1))
    earlier = _window(rows, today-timedelta(days=8))
    comparable = min(latest["weight_count"], earlier["weight_count"]) >= _MIN_WEIGHT_DAYS
    adequate = comparable and latest["burn_count"] >= _MIN_BURN_DAYS
    goal = (state or {}).get("goal")
    calculation = (state or {}).get("calculation") or {}
    saved_range = calorie_range(calculation)
    weekly_loss = earlier["weight_avg"]-latest["weight_avg"] if comparable else None
    result = {"latest":latest,"earlier":earlier,"weekly_loss":weekly_loss,"adequate":adequate,
              "goal":goal,"calculation":calculation,"saved_range":saved_range,
              "required_weekly_loss":None}
    def finish(status,advice):
        result.update(status=status,advice=advice)
        return result

    if not isinstance(report,dict) or not report.get("sheet_available"):
        return finish("tracker_unavailable","Health Tracker is unavailable. Check your sync and try again; no change is suggested.")
    if state is None:
        return finish("goal_unavailable","Your saved goal could not be read. Try again before considering any adjustment.")
    if not goal:
        return finish("no_goal","There is no active weight goal. Open the goal editor if you want to set one.")
    if not adequate:
        return finish("insufficient","Keep recording consistent weights and positive total-burn readings. More completed-day data is needed before suggesting an adjustment.")
    target = number(goal.get("target_weight"))
    try:
        target_date = date.fromisoformat(str(goal.get("target_date")))
    except ValueError:
        target_date = None
    if target is None or not 75 <= target <= 700 or target_date is None:
        return finish("date_review","Your saved goal details need review. Open the goal editor before making an adjustment.")
    if latest["weight_avg"] <= target:
        return finish("goal_reached","Your latest average is at or below the saved goal. Review your next goal or maintenance plan rather than assuming you should lose more.")
    if target_date <= today:
        return finish("date_review","Your target date has arrived or passed. Consider a revised date in the goal editor rather than trying to make up lost time.")
    required = (latest["weight_avg"]-target)*7/(target_date-today).days
    result["required_weekly_loss"] = required
    if weekly_loss > 2:
        return finish("rapid","The recent average changed by more than 2 lb downward. Weight naturally fluctuates; review your trend and discuss unexpectedly rapid or persistent changes with your healthcare professional. Do not aim for faster loss.")
    if required > 2 or calculation.get("safely_reachable") in (0,False):
        return finish("date_review","The current target date may be too ambitious. Consider a later date in the goal editor rather than intensifying restriction.")
    if saved_range[0] is None:
        return finish("no_calculation","Your goal has no saved calorie range. Use the goal editor to preview a calculation; nothing changes without confirmation.")
    saved_burn = number(calculation.get("average_daily_burn"))
    if saved_burn and abs(latest["burn_avg"]-saved_burn)>=_BURN_REVIEW_KCAL:
        return finish("burn_changed","Your recent recorded burn differs from the estimate used for your saved range. Review your goal calculation after checking sync and wear time. This does not mean you need to eat less.")
    if weekly_loss < required-_PACE_REVIEW_LB:
        return finish("slower","The recent average changed more slowly than the rough pace needed for your date. Keep regular meals and consistent records; consider reviewing the date, not automatically lowering calories.")
    if weekly_loss > required+_PACE_REVIEW_LB:
        return finish("faster","The recent average changed faster than the rough pace needed for your date. Review your trend and saved goal; there is no need to accelerate further.")
    return finish("steady","The recent average change is close to the rough pace needed for your target date. No automatic adjustment is suggested; keep recording consistently.")
