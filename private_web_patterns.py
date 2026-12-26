"""Optional past-day review and read-only 28-day pattern report."""
from datetime import timedelta
from flask import abort, flash, redirect, render_template, request, url_for
from food.day_reviews import read_reviewed_food_days, confirm_food_day, review_fingerprint
from food.food_patterns import build_food_patterns
from food.daily_coaching import number

REVIEW_THRESHOLD=1500


def diary_review_state(day,current,entries,writable,issue):
    """Offer an optional action only when a past day's log needs review."""
    if not writable or day>=current or not entries:
        return None
    try:
        grouped,confirmed=read_reviewed_food_days(day,day)
        fingerprint=review_fingerprint(entries)
        if review_fingerprint(grouped.get(day,[]))!=fingerprint:
            return None  # the screen changed while loading; refresh before confirming
    except Exception:
        return None
    if day in confirmed:
        return {"confirmed":True}
    known=[number(e.get("calories")) for e in entries]
    if all(v is not None for v in known) and sum(known)>=REVIEW_THRESHOLD:
        return None
    return {"confirmed":False,"fingerprint":fingerprint,
            "action":issue(("food-day-review",str(day),fingerprint))}


def register_pattern_routes(app, *, today, selected_day, consume, mutation_lock, writable):
    @app.get("/patterns")
    def food_patterns():
        end=today()-timedelta(days=1)
        start=end-timedelta(days=27)
        try:
            rows,_=read_reviewed_food_days(start,end)
            result=build_food_patterns(end,rows,threshold=REVIEW_THRESHOLD)
        except Exception:
            result=None
        return render_template("food_patterns.html",result=result,start=start,end=end)

    @app.post("/food-review/confirm")
    def confirm_diary_day():
        if not writable: abort(403)
        if not request.form.get("day"): abort(400,"Choose the date to review.")
        day=selected_day(request.form["day"])
        if day>=today(): abort(400,"Review only a completed day.")
        fingerprint=request.form.get("fingerprint","")
        with mutation_lock:
            consume(("food-day-review",str(day),fingerprint))
            try:
                confirm_food_day(day,expected_fingerprint=fingerprint)
            except ValueError as exc:
                abort(409,str(exc))
            except Exception:
                abort(503,"Could not save your review. Try again from the daily report.")
        flash("Food log reviewed. No food entries or goals changed.","success")
        return redirect(url_for("home",day=day),code=303)
