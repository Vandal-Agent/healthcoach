from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import conversation_engine
from food import database, finder, ledger, library
from food.interpreter import FoodInterpretation

with patch("logging.basicConfig"):
    import app


class DinnerTime(datetime):
    @classmethod
    def now(cls, tz=None):
        value = datetime(2026, 12, 22, 20)
        return tz.localize(value) if tz else value


class TypedFoodLookupTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for module in (database, finder, ledger, library):
            stack.enter_context(patch.object(module, "DATABASE_PATH", root / "food.db"))
        database.initialize_database(root / "food.db")
        stack.enter_context(patch.object(conversation_engine, "CONVERSATION_FILE", root / "conversations.json"))
        stack.enter_context(patch.object(app, "CHAT_ID", None))
        stack.enter_context(patch.object(app, "datetime", DinnerTime))
        self.send = stack.enter_context(patch.object(app, "send_telegram_msg", return_value=99))
        self.sync = stack.enter_context(patch.object(app, "sync_food_ledger_totals_to_sheet"))
        self.interpret = stack.enter_context(patch.object(app, "interpret_food_message", return_value=FoodInterpretation(is_food_logging_request=False, confidence=1)))
        self.add_food("Taquitos 3", "3 taquitos", 420, 30)

    def add_food(self, name, serving, calories, protein):
        return library.add_food_with_nutrition(canonical_name=name, serving_description=serving,
            serving_amount=1, serving_unit="serving", verification_status="verified", verification_source="user_entered",
            calories=calories, protein_g=protein)["food"]

    def reply(self, value):
        app.process_telegram_update({"message": {"chat": {"id": 123}, "text": value}})
        return self.send.call_args.args[0]

    def start(self, legacy=False):
        self.reply("/menu")
        if legacy:
            self.reply("Food")
            self.reply("Log food")
        else:
            self.reply("Log Food")
            self.reply("Type what I ate")

    def entries(self):
        return ledger.list_food_entries(entry_date="2026-12-22")

    def test_partial_name_uses_saved_serving_and_logs_only_after_confirmation(self):
        self.start()
        prompt = self.reply("taquitos")
        self.assertIn("Taquitos 3", prompt)
        self.assertIn("3 taquitos", prompt)
        self.assertIn("servings", prompt)
        self.interpret.assert_not_called()
        self.assertEqual(self.entries(), [])
        prompt = self.reply("1")
        self.assertIn("420", prompt)
        self.assertIn("Dinner", prompt)
        self.assertEqual(self.entries(), [])
        self.reply("Log It")
        entries = self.entries()
        self.assertEqual([(e["quantity"], e["calories"], e["meal_category"]) for e in entries], [(1.0, 420.0, "dinner")])
        self.interpret.assert_not_called()

    def test_legacy_food_menu_uses_same_lookup(self):
        self.start(legacy=True)
        self.assertIn("3 taquitos", self.reply("Taquitos 3"))
        self.interpret.assert_not_called()

    def test_multiple_matches_need_selection(self):
        self.add_food("Chicken Taquitos", "2 taquitos", 200, 12)
        self.start()
        result = self.reply("taquitos")
        self.assertIn("Chicken Taquitos", result)
        self.assertIn("Taquitos 3", result)
        self.assertEqual(self.entries(), [])
        self.assertIn("2 taquitos", self.reply("Chicken Taquitos"))
        self.assertIn("100", self.reply("0.5"))
        self.assertEqual(self.entries(), [])
        self.reply("Log It")
        self.assertEqual([e["calories"] for e in self.entries()], [100])
        self.interpret.assert_not_called()

    def test_invalid_amount_and_cancel_do_not_log(self):
        self.start()
        self.reply("taquitos")
        for amount in ("0", "-1", "nan", "inf", "abc"):
            self.assertIn("serving", self.reply(amount))
            self.assertEqual(self.entries(), [])
        self.assertIn("Nothing was logged", self.reply("Cancel"))
        self.interpret.assert_not_called()

    def test_natural_sentence_passes_through_existing_interpreter(self):
        self.start()
        sentence = "For lunch I had 2 taquitos"
        self.interpret.return_value = FoodInterpretation(is_food_logging_request=True,
            food_name="taquitos", quantity=2, meal_category="lunch", missing_fields=[], assumptions=[], confidence=1)
        self.reply(sentence)
        self.interpret.assert_called_once_with(sentence)
        self.assertEqual(self.entries(), [])

    def test_unrecognized_input_stays_in_food_entry(self):
        self.start()
        prompt = self.reply("unknown food")
        self.assertNotIn("I can currently help with:", prompt)
        self.assertIn("food", prompt.lower())
        self.assertIn("3 taquitos", self.reply("taquitos"))
        self.assertEqual(self.entries(), [])
