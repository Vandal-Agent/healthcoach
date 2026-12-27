"""Read-only afternoon coaching based on the Food Ledger and saved goals."""
from math import isfinite

from instance_settings import daily_protein_goal

DAILY_PROTEIN_GOAL_G = daily_protein_goal()
EARLY_PROTEIN_MEALS = {"breakfast", "school snack", "lunch"}


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if isfinite(result) and result >= 0 else None


def fmt(value):
    return f"{value:,.1f}".rstrip("0").rstrip(".")


def nutrient_summary(entries, key):
    values = [number(entry.get(key)) for entry in entries]
    return sum(value for value in values if value is not None), any(value is None for value in values)


def calorie_range(calculation):
    calculation = calculation or {}
    low = number(calculation.get("calorie_target_low"))
    high = number(calculation.get("calorie_target_high"))
    return (low, high) if low is not None and high is not None and 0 < low <= high else (None, None)


def goal_target(goals, kind):
    for goal in goals or []:
        if goal.get("type") == kind:
            target = number(goal.get("target"))
            if target is not None and target > 0:
                return target
    return None


def choose_protein_food(pantry_items, recipes, *, remaining_calories, protein_gap, logged_food_ids):
    """Select one already-saved serving; do not assume stock or invent portions."""
    candidates = []
    for source, records in (("Pantry", pantry_items), ("saved recipe", recipes)):
        for item in records or []:
            if not item.get("food_id") or item.get("verification_source") in {
                "archived_user_food", "consolidated_food_record"
            }:
                continue
            status = item.get("verification_status")
            if source == "Pantry" and status != "verified":
                continue
            if source == "saved recipe" and (
                status not in {"verified", "estimated"}
                or str(item.get("meal_type") or "").lower() not in {"lunch", "dinner"}
            ):
                continue
            calories = number(item.get("calories"))
            protein = number(item.get("protein_g"))
            name = item.get("display_name") or item.get("canonical_name")
            serving = item.get("serving_description")
            if (not name or not serving or calories is None or protein is None
                or calories <= 0 or calories > remaining_calories or protein < min(10, protein_gap)
                or protein * 4 > calories + 10):
                continue
            # Prefer useful protein, variety, then fewer calories for comparable protein.
            key = (min(protein, protein_gap), item["food_id"] not in logged_food_ids,
                   -calories, str(name).casefold())
            candidates.append((key, name, serving, calories, protein, source, status))
    if not candidates:
        return None
    _, name, serving, calories, protein, source, status = max(candidates, key=lambda candidate: candidate[0])
    estimate = " (estimated recipe nutrition)" if status == "estimated" else ""
    return (f"If you still have it, consider {name} ({serving}) from your {source}: "
            f"{fmt(calories)} calories and {fmt(protein)}g protein{estimate}.")


def format_afternoon_coaching(*, entries, metrics, goals, calculation, pantry_items=(), recipes=()):
    lines = ["1:30 PM check-in", "", "Based on food logged so far."]
    low, high = calorie_range(calculation)
    step_goal = goal_target(goals, "steps_daily")
    early_goal = goal_target(goals, "protein_early")
    metrics = metrics or {}
    steps = number(metrics.get("steps"))
    exercise = number(metrics.get("exercise_minutes"))

    if not entries:
        lines.append(f"Daily protein goal: {DAILY_PROTEIN_GOAL_G}g")
        if high is not None:
            lines.append(f"Saved calorie target: {fmt(low)}–{fmt(high)}")
        else:
            lines.append("No saved calorie target available.")

    if entries is None:
        lines.append("Your food log is unavailable right now; no calorie or protein totals were assumed.")
        action = "Check today's detailed report when it is available."
    elif not entries:
        lines.append("No food logged yet today. Calories and protein eaten are unknown.")
        action = "Log anything you've eaten before using the remaining-calorie or protein targets."
    else:
        calories, missing_calories = nutrient_summary(entries, "calories")
        protein, missing_protein = nutrient_summary(entries, "protein_g")
        lines.append(f"Calories logged: {fmt(calories)}" + (" (known values only)" if missing_calories else ""))
        if high is None:
            lines.append("No saved calorie target available.")
        else:
            lines.append(f"Saved calorie target: {fmt(low)}–{fmt(high)}")
            if missing_calories:
                lines.append("Calories remaining: unknown because nutrition is incomplete.")
            elif calories < low:
                lines.append(f"Calories remaining to saved range: {fmt(low-calories)}–{fmt(high-calories)}")
            elif calories <= high:
                lines.append(f"Within saved range; {fmt(high-calories)} calories to its upper end.")
            else:
                lines.append(f"Logged calories are {fmt(calories-high)} above the saved range.")
        if missing_protein:
            lines.append(f"Daily protein: {fmt(protein)}g known / {DAILY_PROTEIN_GOAL_G}g goal (incomplete)")
        else:
            gap = max(0, DAILY_PROTEIN_GOAL_G - protein)
            lines.append(f"Daily protein: {fmt(protein)} / {DAILY_PROTEIN_GOAL_G}g"
                         + (f" ({fmt(gap)}g remaining)" if gap else " (goal met)"))
        if early_goal is not None:
            early_entries = [entry for entry in entries if entry.get("meal_category") in EARLY_PROTEIN_MEALS]
            early_protein, incomplete_early = nutrient_summary(early_entries, "protein_g")
            if not early_entries:
                lines.append(f"Early-day protein: no early meals logged / {fmt(early_goal)}g goal")
            elif incomplete_early:
                lines.append(f"Early-day protein: {fmt(early_protein)}g known / {fmt(early_goal)}g goal (incomplete)")
            else:
                lines.append(f"Early-day protein: {fmt(early_protein)} / {fmt(early_goal)}g" +
                             (" (goal met)" if early_protein >= early_goal else ""))
        if missing_calories or missing_protein:
            action = "Review the incomplete food entries in today's detailed report before using the remaining targets."
        elif high is None:
            action = "Review your saved calorie target when convenient; keep logging meals as usual."
        elif calories >= high:
            action = "Keep logging the rest of the day; there's no need to compensate for a number on the report."
        elif protein < DAILY_PROTEIN_GOAL_G:
            action = choose_protein_food(
                pantry_items, recipes, remaining_calories=high-calories,
                protein_gap=DAILY_PROTEIN_GOAL_G-protein,
                logged_food_ids={entry.get("food_id") for entry in entries},
            ) or "No saved high-protein serving fits the remaining range. Plan a balanced meal if you're hungry and keep logging."
        elif step_goal is not None and steps is not None and steps < step_goal:
            action = "If you feel up to it, take a comfortable short walk later today."
        else:
            action = "Keep logging the rest of your day and choose a balanced meal when you're hungry."

    if steps is None:
        lines.append("Steps: not recorded")
    elif step_goal is None:
        lines.append(f"Steps: {fmt(steps)}")
    else:
        lines.append(f"Steps: {fmt(steps)} / {fmt(step_goal)}" +
                     (" (goal met)" if steps >= step_goal else ""))
    lines.append("Exercise: not recorded" if exercise is None else f"Exercise: {fmt(exercise)} min")
    lines.extend(["", f"Next step: {action}"])
    return "\n".join(lines)
