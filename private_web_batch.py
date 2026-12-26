"""Bounded, reviewed multi-food logging for the private diary."""
import math
import sqlite3

from flask import abort, redirect, render_template, request, url_for

from food import finder, ledger

MAX_SELECTED = 20


def _ready(food):
    return (food and food.get("verification_source") != "archived_user_food"
            and food.get("active_nutrition_version_id")
            and isinstance(food.get("calories"), (int, float))
            and math.isfinite(food["calories"]) and food["calories"] >= 0)


def _selection(foods):
    selected = request.form.getlist("item")
    if not 1 <= len(selected) <= MAX_SELECTED:
        abort(400, "Select between one and twenty foods.")
    seen = set()
    rows = []
    for item in selected:
        try:
            food_id, version = map(int, item.split(":"))
            quantity = float(request.form[f"qty_{food_id}"])
        except (ValueError, KeyError, OverflowError):
            abort(400, "Enter a valid serving amount for each selected food.")
        if food_id in seen or not math.isfinite(quantity) or not 0 < quantity <= 100:
            abort(400, "Select each food once and enter a serving amount between 0 and 100.")
        seen.add(food_id)
        food = foods.get(food_id)
        if not _ready(food) or food["active_nutrition_version_id"] != version:
            abort(409, "A selected food changed. Reopen the picker and review again.")
        rows.append((food, quantity))
    return rows


def _binding(day, meal, rows):
    return ("batch-confirm", str(day), meal, tuple(
        (f["food_id"], f["active_nutrition_version_id"], q) for f, q in rows))


def register_batch_routes(app, *, selected_day, meal_value, issue, consume,
                          mutation_lock, sync_after, writable):
    @app.route("/add/batch", methods=["GET", "POST"])
    def batch_add():
        if not writable:
            abort(403, "Food logging is disabled.")
        if request.method == "POST" and not request.form.get("day"):
            abort(400, "Choose the date to log.")
        if request.args.get("day") and request.form.get("day") and request.args["day"] != request.form["day"]:
            abort(400, "The logged date differs from the selected date.")
        day = selected_day(request.values.get("day"))
        meal = meal_value(request.values.get("meal", "breakfast"))
        with mutation_lock:
            foods = {f["food_id"]: f for f in finder.list_food_locations() if _ready(f)}
            selected_quantities = {}
            if request.method == "POST":
                operation = request.form.get("operation")
                rows = _selection(foods)
                if operation == "review":
                    consume(("batch-select", str(day), meal))
                    calories = sum(ledger.scale_value(f["calories"], q) for f,q in rows)
                    protein = sum(ledger.scale_value(f["protein_g"], q) or 0 for f,q in rows)
                    return render_template("batch_review.html", day=day, meal=meal, rows=rows,
                        action=issue(_binding(day, meal, rows)), calories=calories, protein=protein,
                        partial_protein=any(f["protein_g"] is None for f,q in rows),
                        known_protein=any(f["protein_g"] is not None for f,q in rows))
                if operation not in ("confirm", "edit"):
                    abort(400, "Choose review or confirm.")
                consume(_binding(day, meal, rows))
                if operation == "edit":
                    selected_quantities = {f["food_id"]: q for f,q in rows}
                else:
                    try:
                        ledger.add_food_batch(entry_date=day, meal_category=meal,
                            items=[(f["food_id"], f["active_nutrition_version_id"], q) for f,q in rows])
                    except ValueError:
                        abort(409, "A selected food changed. Nothing was logged. Review again.")
                    except sqlite3.Error:
                        abort(503, "Could not save the selected foods. Nothing was logged. Try again.")
                    sync_after(day)
                    return redirect(url_for("home", day=day), code=303)

            favorites = {}
            for favorite in ledger.list_food_favorites():
                fid, category = favorite["food_id"], favorite["meal_category"]
                if fid in foods and (category == meal or (meal == "afternoon snack" and category in (
                        "before breakfast", "school snack", "dessert"))):
                    favorites.setdefault(fid, float(favorite["quantity"]))
            recent = [fid for fid in ledger.recent_food_ids(entry_date=day, meal_category=meal)
                      if fid in foods and fid not in favorites][:12]
            grouped = [(foods[fid], qty, "favorite") for fid,qty in favorites.items()]
            grouped += [(foods[fid], 1.0, "recent") for fid in recent]
            grouped += [(f, 1.0, "library") for fid,f in foods.items()
                        if fid not in favorites and fid not in recent]
            grouped = [(f, selected_quantities.get(f["food_id"], qty), group) for f,qty,group in grouped]
            return render_template("batch_add.html", day=day, meal=meal, rows=grouped,
                                   selected=selected_quantities,
                                   action=issue(("batch-select", str(day), meal)))
