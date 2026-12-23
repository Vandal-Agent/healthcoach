from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import conversation_engine
from food import database, finder, ledger, library, pantry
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
        for module in (database, finder, ledger, library, pantry):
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

    def link_pantry(self, name, serving, calories, display_name=None):
        food = self.add_food(name, serving, calories, 1)
        pantry.add_pantry_item(display_name=display_name or name, food_id=food["food_id"])
        return food

    def start_followup(self, step="meal_anything_else", day="2026-12-22", meal="lunch"):
        conversation_engine.start_conversation(chat_id=123, conversation_type="food_meal",
            current_step=step, known_data={"meal_category": meal, "_entry_date": day},
            missing_fields=[], original_message="previous food")

    def test_direct_followup_uses_library_even_if_ai_fails(self):
        self.add_food("Beer", "12 fl oz", 150, 1)
        self.start_followup()
        self.interpret.side_effect = RuntimeError("AI unavailable")
        self.assertIn("12 fl oz", self.reply("beer"))
        confirmation = self.reply("1")
        self.assertIn("Lunch", confirmation)
        self.assertIn("150", confirmation)
        self.assertEqual(self.entries(), [])
        self.reply("Log It")
        self.assertEqual([(e["meal_category"], e["calories"]) for e in self.entries()], [("lunch", 150)])
        self.interpret.assert_not_called()

    def test_yes_then_food_retains_previous_date(self):
        self.add_food("Beer", "12 fl oz", 150, 1)
        self.start_followup(day="2026-12-21", meal="dinner")
        self.reply("Yes")
        self.interpret.side_effect = RuntimeError("AI unavailable")
        self.assertIn("12 fl oz", self.reply("beer"))
        self.assertIn("Dinner", self.reply("1"))
        self.reply("Log It")
        self.assertEqual(self.entries(), [])
        self.assertEqual([e["calories"] for e in ledger.list_food_entries(entry_date="2026-12-21")], [150])
        self.interpret.assert_not_called()

    def test_close_pantry_options_require_selection(self):
        self.link_pantry("Bud Light Beer", "12 fl oz", 110)
        self.link_pantry("Coors Light Beer", "12 fl oz", 102)
        self.add_food("Generic Dark Beer", "12 fl oz", 190, 1)
        self.start_followup()
        result = self.reply("beer")
        self.assertIn("Pantry", result)
        self.assertIn("Bud Light Beer", result)
        self.assertIn("Coors Light Beer", result)
        self.assertIn("None of these", result)
        self.assertEqual(self.entries(), [])
        self.reply("Coors Light Beer")
        self.assertIn("102", self.reply("1"))
        self.reply("Log It")
        self.assertEqual([e["calories"] for e in self.entries()], [102])
        self.interpret.assert_not_called()

    def test_single_typo_pantry_match_is_still_a_choice(self):
        self.link_pantry("Root Beer", "12 fl oz", 160)
        self.start()
        result = self.reply("rooot beer")
        self.assertIn("Pantry", result)
        self.assertIn("Root Beer", result)
        self.assertIn("None of these", result)
        self.assertIn("another", self.reply("None of these").lower())
        self.assertEqual(self.entries(), [])
        self.interpret.assert_not_called()

    def test_unlinked_pantry_match_explains_missing_nutrition(self):
        pantry.add_pantry_item(display_name="Craft Beer")
        self.start_followup()
        self.interpret.side_effect = RuntimeError("AI unavailable")
        result = self.reply("beer")
        self.assertIn("Craft Beer", result)
        self.assertIn("nutrition", result.lower())
        self.assertEqual(self.entries(), [])

    def test_unknown_followup_asks_for_brand_and_amount_not_generic_help(self):
        self.start_followup()
        self.interpret.side_effect = RuntimeError("AI unavailable")
        result = self.reply("beer")
        self.assertIn("brand", result.lower())
        self.assertIn("amount", result.lower())
        self.assertEqual(self.entries(), [])
