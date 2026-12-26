"""Authenticated settings and read-only progress for optional meal targets."""
import sqlite3
from flask import abort, flash, redirect, render_template, request, url_for

from food import meal_targets, goals
from food.daily_coaching import calorie_range, DAILY_PROTEIN_GOAL_G


def dashboard_meal_targets(entries):
    try:
        return meal_targets.progress(entries,meal_targets.load_targets()), True
    except sqlite3.Error:
        return {}, False


def input_value(value):
    if value is None:
        return ""
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def register_meal_target_routes(app, *, issue, consume, mutation_lock, writable):
    @app.route("/meal-targets",methods=["GET","POST"])
    def meal_targets_settings():
        if request.method=="POST" and not writable:
            abort(403,"Meal target settings are read-only.")
        with mutation_lock:
            try:
                targets=meal_targets.load_targets()
            except sqlite3.Error:
                abort(503,"Meal target settings are unavailable. Try again shortly.")
            fingerprint=meal_targets.fingerprint(targets)
            binding=("meal-targets",fingerprint)
            if request.method=="POST":
                new_targets=meal_targets.blank_targets()
                for category in meal_targets.CATEGORIES:
                    for nutrient in meal_targets.NUTRIENTS:
                        raw=request.form.get(f"{category}_{nutrient}")
                        if raw is None:
                            abort(400,"All target fields are required. Leave unused targets blank.")
                        try:
                            new_targets[category][nutrient]=float(raw.strip()) if raw.strip() else None
                        except (ValueError,OverflowError):
                            abort(400,"Enter a valid positive target or leave the field blank.")
                try:
                    meal_targets.validate_targets(new_targets)
                except ValueError as exc:
                    abort(400,str(exc))
                consume(binding)
                try:
                    meal_targets.save_targets(new_targets,fingerprint)
                except ValueError as exc:
                    abort(409,str(exc))
                except sqlite3.Error:
                    abort(503,"Could not save targets. No changes were made.")
                flash("Meal targets saved. Daily goals and food logs are unchanged.","success")
                return redirect(url_for("meal_targets_settings"),code=303)
            try:
                low,high=calorie_range(goals.get_latest_weight_goal_calculation())
            except Exception:
                low,high=None,None
            suggestion = False
            if writable and request.args.get("suggest") == "1":
                from food.web_goal_planning import suggested_targets
                preset = suggested_targets({"calorie_target_low":low,"calorie_target_high":high})
                if preset:
                    targets = preset
                    suggestion = True
            return render_template("meal_targets.html",targets=targets,sums=meal_targets.target_sums(targets),suggestion=suggestion,
                low=low,high=high,protein_goal=DAILY_PROTEIN_GOAL_G,input_value=input_value,
                action=issue(binding) if writable else None)
