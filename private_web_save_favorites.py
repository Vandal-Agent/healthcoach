"""Optional, additive Quick Log favorites on an explicit food/recipe save."""
import sqlite3
from flask import abort, flash, request
from food import ledger

MEAL_MENUS = ("breakfast", "lunch", "dinner", "afternoon snack")


def selected_meal_favorites(form=None):
    """Validate repeated final-save checkbox values; absent means no changes."""
    form = request.form if form is None else form
    values = form.getlist("favorite_meals")
    if any(value not in MEAL_MENUS for value in values):
        abort(400, "Choose Breakfast, Lunch, Dinner or Snack for favorites.")
    return tuple(meal for meal in MEAL_MENUS if meal in values)


def save_meal_favorites(food_id, meals):
    """Add one-serving shortcuts in the owner's existing Quick Log menus.

    Call after the requested food/recipe save, under the app mutation lock.
    Existing entries, including custom portions and legacy grouped snack
    favorites, are kept as-is. This never adds a diary entry or calls sync.
    """
    if not meals:
        return ()
    if any(meal not in MEAL_MENUS for meal in meals):
        abort(400, "Choose a valid meal favorite category.")
    try:
        fid = ledger.active_food_id(food_id)
        existing = {
            f["meal_category"] if f["meal_category"] in MEAL_MENUS else "afternoon snack"
            for f in ledger.list_food_favorites() if f["food_id"] == fid
        }
        added = []
        for meal in MEAL_MENUS:
            if meal in meals and meal not in existing:
                ledger.save_food_favorite(food_id=fid, quantity=1, meal_category=meal)
                added.append(meal)
    except (ValueError, RuntimeError, OSError, sqlite3.Error):
        abort(503, "Food was saved, but some favorites may not have been added. Check your favorites before trying again.")
    if added:
        flash("Added to your selected meal favorites. Existing favorite amounts were kept.", "success")
    else:
        flash("Already in the selected favorites. Existing favorite amounts were kept.", "success")
    return tuple(added)
