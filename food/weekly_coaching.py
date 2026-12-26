"""Deterministic coaching from completed-day records, independent of UI or AI."""
from math import fsum

from food.daily_coaching import DAILY_PROTEIN_GOAL_G, calorie_range, fmt, goal_target, number


def build_weekly_review(records, *, active_goals, calculation, food_available):
    """Use only comparable, recorded values. Never infer missing intake or targets."""
    days = len(records)
    summary, goal_lines, strengths, improvements, actions = [], [], [], [], []

    def values(key, eligible=None):
        result = []
        for row in records:
            value = number(row.get(key))
            if value is None or (eligible and not row.get(eligible)):
                continue
            if key == "weight" and not 50 <= value <= 700:
                continue
            if key == "sleep_hours" and not 0 < value <= 24:
                continue
            result.append(value)
        return result

    def average(items):
        # Scale before summing (avoid overflow from imported values).
        return fsum(value / len(items) for value in items)

    def metric(label, key, unit="", eligible=None):
        items = values(key, eligible)
        if not items:
            summary.append(f"{label}: not recorded" + (" on eligible days" if eligible else ""))
            return
        avg = average(items)
        if key == "sleep_hours":
            hours, minutes = divmod(round(avg * 60), 60)
            rendered = f"{hours}h {minutes:02d}m"
            extra = ""
        else:
            rendered = f"{fmt(avg)}{unit}"
            extra = " average"
        coverage = "eligible days" if eligible else "days recorded"
        summary.append(f"{label}: {rendered}{extra} ({len(items)} of {days} {coverage})")

    def goal(label, items, predicate, target, eligible):
        coverage = "eligible days" if eligible else "recorded days"
        hits = sum(predicate(v) for v in items)
        if not items:
            goal_lines.append(f"{label}: No eligible readings ({target}).")
        else:
            goal_lines.append(f"{label}: {hits} of {len(items)} {coverage} met {target} "
                              f"({len(items)} of {days} days assessable).")
            if hits:
                strengths.append(f"{label} target met on {hits} of {len(items)} {coverage}.")
        return len(items) - hits

    logged = sum(bool(r.get("entries_count")) for r in records)
    calories = values("dietary_cals", "cal_eligible")
    protein = values("protein", "protein_eligible")
    if not food_available:
        summary.append("Food Ledger unavailable; calorie and protein totals were not assumed.")
        improvements.append("Food progress cannot be assessed right now.")
        actions.append("Check the Food Ledger again when it is available.")
    else:
        summary.append(f"{logged} of {days} days have food logged." if logged else
                       f"No food logged across these {days} days.")
        metric("Calories logged", "dietary_cals", " kcal", "cal_eligible")
        metric("Protein logged", "protein", "g", "protein_eligible")
        uncertain = days - len(protein)
        if uncertain:
            improvements.append(f"{uncertain} of {days} days lack an eligible full calorie/protein log. "
                                "Low or partial logs may be incomplete, not missed goals.")
            actions.append("Review missing or partial days in Food history; add anything you forgot.")
        elif days:
            strengths.append(f"Calories and protein are assessable on all {days} of {days} days.")

    low, high = calorie_range(calculation)
    calorie_action = None
    if low is None:
        goal_lines.append("No saved calorie target available.")
    else:
        missed = goal("Calories", calories, lambda x: low <= x <= high,
                      f"{fmt(low)}–{fmt(high)} kcal", True)
        if missed:
            above = sum(v > high for v in calories)
            below = sum(v < low for v in calories)
            improvements.append(f"Eligible calorie logs: {below} below and {above} above the saved range.")
            if above:
                calorie_action = "Review portions in recurring meals against your saved range; keep regular meals rather than compensating for past days."
            elif below:
                calorie_action = "Check whether any food was missed; keep regular meals instead of aiming for a lower total."
    missed_protein = goal("Protein", protein, lambda x: x >= DAILY_PROTEIN_GOAL_G,
                          f"{DAILY_PROTEIN_GOAL_G}g", True)
    if missed_protein:
        improvements.append(f"Protein was below the saved daily goal on {missed_protein} eligible day(s).")
        actions.append("Choose an easy protein-rich food for breakfast or lunch and log it consistently.")
    early = goal_target(active_goals, "protein_early")
    if early is not None:
        goal("Early protein (breakfast, school snack, lunch)", values("early_protein", "early_eligible"),
             lambda x: x >= early, f"{fmt(early)}g", True)
    steps = values("steps")
    metric("Steps", "steps")
    metric("Exercise", "exercise_minutes", " min")
    metric("Total burn", "total_burn", " kcal")
    step_target = goal_target(active_goals, "steps_daily")
    missed_steps = 0
    if step_target is not None:
        missed_steps = goal("Steps", steps, lambda x: x >= step_target, f"{fmt(step_target)} steps", False)
        if missed_steps:
            improvements.append(f"Steps were below the saved goal on {missed_steps} recorded day(s).")
            actions.append("If you feel up to it, plan a comfortable short walk on quieter days.")
    else:
        goal_lines.append("No saved daily step target available.")
    if len(steps) < days:
        improvements.append(f"Steps were not recorded on {days-len(steps)} day(s).")

    weights = values("weight")
    if not weights:
        summary.append("Weight: not recorded.")
    else:
        change = (f"; first to last {weights[0]:.1f} → {weights[-1]:.1f} lb "
                  f"({weights[-1]-weights[0]:+.1f} lb)" if len(weights) >= 2
                  else "; not enough readings to compare")
        summary.append(f"Weight: {fmt(average(weights))} lb average ({len(weights)} of {days} days recorded){change}.")
    metric("Sleep", "sleep_hours")
    sleep = values("sleep_hours")
    if len(sleep) < days:
        improvements.append(f"Sleep was not recorded on {days-len(sleep)} day(s).")
        actions.append("Record sleep manually in the morning when your watch was off.")
    if calorie_action:
        actions.append(calorie_action)
    if not strengths:
        strengths.append("No goal successes can be established from the available eligible data."
                         if not (calories or protein or steps) else
                         "You have recorded data to build on next week.")
    if not improvements:
        improvements.append("Keep the existing routine steady; no new targets are needed.")
    if not actions:
        actions.append("Keep logging meals and checking your daily progress.")
    if len(actions) == 1:
        actions.append("Review the progress charts next week before considering any goal changes.")
    return {"summary": summary, "goals": goal_lines, "strengths": strengths,
            "improvements": improvements, "actions": actions[:2],
            "note": "Logged nutrition may not include everything eaten. Weight change describes recorded readings, not predicted fat loss. Goals have not been changed."}


def format_weekly_review(result):
    sections = [("Summary", "summary"), ("Goal consistency", "goals"),
                ("What went well", "strengths"), ("What to review", "improvements"),
                ("Next-week focus", "actions")]
    lines = ["Weekly coaching review"]
    for title, key in sections:
        lines.extend(["", title, *[f"- {line}" for line in result[key]]])
    lines.extend(["", result["note"]])
    return "\n".join(lines)
