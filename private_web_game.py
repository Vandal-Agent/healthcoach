"""Private, single-user daily challenge and descriptive historical records."""
from datetime import date, timedelta

from flask import abort, flash, redirect, render_template, request, url_for

from food.daily_score import daily_score, leaderboard_summary
from food.daily_coaching import number
from food.daily_workouts import workout_for_day, read_workout_completions, set_workout_completion
from food.day_reviews import read_reviewed_food_days

SCORE_START = date(2026, 12, 26)
RECORD_DAYS = 90


def _score(entries, readings, completion, available):
    score = daily_score(entries, readings, bool(completion))
    if not available:
        workout = next(part for part in score["parts"] if part["label"] == "Workout / recovery")
        workout.update(points=None, detail="Pending: workout records unavailable.")
        score["complete"] = False
    return score


def game_state(day, current, entries, readings, writable, issue):
    if day < SCORE_START:
        return None
    available = True
    try:
        completion = read_workout_completions(day, day).get(day)
    except Exception:
        available, completion = False, None
    return {"workout": workout_for_day(day), "completion": completion,
            "available": available, "score": _score(entries, readings, completion, available),
            "action": issue(("workout", str(day), completion)) if writable and available and day == current else None}


def _normalize(metrics):
    return {"steps": metrics.get("steps"), "sleep_hours": metrics.get("sleep_hours"),
            "active_cals": metrics.get("active_calories"), "total_cals": metrics.get("total_burn"),
            "exercise_minutes": metrics.get("exercise_minutes"), "sleep_score": metrics.get("sleep_score")}


def register_game_routes(app, *, today, selected_day, reader, writable, issue, consume, mutation_lock):
    @app.post("/workout/complete")
    def workout_complete():
        if not writable:
            abort(403, "Workout tracking is not enabled.")
        day = selected_day(request.form.get("day", ""))
        if day != today() or day < SCORE_START:
            abort(400, "Check off today's workout only.")
        kind = request.form.get("kind")
        if kind not in ("workout", "recovery", "undo"):
            abort(400, "Choose workout, recovery, or undo.")
        with mutation_lock:
            try:
                previous = read_workout_completions(day, day).get(day)
            except Exception:
                abort(503, "Workout tracking is unavailable.")
            consume(("workout", str(day), previous))
            if day != today():
                abort(409, "The day changed. Refresh the page.")
            try:
                set_workout_completion(day, None if kind == "undo" else kind)
            except Exception:
                abort(503, "Workout tracking is unavailable.")
        flash("Workout check-off updated.", "success")
        return redirect(url_for("home", day=day)+"#daily-game", code=303)

    @app.get("/leaderboard")
    def leaderboard():
        current = today()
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
            food, _ = read_reviewed_food_days(start, end)
            food_available = True
        except Exception:
            food, food_available = {}, False
        try:
            completions = read_workout_completions(start, end)
            workout_available = True
        except Exception:
            completions, workout_available = {}, False
        rows = []
        for offset in range(RECORD_DAYS):
            day = end - timedelta(days=offset)
            readings = _normalize(records.get(day) or records.get(str(day)) or {}) if health_available else {}
            completion = completions.get(day)
            score = _score(food.get(day, []), readings, completion, workout_available)
            if day < SCORE_START or not food_available or not health_available:
                score["complete"] = False
            rows.append({"day": day, "readings": readings, "score": score, "completion": completion,
                         "scoring_started": day >= SCORE_START})
        summary = leaderboard_summary(rows)
        weekly = rows[:7]
        streak = 0
        for row in rows:
            if row["day"] >= SCORE_START and row["completion"]:
                streak += 1
            else:
                break
        longest_steps = step_run = 0
        for row in rows:
            step_run = step_run + 1 if row["score"]["step_goal_met"] else 0
            longest_steps = max(longest_steps,step_run)
        return render_template("leaderboard.html", current=current, start=start, end=end,
            longest_steps=longest_steps if any(number(r["readings"].get("steps")) is not None for r in rows) else None,
            weekly_logged=sum(bool(food.get(r["day"])) for r in weekly) if food_available else None,
            summary=summary, weekly=weekly, streak=streak if workout_available else None, health_available=health_available,
            food_available=food_available, workout_available=workout_available,
            weekly_protein=sum(r["score"]["protein_goal_met"] for r in weekly if r["scoring_started"]) if food_available else None,
            weekly_steps=sum(r["score"]["step_goal_met"] for r in weekly if r["scoring_started"]) if health_available else None,
            weekly_workouts=sum(bool(r["completion"]) for r in weekly if r["scoring_started"]) if workout_available else None)
