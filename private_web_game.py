"""Private, single-user daily challenge and descriptive historical records."""
from datetime import date, timedelta

from flask import abort, flash, redirect, render_template, request, url_for

from food.daily_score import leaderboard_summary
from food.daily_coaching import number
from food.daily_workouts import workout_for_day, read_workout_completions, read_daily_checkoffs, set_workout_completion
from food.strength_training import plan_for_day, read_session
from food.game_history import SCORE_START, score_with_state, build_game_history
from food.score_targets import load_targets_for_day, validate_targets, save_targets

def game_state(day, current, entries, readings, writable, issue):
    if day < SCORE_START:
        return None
    available = True
    try:
        completion = read_workout_completions(day, day).get(day)
        checkoff = read_daily_checkoffs(day, day).get(day)
        strength = read_session(day)
        strength_plan = plan_for_day(day) if day == current or strength else None
    except Exception:
        available, completion, checkoff, strength, strength_plan = False, None, None, None, None
    try:
        targets = load_targets_for_day(day)
    except Exception:
        targets = None
    return {"workout": workout_for_day(day), "completion": completion,
            "checkoff": checkoff, "strength": strength, "strength_plan": strength_plan,
            "available": available, "score": score_with_state(entries, readings, completion, available, targets),
            "action": issue(("workout", str(day), checkoff)) if writable and available and day == current else None}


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
                previous = read_daily_checkoffs(day, day).get(day)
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
        history = build_game_history(current,reader)
        rows, start, end = history["rows"], history["start"], history["end"]
        health_available = history["health_available"]
        food_available = history["food_available"]
        workout_available = history["workout_available"]
        targets_available = history["targets_available"]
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
            longest_steps=longest_steps if targets_available and any(number(r["readings"].get("steps")) is not None for r in rows) else None,
            weekly_logged=sum(r["food_logged"] for r in weekly) if food_available else None,
            summary=summary, weekly=weekly, streak=streak if workout_available else None, health_available=health_available,
            food_available=food_available, workout_available=workout_available, targets_available=targets_available,
            weekly_protein=sum(r["score"]["protein_goal_met"] for r in weekly if r["scoring_started"]) if food_available and targets_available else None,
            weekly_steps=sum(r["score"]["step_goal_met"] for r in weekly if r["scoring_started"]) if health_available and targets_available else None,
            weekly_workouts=sum(bool(r["completion"]) for r in weekly if r["scoring_started"]) if workout_available else None)

    @app.route("/score-settings",methods=["GET","POST"])
    def score_settings():
        current = today()
        effective = current+timedelta(days=1)
        if request.method == "POST":
            if not writable:
                abort(403,"Scoring settings are read-only.")
            if request.form.get("day") != str(effective):
                abort(400,"Scoring settings take effect tomorrow. Reopen the page.")
            try:
                new = validate_targets({key:request.form.get(key) for key in ("protein","steps","sleep")})
            except ValueError as exc:
                abort(400,str(exc))
        with mutation_lock:
            try:
                current_targets = load_targets_for_day(current)
                tomorrow_targets = load_targets_for_day(effective)
            except Exception:
                abort(503,"Scoring settings are unavailable.")
            binding = ("score-settings",str(effective),tuple(tomorrow_targets[key] for key in ("protein","steps","sleep")))
            if request.method == "POST":
                consume(binding)
                if today() != current:
                    abort(409,"The day changed. Reopen the page.")
                try:
                    save_targets(effective_day=effective,targets=new,expected=tomorrow_targets,today=current)
                except ValueError as exc:
                    abort(409,str(exc))
                except Exception:
                    abort(503,"Could not save scoring references.")
                flash(f"Scoring references saved for {effective}. Health and nutrition goals are unchanged.","success")
                return redirect(url_for("score_settings"),code=303)
            return render_template("score_settings.html",current=current,effective=effective,
                current_targets=current_targets,targets=tomorrow_targets,action=issue(binding) if writable else None)
