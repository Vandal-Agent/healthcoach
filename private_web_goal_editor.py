"""Authenticated weight goal preview and explicit confirmation."""
from datetime import date, timedelta
import sqlite3
from flask import abort, flash, redirect, render_template, request, url_for
from food import web_goal_planning as planning
from food.daily_coaching import DAILY_PROTEIN_GOAL_G

def register_goal_editor(app, *, reader, today, issue, consume, mutation_lock, writable):
    def allowed():
        if not writable or reader is None:
            abort(403,"Goal editing is unavailable.")

    def state():
        try:
            return planning.goal_state()
        except (sqlite3.Error,OSError):
            abort(503,"Saved goals are unavailable.")

    def draft(current):
        try:
            target_date=date.fromisoformat(request.form.get("target_date",""))
        except ValueError:
            raise ValueError("Enter a valid target date.") from None
        day=today()
        try:
            health=planning.health_inputs(reader(day,"goals",30),day)
            return planning.calculate_plan(current,health,request.form.get("target_weight"),target_date,day)
        except ValueError:
            raise
        except Exception:
            raise ValueError("Health Tracker is unavailable. Your saved goals are unchanged.") from None

    def form(current,binding,*,error=None):
        goal=current["goal"] or {}
        entered = request.method=="POST"
        return render_template("goal_editor.html",stage="form",goal=current["goal"],
            action=issue(binding),min_date=today()+timedelta(days=1),protein_goal=DAILY_PROTEIN_GOAL_G,
            weight_value=request.form.get("target_weight","")[:16] if entered else goal.get("target_weight",""),
            date_value=request.form.get("target_date","")[:10] if entered else goal.get("target_date",""),
            error=error), 400 if error else 200

    @app.route("/goals/edit",methods=["GET","POST"])
    def goal_editor():
        allowed()
        current=state()
        binding=("goal-editor",planning.stamp(current))
        if request.method=="GET":
            return form(current,binding)
        consume(binding)
        try:
            plan=draft(current)
        except ValueError as exc:
            return form(current,binding,error=str(exc))
        token=issue(("goal-confirm",planning.stamp(current),planning.stamp(plan)))
        return render_template("goal_editor.html",stage="review",goal=current["goal"],plan=plan,
            suggested=planning.suggested_targets(plan["calculation"]),action=token,
            protein_goal=DAILY_PROTEIN_GOAL_G)

    @app.post("/goals/edit/confirm")
    def confirm_goal_editor():
        allowed()
        # Fresh tracker snapshot before acquiring the shared write lock.
        current=state()
        try:
            plan=draft(current)
        except ValueError:
            abort(409,"Goal inputs changed or are unavailable. Reopen the goal editor and preview again.")
        expected=planning.stamp(current)
        with mutation_lock:
            consume(("goal-confirm",expected,planning.stamp(plan)))
            try:
                planning.save_confirmed_plan(plan,expected)
            except ValueError as exc:
                abort(409,str(exc))
            except sqlite3.Error:
                abort(503,"Could not save goal and calculation. No changes were made.")
        flash("Weight goal and calorie target saved. Meal targets and food logs are unchanged.","success")
        return redirect(url_for("reports",view="goals"),code=303)
