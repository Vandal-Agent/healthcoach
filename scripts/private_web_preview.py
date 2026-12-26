"""Run the mobile HealthCoach preview with disposable sample data only.

Usage: python -m scripts.private_web_preview
The temporary database is destroyed on exit; no network APIs are called.
"""
from contextlib import ExitStack, contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from unittest.mock import patch
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals, recipes
from private_web import create_app, PACIFIC

@contextmanager
def preview_app():
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory(prefix="healthcoach-preview-")))
        for module in (database, finder, ledger, library, pantry, goals, recipes):
            stack.enter_context(patch.object(module, "DATABASE_PATH", root / "food.db"))
        database.initialize_database(root / "food.db")
        day = datetime.now(PACIFIC).date()
        for name, serving, cal, protein, meal, logged in (
            ("Homemade protein bar", "1 bar", 218, 12, "breakfast", True),
            ("Apple", "1 medium apple", 95, .5, "breakfast", True),
            ("Turkey sandwich", "1 sandwich", 340, 25, "lunch", True),
            ("Trail mix", "1 bag (60 g)", 320, 10, "lunch", True),
            ("Tortilla pizza", "1 pizza", 580, 30, "dinner", False),
            ("Home salad", "1 serving", 135, 4, "dinner", False),
            ("Pumpkin seeds", "30 g", 180, 8, "afternoon snack", False)):
            f = library.add_food_with_nutrition(canonical_name=name,
                serving_description=serving, serving_amount=1, serving_unit="serving",
                verification_status="verified", verification_source="user_label",
                calories=cal, protein_g=protein)["food"]["food_id"]
            pantry.add_pantry_item(display_name=name,food_id=f)
            ledger.save_food_favorite(food_id=f, quantity=1, meal_category=meal)
            if logged:
                ledger.add_food_entry(entry_date=day, meal_category=meal, food_id=f, quantity=1, logging_source="manual")
            if meal in ("breakfast", "dinner"):
                ledger.add_food_entry(entry_date=day-timedelta(days=1), meal_category=meal,
                    food_id=f, quantity=1, logging_source="manual")
        # Synthetic complete ingredient records allow a safe recipe-builder demo.
        sample_ingredients = []
        for name, calories, protein, carbs, fat, fiber, sugar, sodium in (
            ("Sample cooked chicken", 160, 30, 0, 4, 0, 0, 60),
            ("Sample brown rice", 215, 5, 45, 2, 3, 1, 10),
        ):
            result = library.add_food_with_nutrition(
                canonical_name=name, serving_description="1 serving", serving_amount=1,
                serving_unit="serving", verification_status="verified", verification_source="user_entered",
                calories=calories, protein_g=protein, carbohydrates_g=carbs, fat_g=fat,
                fiber_g=fiber, sugar_g=sugar, sodium_mg=sodium)
            sample_ingredients.append(recipes.prepare_recipe_ingredient(
                food_id=result["food"]["food_id"], amount_description="1 serving"))
        recipes.create_saved_recipe_from_ingredients(
            name="Sample chicken rice bowl", meal_type="dinner", yield_servings=2,
            ingredients=sample_ingredients, preparation_steps=["Combine warmed ingredients."])
        library.add_food_with_nutrition(canonical_name="Sample grilled chicken", restaurant="Sample Cafe",
            serving_description="1 entree",serving_amount=1,serving_unit="serving",
            verification_status="verified",verification_source="user_entered",calories=450,protein_g=42)
        readings = {"steps":5240,"total_cals":1450,"active_cals":320,"sleep_hours":7.25,
                    "exercise_minutes":24,"rhr":63}
        # Deliberate demo goal, never stored in real records.
        stack.enter_context(patch.object(goals,"get_latest_weight_goal_calculation",
            return_value={"calorie_target_low":1800,"calorie_target_high":1950}))
        def report_reader(reference_date, view, days):
            # Synthetic trend data, never obtained from the real health tracker.
            records = {reference_date-timedelta(days=i): {
                "weight": 240.0 + i*.2, "steps": 4200 + 170*i,
                "exercise_minutes": 20+i, "sleep_hours": 7.25 if i%3 else None,
                "total_burn": 2300+i*10, "active_calories": 300+i*10,
            } for i in range(1, min(days, 7)+1)}
            return {"sheet_available": True, "completed": {"records_by_date": records},
                "heart": {}, "activity_goals": [], "review_threshold": 1500}
        password = token_urlsafe(18)
        web = create_app(secret=token_urlsafe(48), password_hash=generate_password_hash(password),
            metrics=lambda d:readings if d==day else {}, today=lambda:day, sync=lambda d:None,
            secure=False, preview=True, sync_status=lambda:"Sample sync · 8:15 AM",
            report_reader=report_reader,
            online_food_candidates=lambda query,mode: ([{"provider":"usda","id":1234,
                "name":"Sample pear","brand":"","kind":"Foundation"}],False),
            online_food_detail=lambda candidate: {"canonical_name":"Sample pear","brand":None,
                "serving_description":"100 g (sample USDA reference)","serving_amount":100,
                "serving_unit":"g","verification_status":"verified","verification_source":"fdc.nal.usda.gov",
                "source_item_id":"sample-pear","source_url":"https://example.com/sample",
                "calories":57,"protein_g":0.4,"carbohydrates_g":15,"fat_g":0.1,
                "fiber_g":3,"sugar_g":10,"sodium_mg":1},
            restaurant_search=lambda q:{"items":[{"item_name":"Sample fish bowl","calories":420,"protein_g":37,
                "details":"Synthetic demo menu","source_url":"https://example.com/menu","source_title":"Sample source"}]},
            restaurant_photo=lambda image,**kwargs:{"readable":True,"restaurant_name":"Sample Cafe",
                "candidates":[{"item_name":"Sample garden salad","printed_calories":250,"printed_protein_g":None,
                "visible_details":"Synthetic demo photo","recommendation_reason":"Vegetable-rich"}]})
        yield web, password

def run():
    with preview_app() as (web, password):
        print(f"Sample-only preview password: {password}",flush=True)
        web.run(host="127.0.0.1", port=5080, debug=False, use_reloader=False)

if __name__ == "__main__":
    run()
