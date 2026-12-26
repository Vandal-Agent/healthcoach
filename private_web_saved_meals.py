"""Authenticated meal shortcuts with review-first, exact-date batch logging."""
import math
import sqlite3
from flask import abort, flash, redirect, render_template, request, url_for

from food import finder, ledger, saved_meals
from private_web_batch import _ready


def register_saved_meal_routes(app, *, selected_day, meal_value, issue, consume,
                               mutation_lock, sync_after, writable):
    def context():
        if request.method == "POST" and (not request.form.get("day") or not request.form.get("meal")):
            abort(400, "Choose the date and meal.")
        values = request.form if request.method == "POST" else request.args
        return selected_day(values.get("day")), meal_value(values.get("meal","breakfast"))

    def require_write():
        if not writable:
            abort(403,"Saved meal changes and food logging are disabled.")

    def foods():
        return {f["food_id"]: f for f in finder.list_food_locations() if _ready(f)}

    def group_for(group_id):
        group = saved_meals.get_group(group_id)
        if not group:
            abort(404,"This saved meal no longer exists.")
        return group

    def choices(available):
        selected = request.form.getlist("item")
        if not 1 <= len(selected) <= saved_meals.MAX_ITEMS:
            abort(400,"Choose between one and twenty foods.")
        rows, seen = [], set()
        for item in selected:
            try:
                fid,version = map(int,item.split(":"))
                qty = float(request.form[f"qty_{fid}"])
            except (ValueError,KeyError,OverflowError):
                abort(400,"Enter a valid serving amount for each selected food.")
            if fid in seen or not math.isfinite(qty) or not 0 < qty <= 100:
                abort(400,"Choose each food once and a serving amount between 0 and 100.")
            f = available.get(fid)
            if not f or f["active_nutrition_version_id"] != version:
                abort(409,"A selected food changed. Reopen the picker and review again.")
            seen.add(fid)
            rows.append((f,qty))
        return rows

    def triples(rows):
        return [(f["food_id"],f["active_nutrition_version_id"],q) for f,q in rows]

    def changed(item,f):
        return (item["saved_version_id"] != f["active_nutrition_version_id"] or
                item["saved_serving"] != f["serving_description"])

    @app.get("/saved-meals",endpoint="saved_meals")
    def saved_meals_list():
        day,meal = context()
        with mutation_lock:
            groups = saved_meals.list_groups()
            active = foods() if groups else {}
            for group in groups:
                group["unavailable"] = sum(i["food_id"] not in active for i in group["items"])
        return render_template("saved_meals_list.html",day=day,meal=meal,groups=groups)

    def manage(group_id=None):
        require_write()
        day,meal = context()
        with mutation_lock:
            group = group_for(group_id) if group_id is not None else None
            revision = group["revision"] if group else None
            active = foods()
            binding = ("saved-meal-manage",group_id,revision,str(day),meal)
            if request.method=="POST":
                consume(binding)
                rows = choices(active)
                try:
                    saved_meals.save_group(name=request.form.get("name"),items=triples(rows),
                                           group_id=group_id,revision=revision)
                except ValueError as exc:
                    abort(409,str(exc))
                except sqlite3.Error:
                    abort(503,"Could not save this meal. No changes were made.")
                flash("Saved meal shortcut updated. Nothing was logged.","success")
                return redirect(url_for("saved_meals",day=day,meal=meal),code=303)
            preselected, warnings = {}, []
            if group:
                for item in group["items"]:
                    fid = item["food_id"]
                    if fid not in active:
                        warnings.append(f'{item["saved_name"]} is no longer available. Choose a replacement or omit it.')
                    else:
                        preselected[fid] = item["quantity"]
                        if changed(item,active[fid]):
                            warnings.append(f'{item["saved_name"]}: Nutrition changed. Review the current serving before saving.')
            elif request.args.get("from_meal")=="1":
                for entry in ledger.list_food_entries(entry_date=day,meal_category=meal):
                    fid = entry["food_id"]
                    if fid not in active:
                        warnings.append(f'{entry["canonical_name"]} is not an active saved food and cannot be reused.')
                        continue
                    preselected[fid]=preselected.get(fid,0)+entry["quantity"]
                    if entry["nutrition_version_id"] != active[fid]["active_nutrition_version_id"]:
                        warnings.append(f'{entry["canonical_name"]}: Nutrition changed since this log. Review the current serving.')
                for fid,qty in list(preselected.items()):
                    if qty>100 or not math.isfinite(qty) or qty<=0:
                        del preselected[fid]
                        warnings.append(f'{active[fid]["canonical_name"]}: prior amount is outside the allowed range; select a new amount.')
                if not preselected:
                    warnings.append("No eligible saved foods in that meal. Choose foods from the library below.")
            rows = [(f,preselected.get(fid,1),fid in preselected) for fid,f in active.items()]
            rows.sort(key=lambda r:not r[2])
            return render_template("saved_meal_edit.html",day=day,meal=meal,group=group,rows=rows,
                warnings=warnings,action=issue(binding))

    @app.route("/saved-meals/new",methods=["GET","POST"])
    def saved_meal_create():
        return manage()

    @app.route("/saved-meals/<int:group_id>/edit",methods=["GET","POST"])
    def saved_meal_edit(group_id):
        return manage(group_id)

    @app.route("/saved-meals/<int:group_id>/delete",methods=["GET","POST"])
    def saved_meal_delete(group_id):
        require_write()
        day,meal = context()
        with mutation_lock:
            group=group_for(group_id)
            binding=("saved-meal-delete",group_id,group["revision"],str(day),meal)
            if request.method=="POST":
                if request.form.get("confirm")!="yes":
                    abort(400,"Confirm removing this shortcut.")
                consume(binding)
                try:
                    saved_meals.delete_group(group_id,group["revision"])
                except ValueError as exc:
                    abort(409,str(exc))
                except sqlite3.Error:
                    abort(503,"Could not remove this shortcut.")
                flash("Removed saved meal shortcut. Food logs are unchanged.","success")
                return redirect(url_for("saved_meals",day=day,meal=meal),code=303)
            return render_template("saved_meal_delete.html",group=group,day=day,meal=meal,action=issue(binding))

    @app.route("/saved-meals/<int:group_id>/log",methods=["GET","POST"])
    def saved_meal_log(group_id):
        require_write()
        day,meal = context()
        with mutation_lock:
            group = group_for(group_id)
            active = foods()
            available = {i["food_id"]:active[i["food_id"]] for i in group["items"] if i["food_id"] in active}
            base_binding=("saved-meal-log",group_id,group["revision"])
            if request.method=="POST":
                rows=choices(available)
                confirm_binding=base_binding+("confirm",str(day),meal,tuple(triples(rows)))
                if request.form.get("operation")=="review":
                    consume(base_binding+("review",))
                    return render_template("saved_meal_review.html",group=group,day=day,meal=meal,
                        rows=rows,calories=sum(ledger.scale_value(f["calories"],q) for f,q in rows),
                        protein=sum(ledger.scale_value(f["protein_g"],q) or 0 for f,q in rows),
                        partial_protein=any(f["protein_g"] is None for f,q in rows),
                        known_protein=any(f["protein_g"] is not None for f,q in rows),
                        action=issue(confirm_binding))
                if request.form.get("operation")!="confirm":
                    abort(400,"Review the selected foods first.")
                consume(confirm_binding)
                try:
                    ledger.add_food_batch(entry_date=day,meal_category=meal,items=triples(rows))
                except ValueError:
                    abort(409,"A food changed. Nothing was logged. Review the meal again.")
                except sqlite3.Error:
                    abort(503,"Could not log the selected meal. Nothing was logged. Try again.")
                sync_after(day)
                return redirect(url_for("home",day=day),code=303)
            rows=[(i,available.get(i["food_id"]),
                   changed(i,available[i["food_id"]]) if i["food_id"] in available else False)
                  for i in group["items"]]
            return render_template("saved_meal_log.html",day=day,meal=meal,group=group,
               rows=rows, action=issue(base_binding+("review",)),available=available,
               today=selected_day())
