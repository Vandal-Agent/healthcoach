"""Explicit user-confirmed shorthand for an existing saved food."""
import sqlite3
from flask import abort, flash, redirect, render_template, request, url_for
from food import finder


def register_food_search_routes(app, *, writable, selected_day, meal_value,
                                issue, consume, mutation_lock, readable_food, food_stamp,
                                parse_typed_query, today):
    @app.route("/food-alias/<int:food_id>",methods=["GET","POST"])
    def food_alias(food_id):
        if not writable:
            abort(403,"Food shortcuts are read-only.")
        if request.method=="POST":
            if not request.form.get("day") or not request.form.get("meal"):
                abort(400,"Choose the date and meal.")
            day=selected_day(request.form["day"])
            meal=meal_value(request.form["meal"])
        else:
            day=selected_day(request.args.get("day"))
            meal=meal_value(request.args.get("meal","breakfast"))
        with mutation_lock:
            food=finder.get_food_location(food_id)
            if not readable_food(food):
                abort(409,"This saved food is no longer available. Search again.")
            binding=("food-alias",str(day),meal,food_stamp(food))
            if request.method=="POST":
                try:
                    alias=finder.validate_shorthand(request.form.get("alias"))
                except ValueError as exc:
                    abort(400,str(exc))
                # A typed shortcut must be a bare food name, not sentence/date/
                # serving framing that the existing parser would strip away.
                parsed,amount,bare=parse_typed_query(alias,day,meal,today())
                if parsed!=alias or amount or bare:
                    abort(400,"Use a plain food name, without meal, date or serving instructions.")
                consume(binding)
                try:
                    finder.save_search_alias(food_id=food_id,version_id=food["active_nutrition_version_id"],alias_text=alias)
                except ValueError as exc:
                    abort(409,str(exc))
                except sqlite3.Error:
                    abort(503,"Could not save this shorthand. Nothing was changed.")
                flash(f'Saved shorthand “{alias}” for {food["canonical_name"]}. Nothing was logged.',"success")
                return redirect(url_for("typed_food",day=day,meal=meal,query=alias),code=303)
            return render_template("food_alias.html",food=food,day=day,meal=meal,
                alias=str(request.args.get("alias",""))[:80],action=issue(binding))
