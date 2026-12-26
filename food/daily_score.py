"""Transparent, read-only daily habit score. Missing data earns no assumed points."""
from datetime import timedelta

from food.daily_coaching import fmt, number

PROTEIN_REFERENCE = 130
STEPS_REFERENCE = 12000
SLEEP_REFERENCE = 7

_MEAL_GROUPS = {
    "breakfast": "breakfast",
    "lunch": "lunch",
    "dinner": "dinner",
    "before breakfast": "snack",
    "school snack": "snack",
    "morning snack": "snack",
    "afternoon snack": "snack",
    "snack": "snack",
    "dessert": "snack",
}


def _part(label, points, maximum, detail):
    return {"label": label, "points": points, "maximum": maximum, "detail": detail}


def _proportional(value, reference, maximum):
    if value is None:
        return None
    # Floor so full credit always means the actual reference was reached.
    return int(min(value / reference, 1) * maximum)


def _sleep_hours(value):
    hours = number(value)
    return hours if hours is not None and 0 < hours <= 24 else None


def daily_score(entries, readings, workout_completed: bool) -> dict:
    """Score recorded habits, not calorie intake, burn, or inferred diary completeness."""
    entries = list(entries or [])
    readings = readings or {}
    groups = {
        _MEAL_GROUPS.get(str(entry.get("meal_category") or "").strip().lower())
        for entry in entries
    } - {None}
    logging_points = (0, 10, 20, 25, 25)[len(groups)] if groups else None
    logging_detail = (
        f"{len(groups)} meal groups logged; 10 points first, 10 second, 5 third (snacks grouped). "
        "This does not measure diary completeness."
        if groups else "Pending: no recognized meal groups logged."
    )

    proteins = [number(entry.get("protein_g")) for entry in entries]
    # Ignore unknown amounts only for scoring eligibility, not as zero grams.
    protein = sum(proteins) if proteins and all(value is not None for value in proteins) else None
    if protein is not None:
        protein_detail = f"{fmt(protein)}g logged / {PROTEIN_REFERENCE}g scoring reference."
    else:
        protein_detail = f"Pending: no food or incomplete protein data. Reference: {PROTEIN_REFERENCE}g."

    steps = number(readings.get("steps"))
    sleep = _sleep_hours(readings.get("sleep_hours"))
    parts = [
        _part("Food logging", logging_points, 25, logging_detail),
        _part("Protein", _proportional(protein, PROTEIN_REFERENCE, 20), 20, protein_detail),
        _part("Steps", _proportional(steps, STEPS_REFERENCE, 20), 20,
              f"{fmt(steps)} / {STEPS_REFERENCE:,} steps scoring reference."
              if steps is not None else f"Pending: no recorded steps. Reference: {STEPS_REFERENCE:,} steps."),
        _part("Workout / recovery", 20 if workout_completed else 0, 20,
              "Workout or planned recovery completed." if workout_completed else
              "Workout or planned recovery not marked complete."),
        _part("Sleep", _proportional(sleep, SLEEP_REFERENCE, 15), 15,
              f"{fmt(sleep)}h / {SLEEP_REFERENCE}h scoring reference."
              if sleep is not None else f"Pending: no valid sleep reading. Reference: {SLEEP_REFERENCE}h."),
    ]
    return {
        "parts": parts,
        "total": sum(part["points"] for part in parts if part["points"] is not None),
        "complete": all(part["points"] is not None for part in parts),
        "protein_goal_met": protein is not None and protein >= PROTEIN_REFERENCE,
        "step_goal_met": steps is not None and steps >= STEPS_REFERENCE,
    }


def leaderboard_summary(rows) -> dict:
    """Summarize completed-day rows supplied by caller; newest row anchors the 7-day window."""
    rows = list(rows)
    completed = [row for row in rows if row["score"]["complete"]]
    best_days = sorted(completed, key=lambda row: (row["score"]["total"], row["day"]),
                       reverse=True)[:5]
    weekly = []
    if rows:
        cutoff = max(row["day"] for row in rows) - timedelta(days=6)
        weekly = [row["score"]["total"] for row in completed if row["day"] >= cutoff]

    records = []
    for key, label, unit in [
        ("steps", "Steps", "steps"),
        ("active_cals", "Active burn", "kcal"),
        ("total_cals", "Total burn", "kcal"),
        ("exercise_minutes", "Exercise", "min"),
        ("sleep_score", "Sleep score", "points"),
    ]:
        candidates = []
        for row in rows:
            value = number((row.get("readings") or {}).get(key))
            if value is None or (key == "sleep_score" and value > 100):
                continue
            if key == "total_cals" and value == 0:
                continue
            if key == "exercise_minutes" and value > 1440:
                continue
            candidates.append((value, row["day"]))
        if candidates:
            value, day = max(candidates)
            records.append({"label": label, "value": value, "day": day, "unit": unit})
    return {
        "best_days": best_days,
        "weekly_average": round(sum(weekly) / len(weekly), 1) if weekly else None,
        "weekly_count": len(weekly),
        "records": records,
    }
