"""Transparent, read-only daily habit score. Missing data earns no assumed points."""
from datetime import timedelta

from food.daily_coaching import fmt, number
from food.score_targets import DEFAULT_TARGETS, validate_targets

PROTEIN_REFERENCE = DEFAULT_TARGETS["protein"]
STEPS_REFERENCE = DEFAULT_TARGETS["steps"]
SLEEP_REFERENCE = DEFAULT_TARGETS["sleep"]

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


def daily_score(entries, readings, workout_completed: bool, *, targets=None) -> dict:
    """Score recorded habits, not calorie intake, burn, or inferred diary completeness."""
    targets = dict(DEFAULT_TARGETS) if targets is None else validate_targets(targets)
    protein_reference, steps_reference, sleep_reference = (targets[key] for key in ("protein", "steps", "sleep"))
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
        protein_detail = f"{fmt(protein)}g logged / {protein_reference}g scoring reference."
    else:
        protein_detail = f"Pending: no food or incomplete protein data. Reference: {protein_reference}g."

    steps = number(readings.get("steps"))
    sleep = _sleep_hours(readings.get("sleep_hours"))
    parts = [
        _part("Food logging", logging_points, 25, logging_detail),
        _part("Protein", _proportional(protein, protein_reference, 20), 20, protein_detail),
        _part("Steps", _proportional(steps, steps_reference, 20), 20,
              f"{fmt(steps)} / {steps_reference:,} steps scoring reference."
              if steps is not None else f"Pending: no recorded steps. Reference: {steps_reference:,} steps."),
        _part("Workout / recovery", 20 if workout_completed else 0, 20,
              "Workout or planned recovery completed." if workout_completed else
              "Workout or planned recovery not marked complete."),
        _part("Sleep", _proportional(sleep, sleep_reference, 15), 15,
              f"{fmt(sleep)}h / {sleep_reference}h scoring reference."
              if sleep is not None else f"Pending: no valid sleep reading. Reference: {sleep_reference}h."),
    ]
    return {
        "targets": targets,
        "parts": parts,
        "total": sum(part["points"] for part in parts if part["points"] is not None),
        "complete": all(part["points"] is not None for part in parts),
        "protein_goal_met": protein is not None and protein >= protein_reference,
        "step_goal_met": steps is not None and steps >= steps_reference,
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
