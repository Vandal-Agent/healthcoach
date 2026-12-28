"""Pure, concise recap for the existing Telegram morning report."""
from datetime import timedelta

from food.daily_workouts import workout_for_day
from food.strength_training import PROGRAM_START

GAME_URL = "https://healthcoach.tcpbotlab.com/#daily-game"


def _has_recorded_score(row):
    # An unchecked workout is 0 points by design. That alone is not
    # evidence that any actual activity or food/health data was recorded.
    if row.get("completion") in {"workout", "recovery"}:
        return True
    return any(part.get("points") is not None
               and part.get("label") != "Workout / recovery"
               for part in row["score"].get("parts", ()))


def format_game_recap(*, today, rows) -> str:
    """Format prior completed-date rows; no reads, writes, or dispatch here."""
    yesterday = today - timedelta(days=1)
    cutoff = today - timedelta(days=90)
    rows = list(rows or ())
    row = next((r for r in rows if r["day"] == yesterday and r.get("scoring_started")), None)
    lines = ["Daily Game"]
    if row is None or not _has_recorded_score(row):
        lines.append("Yesterday's score is not yet available.")
    else:
        score = row["score"]
        lines.append(f"Yesterday: {score['total']}/100 points.")
        if not score["complete"]:
            lines.append("Score pending: some records are missing or unavailable.")
        else:
            prior = [r["score"]["total"] for r in rows
                     if cutoff <= r["day"] < yesterday and r.get("scoring_started")
                     and r["score"]["complete"] and _has_recorded_score(r)]
            if not prior:
                lines.append("First complete score in this 90-day window.")
            elif score["total"] > max(prior):
                lines.append("New 90-day best!")
            elif score["total"] == max(prior):
                lines.append("Tied your 90-day best!")
    eligible = [r["score"]["total"] for r in rows
                if cutoff <= r["day"] <= yesterday and r.get("scoring_started")
                and r["score"]["complete"] and _has_recorded_score(r)]
    lines.append(f"90-day best score: {max(eligible)}/100." if eligible
                 else "90-day best score: not yet available.")
    workout = workout_for_day(today)
    lines.append("")
    if today >= PROGRAM_START:
        lines.extend(["Tower 200: open your next workout if today is a strength day (20–30 min at your pace).",
                      "https://healthcoach.tcpbotlab.com/strength",
                      "Optional alternative:"])
    lines.extend([
        f"Today's {'recovery' if workout['category']=='recovery' else 'workout'}: {workout['title']} ({workout['duration']}).",
        workout["url"],
        "Choose a comfortable workout or recovery; both earn equal credit.",
        f"Check off here: {GAME_URL}",
    ])
    return "\n".join(lines)
