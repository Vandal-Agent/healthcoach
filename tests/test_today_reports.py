from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import conversation_engine
from food import database, ledger, library

with patch("logging.basicConfig"):
    import app


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        value = datetime(2026, 12, 21, 21, 0)
        return tz.localize(value) if tz else value


class TodayReportTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for module in (database, ledger, library):
            stack.enter_context(patch.object(module, "DATABASE_PATH", root / "food.db"))
        database.initialize_database(root / "food.db")
        stack.enter_context(patch.object(conversation_engine, "CONVERSATION_FILE", root / "conversations.json"))
        stack.enter_context(patch.object(app, "CHAT_ID", None))
        stack.enter_context(patch.object(app, "datetime", FixedTime))
        self.send = stack.enter_context(patch.object(app, "send_telegram_msg"))
        self.metrics = stack.enter_context(patch.object(app, "get_today_metrics", return_value={
            "steps": 2207, "total_cals": 905, "dietary_cals": 999, "protein": 99,
            "sleep_hours": None, "weight": None,
        }))
        self.sync = stack.enter_context(patch.object(app, "sync_food_ledger_totals_to_sheet"))
        self.apple = self.add_food("Apple", 95, .5)
        self.pizza = self.add_food("Tortilla pizza", 580, 30)
        self.apple_id = ledger.add_food_entry(entry_date="2026-12-21", meal_category="breakfast",
            food_id=self.apple, quantity=1, logging_source="telegram_manual")["food_entry_id"]
        self.pizza_id = ledger.add_food_entry(entry_date="2026-12-21", meal_category="dinner",
            food_id=self.pizza, quantity=.5, logging_source="telegram_manual")["food_entry_id"]
        ledger.add_food_entry(entry_date="2026-12-20", meal_category="lunch",
            food_id=self.pizza, quantity=3, logging_source="telegram_manual")
        conversation_engine.start_conversation(chat_id=123, conversation_type="healthcoach_menu",
                                                current_step="reports")

    def add_food(self, name, calories, protein):
        return library.add_food_with_nutrition(
            canonical_name=name, serving_description="1 serving", serving_amount=1,
            serving_unit="serving", verification_status="verified",
            verification_source="user_label", calories=calories, protein_g=protein,
        )["food"]["food_id"]

    def reply(self, value):
        self.send.reset_mock()
        app.process_telegram_update({"message": {"chat": {"id": 123}, "text": value}})
        return "\n".join(call.args[0] for call in self.send.call_args_list)

    def test_today_opens_overview_detailed_and_back(self):
        prompt = self.reply("Today")
        self.assertIn("Overview", prompt)
        self.assertIn("Detailed", prompt)
        self.assertEqual(app.menu_reply_markup(prompt)["keyboard"], [["Overview", "Detailed"], ["Back"]])
        self.assertIn("Reports Menu", self.reply("Back"))

    def test_overview_and_detailed_use_same_ledger_totals_and_preserve_health_stats(self):
        self.reply("Today")
        overview = self.reply("Overview")
        detail = self.reply("Detailed")
        for msg in (overview, detail):
            self.assertIn("Calories consumed: 385", msg)
            self.assertIn("Protein: 16g", msg)
            self.assertIn("Steps: 2207", msg)
            self.assertNotIn("Calories consumed: 999", msg)
        self.assertNotIn("Tortilla pizza", overview)
        self.assertIn("Breakfast", detail)
        self.assertIn("1 × Apple", detail)
        self.assertIn("Lunch — no food logged", detail)
        self.assertIn("Dinner", detail)
        self.assertIn("0.5 × Tortilla pizza", detail)
        self.assertIn("290 cal", detail)
        self.assertLess(detail.index("Breakfast"), detail.index("Dinner"))
        self.sync.assert_not_called()

    def test_changes_appear_in_both_views(self):
        self.reply("Today")
        self.reply("Overview")
        ledger.update_food_entry(self.pizza_id, quantity=1, meal_category="lunch")
        detail = self.reply("Detailed")
        overview = self.reply("Overview")
        for msg in (detail, overview):
            self.assertIn("Calories consumed: 675", msg)
        self.assertIn("Lunch", detail)
        self.assertIn("Dinner — no food logged", detail)

    def test_missing_health_sheet_still_shows_food_and_totals(self):
        self.metrics.side_effect = RuntimeError("sheet unavailable")
        self.reply("Today")
        detail = self.reply("Detailed")
        self.assertIn("Calories consumed: 385", detail)
        self.assertIn("Apple", detail)
        self.assertIn("Health metrics unavailable", detail)

    def test_empty_food_log_does_not_show_stale_sheet_intake(self):
        ledger.delete_food_entry(self.apple_id)
        ledger.delete_food_entry(self.pizza_id)
        self.reply("Today")
        for msg in (self.reply("Overview"), self.reply("Detailed")):
            self.assertIn("Calories consumed: 0", msg)
            self.assertIn("No foods logged", msg)
            self.assertNotIn("Calories consumed: 999", msg)
        self.sync.assert_not_called()

    def test_direct_menu_still_returns_home(self):
        self.reply("Today")
        self.assertIn("HealthCoach Menu", self.reply("/menu"))

    def test_detailed_long_report_does_not_drop_foods(self):
        for index in range(45):
            food_id = self.add_food(f"Test item {index:02}", 10, 1)
            ledger.add_food_entry(entry_date="2026-12-21", meal_category="lunch",
                food_id=food_id, quantity=1, logging_source="telegram_manual")
        self.reply("Today")
        detail = self.reply("Detailed")
        for index in range(45):
            self.assertIn(f"Test item {index:02}", detail)
        self.assertIn("Calories consumed: 835", detail)
        self.assertGreater(len(self.send.call_args_list), 1)
        self.assertTrue(all(len(c.args[0]) < 4096 for c in self.send.call_args_list))
