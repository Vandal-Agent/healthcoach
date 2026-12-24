from datetime import datetime
from unittest import TestCase
from unittest.mock import patch
from contextlib import ExitStack

with patch("logging.basicConfig"):
    import app


class Afternoon(datetime):
    @classmethod
    def now(cls, tz=None):
        dt = datetime(2026, 12, 23, 13, 30)
        return tz.localize(dt) if tz else dt


def entry(meal, calories, protein, food_id=1):
    return {"food_id":food_id,"meal_category":meal,"calories":calories,"protein_g":protein}


def food(name, calories, protein, *, food_id=11, verified="verified", source="user_label"):
    return {"food_id":food_id,"display_name":name,"canonical_name":name,
            "serving_description":"1 serving", "calories":calories, "protein_g":protein,
            "verification_status":verified,"verification_source":source}


class AfternoonCoachTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(app,"datetime",Afternoon))
        self.entries = stack.enter_context(patch.object(app,"list_food_entries",return_value=[
            entry("breakfast",300,20), entry("school snack",100,10), entry("lunch",400,30),
            entry("afternoon snack",100,5)]))
        self.metrics = stack.enter_context(patch.object(app,"get_today_metrics",return_value={"steps":5400,"exercise_minutes":15,
            "dietary_cals":9999,"protein":9999,"timestamp":"12/23/2026 08:00 AM"}))
        # Fail on old sheet timestamp path; the revised check should not use it.
        stack.enter_context(patch.object(app,"get_row_for_date",return_value=None))
        self.goals = stack.enter_context(patch.object(app,"get_active_goals",return_value=[
            {"type":"protein_early","target":70},{"type":"steps_daily","target":12000}]))
        self.calc = stack.enter_context(patch.object(app,"get_latest_weight_goal_calculation",return_value={
            "calorie_target_low":1800,"calorie_target_high":1950}))
        self.pantry = stack.enter_context(patch.object(app,"list_pantry_items",return_value=[
            food("Chicken breast",250,35),food("Cheese",100,7,food_id=12),
            food("Too many calories",1100,80,food_id=13),food("Unverified mix",200,100,food_id=14,verified="estimated")]))
        self.recipes = stack.enter_context(patch.object(app,"list_saved_recipes",return_value=[]))
        self.send = stack.enter_context(patch.object(app,"send_telegram_msg",return_value=True))

    def report(self):
        self.assertTrue(app.run_130_goal_check())
        self.send.assert_called_once()
        return self.send.call_args.args[0]

    def test_ledger_not_old_sheet_timestamp_or_totals(self):
        msg=self.report()
        self.assertIn("900",msg)
        self.assertIn("900–1,050",msg)
        self.assertIn("65 / 130g",msg)
        self.assertIn("65g remaining",msg)
        self.assertIn("60 / 70g",msg)
        self.assertIn("5,400 / 12,000",msg)
        self.assertIn("Chicken breast",msg)
        self.assertNotIn("9999",msg)
        self.assertNotIn("Too many calories",msg)
        self.assertNotIn("Unverified mix",msg)
        self.entries.assert_called_once_with(entry_date=Afternoon.now(app.PACIFIC_TZ).date())

    def test_missing_health_does_not_prevent_food_coaching(self):
        self.metrics.side_effect=RuntimeError("offline")
        msg=self.report()
        self.assertIn("900",msg)
        self.assertIn("Steps: not recorded",msg)
        self.assertIn("Chicken breast",msg)

    def test_no_food_logged_does_not_suggest_eating_extra(self):
        self.entries.return_value=[]
        msg=self.report()
        self.assertIn("No food logged",msg)
        self.assertNotIn("Chicken breast",msg)
        self.assertNotIn("1,950 calories remaining",msg)

    def test_incomplete_nutrition_no_claim_about_remaining_or_suggestion(self):
        self.entries.return_value=[entry("lunch",None,30),entry("breakfast",300,None)]
        msg=self.report()
        self.assertIn("incomplete",msg.lower())
        self.assertNotIn("Chicken breast",msg)
        self.assertNotIn("100g remaining",msg)
        self.assertNotIn("1,650",msg)

    def test_saved_recipe_estimate_is_labeled(self):
        self.pantry.return_value=[]
        self.recipes.return_value=[{**food("Chicken bowl",500,45,verified="estimated"),"meal_type":"dinner"}]
        msg=self.report()
        self.assertIn("Chicken bowl",msg)
        self.assertIn("estimated",msg.lower())

    def test_food_log_error_no_false_zero(self):
        self.entries.side_effect=RuntimeError("db offline")
        msg=self.report()
        self.assertIn("food log is unavailable",msg.lower())
        self.assertNotIn("Chicken breast",msg)

    def test_already_above_calorie_range_nonpunitive(self):
        self.entries.return_value=[entry("lunch",2000,80)]
        msg=self.report()
        self.assertIn("above",msg)
        self.assertNotIn("Chicken breast",msg)
        self.assertNotIn("skip dinner",msg.lower())

    def test_no_valid_target_does_not_invent_calorie_room(self):
        self.calc.return_value=None
        msg=self.report()
        self.assertIn("No saved calorie target",msg)
        self.assertIn("65 / 130g",msg)
        self.assertNotIn("Chicken breast",msg)

    def test_no_candidate_fits_uses_safe_fallback(self):
        self.entries.return_value=[entry("lunch",1900,100)]
        msg=self.report()
        self.assertIn("30g remaining",msg)
        self.assertNotIn("Chicken breast",msg)
        self.assertIn("no",msg.lower())

    def test_protein_goal_met_can_focus_on_steps(self):
        self.entries.return_value=[entry("breakfast",400,70),entry("lunch",500,70)]
        msg=self.report()
        self.assertIn("140 / 130g",msg)
        self.assertIn("goal met",msg.lower())
        self.assertNotIn("Chicken breast",msg)
        self.assertIn("walk",msg.lower())

    def test_actual_food_ledger_and_pantry_are_read_without_mutating(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from food import database, ledger, library, pantry
        with TemporaryDirectory() as directory, ExitStack() as stack:
            path = Path(directory) / "food.db"
            for module in (database,ledger,library,pantry):
                stack.enter_context(patch.object(module,"DATABASE_PATH",path))
            database.initialize_database(path)
            def add(name,calories,protein):
                return library.add_food_with_nutrition(canonical_name=name, serving_description="1 serving",
                     serving_amount=1, serving_unit="serving", verification_status="verified",
                     verification_source="user_label", calories=calories, protein_g=protein)["food"]["food_id"]
            logged=add("Sandwich",400,25)
            chicken=add("Chicken",200,35)
            ledger.add_food_entry(entry_date="2026-12-23",meal_category="lunch",food_id=logged,
                                  quantity=1, logging_source="telegram_manual")
            pantry.add_pantry_item(display_name="Chicken",food_id=chicken)
            self.entries.side_effect=ledger.list_food_entries
            self.pantry.side_effect=pantry.list_pantry_items
            before=ledger.list_food_entries(entry_date="2026-12-23")
            before_pantry=pantry.list_pantry_items()
            msg=self.report()
            self.assertIn("Calories logged: 400",msg)
            self.assertIn("25 / 130g",msg)
            self.assertIn("Chicken (1 serving)",msg)
            self.assertEqual(ledger.list_food_entries(entry_date="2026-12-23"),before)
            self.assertEqual(pantry.list_pantry_items(),before_pantry)

    def test_zero_steps_and_exercise_are_not_missing(self):
        self.metrics.return_value={"steps":0,"exercise_minutes":0}
        msg=self.report()
        self.assertIn("Steps: 0 / 12,000",msg)
        self.assertIn("Exercise: 0 min",msg)

    def test_daily_target_visible_before_food_logged_without_assuming_zero(self):
        self.entries.return_value=[]
        msg=self.report()
        self.assertIn("Daily protein goal: 130g",msg)
        self.assertIn("Saved calorie target: 1,800–1,950",msg)
        self.assertNotIn("0 / 130g",msg)
