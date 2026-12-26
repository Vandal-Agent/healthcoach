"""Review and confirm a named diary-only calorie estimate."""
from math import isfinite
from flask import abort, flash, redirect, render_template, request, url_for
from food import ledger
from private_web_nutrition import display_value


def register_quick_calorie_routes(app, *, writable,today,selected_day,meal_value,issue,consume,
                                  mutation_lock,sync_after):
    def check_writable():
        if not writable:
            abort(403,"Food logging is not configured.")

    def context():
        raw_day=request.form.get("day")
        if not raw_day:
            abort(400,"Choose a diary date.")
        return selected_day(raw_day),meal_value(request.form.get("meal"))

    def values():
        name=" ".join(request.form.get("name","").split())
        if not name or len(name)>120:
            abort(400,"Enter a name up to 120 characters.")
        raw=request.form.get("protein","").strip()
        try:
            c=float(request.form.get("calories",""))
            p=float(raw) if raw else None
        except (ValueError,TypeError,OverflowError):
            abort(400,"Enter valid calories and optional protein.")
        if not isfinite(c) or not 0<=c<=100000 or (p is not None and (not isfinite(p) or not 0<=p<=10000)):
            abort(400,"Enter nonnegative calories and optional protein within the displayed limits.")
        return name,c,p

    @app.route("/quick-calorie",methods=["GET","POST"])
    def quick_calorie():
        check_writable()
        if request.method=="GET":
            day=selected_day(request.args.get("day"))
            meal=meal_value(request.args.get("meal","breakfast"))
            return render_template("quick_calorie.html",day=day,meal=meal,
                                   action=issue(("quick-calorie-form",str(day))))
        with mutation_lock:
            day,meal=context()
            name,c,p=values()
            consume(("quick-calorie-form",str(day)))
            token=issue(("quick-calorie-confirm",str(day),meal,name,c,p))
        return render_template("quick_calorie_review.html",day=day,meal=meal,name=name,
                                calories=c,protein=p,action=token,display_value=display_value)

    @app.post("/quick-calorie/confirm")
    def quick_calorie_confirm():
        check_writable()
        with mutation_lock:
            day,meal=context()
            name,c,p=values()
            consume(("quick-calorie-confirm",str(day),meal,name,c,p))
            try:
                ledger.add_quick_calorie_entry(entry_date=day,meal_category=meal,name=name,calories=c,protein_g=p)
            except Exception:
                abort(503,"Could not verify quick calorie entry. Check the diary before retrying.")
            sync_after(day)
        flash("Calorie estimate logged in your diary only.","success")
        return redirect(url_for("home",day=day),code=303)
