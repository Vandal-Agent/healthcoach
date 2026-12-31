"""Authenticated personal strength-training log and history."""
from datetime import timedelta
from flask import abort, flash, redirect, render_template, request, url_for

from food.strength_training import history, plan_for_day, read_session, save_session

def _parse_sets(plan, form):
    records={}
    for exercise in plan["exercises"]:
        key=exercise["id"]
        resistance=form.get(f"resistance-{key}","").strip()
        raw=[form.get(f"rep-{key}-{i}","").strip() for i in range(1,4)]
        if not any(raw):
            continue
        if any(not value.isascii() or not value.isdecimal() or len(value)>2 for value in raw if value):
            raise ValueError("Enter whole-number repetitions between 1 and 50.")
        records[key]={"resistance":resistance or "Bodyweight / unspecified","reps":[int(v) for v in raw if v]}
    return records

def _previous(records):
    last={}
    for record in records:
        for key,values in record["sets"].items():
            if key not in last:
                last[key]={**values,"day":record["day"]}
    return last

def register_strength_routes(app, *, today, selected_day, writable, issue, consume, mutation_lock, competition_review=False):
    def editable(day,current):
        if day==current:
            return True
        if competition_review:
            from food.competition import editable_day
            return editable_day(day,current)
        return False
    @app.route("/strength",methods=["GET","POST"])
    def strength_training():
        if request.method=="POST" and not writable:
            abort(403,"Strength tracking is read-only.")
        current=today()
        day=selected_day(request.form.get("day","") if request.method=="POST" else request.args.get("day"))
        if request.method=="POST":
            if not editable(day,current):
                abort(400,"Record a strength session only during its review window.")
            kind=request.form.get("kind")
            if kind not in ("save","finish","reopen"):
                abort(400,"Choose save, finish, or reopen.")
        with mutation_lock:
            try:
                session_record=read_session(day)
                plan=plan_for_day(day) if editable(day,current) or session_record else None
                recent=history(day)
                prior=history(day-timedelta(days=1),limit=90)
            except Exception:
                abort(503,"Strength tracking is unavailable.")
            binding=("strength",str(day),plan["id"] if plan else None,session_record)
            if request.method=="POST":
                if not plan:
                    abort(400,"No strength workout is available for this date.")
                if kind=="reopen":
                    if not session_record or not session_record["completed"]:
                        abort(400,"There is no completed strength session to reopen.")
                    sets=session_record["sets"]
                else:
                    try:
                        sets=_parse_sets(plan,request.form)
                    except ValueError as exc:
                        abort(400,str(exc))
                completed=kind=="finish" or (kind=="save" and bool(session_record and session_record["completed"]))
                # Verify range before altering records, and bind the write to the displayed state.
                consume(binding)
                if today()!=current:
                    abort(409,"The day changed. Refresh the page.")
                try:
                    save_session(day,sets,completed)
                except ValueError as exc:
                    abort(400,str(exc))
                except Exception:
                    abort(503,"Could not save strength training.")
                flash("Strength workout completed. Daily workout points count once." if completed else
                      ("Workout reopened; saved sets kept." if kind=="reopen" else "Saved progress."),"success")
                return redirect(url_for("strength_training",day=day),code=303)
            return render_template("strength_training.html",day=day,current=current,plan=plan,
                session_record=session_record,recent=recent,last=_previous(prior),
                action=issue(binding) if writable and editable(day,current) and plan else None,
                schedule=[("Day 1","Upper body A"),("Day 2","Lower body A"),
                          ("Day 3","Upper body B"),("Day 4","Lower body B")])
