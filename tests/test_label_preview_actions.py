from contextlib import ExitStack
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_automatic_photo_preview as photo_tests
from food import database, ledger, library, pantry

app = photo_tests.app
LABEL = {
    "readable": True, "product_name": None, "serving_description": "1 package (28g)",
    "serving_amount": 28, "serving_unit": "g", "calories": 140, "protein_g": 2,
    "carbohydrates_g": 19, "fat_g": 5, "fiber_g": None, "fiber_less_than_g": 1,
    "sugar_g": 0, "sodium_mg": 260,
}


class LabelPreviewActionTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        temp = stack.enter_context(tempfile.TemporaryDirectory())
        db = Path(temp) / "test.db"
        init = database.initialize_database
        for module in (database, library, ledger, pantry):
            stack.enter_context(patch.object(module, "DATABASE_PATH", db))
            stack.enter_context(patch.object(
                module, "initialize_database", lambda *_a, **_k: init(db),
            ))
        self.state = None
        self.responses = []
        self.sent_kwargs = []
        self.analysis = Mock(return_value={"kind": "label", "result": LABEL})
        self.sync = Mock()
        for key, value in {
            "CHAT_ID": None,
            "get_active_conversation": lambda _chat: self.state,
            "start_conversation": self.start,
            "update_conversation": self.update,
            "cancel_conversation": self.cancel,
            "complete_conversation": self.cancel,
            "send_telegram_msg": self.send,
            "analyze_automatic_food_photo": self.analysis,
            "download_telegram_photo": Mock(return_value=(b"photo", "image/png")),
            "sync_food_ledger_totals_to_sheet": self.sync,
        }.items():
            stack.enter_context(patch.object(app, key, value))

    def start(self, **kw):
        self.state = {**kw, "known_data": dict(kw["known_data"])}
        return self.state

    def update(self, **kw):
        self.state["current_step"] = kw["current_step"]
        self.state["known_data"].update(kw["known_data"])
        return self.state

    def cancel(self, chat_id):
        self.state = None

    def send(self, message, **_kw):
        self.responses.append(message)
        self.sent_kwargs.append(_kw)
        return len(self.responses) + 100

    def photo(self):
        app.process_telegram_update({"message": {
            "chat": {"id": 123}, "photo": [{"file_id": "label-1"}],
        }})
        return self.responses[-1]

    def reply(self, text):
        app.process_telegram_update({"message": {"chat": {"id": 123}, "text": text}})
        return self.responses[-1]

    def today_entries(self):
        return ledger.list_food_entries(entry_date=app.datetime.now(app.PACIFIC_TZ).date())

    def saved(self, calories=100):
        return library.add_food_with_nutrition(
            canonical_name="Dot's Pretzels", serving_description="1 package (28g)",
            serving_amount=28, serving_unit="g", verification_status="verified",
            verification_source="user_package_label", calories=calories,
        )["food"]["food_id"]

    def test_preview_has_three_actions_and_no_writes(self):
        msg = self.photo()
        self.assertIn("Fiber: <1 g", msg)
        self.assertEqual(app.menu_reply_markup(msg)["keyboard"],
                         [["Save to Pantry", "Log Food"], ["Save & Log", "Cancel"]])
        self.assertEqual(pantry.list_pantry_items(), [])
        self.assertEqual(library.list_user_saved_foods(), [])
        self.assertEqual(self.today_entries(), [])

    def test_save_new_pantry_item_reuses_label_without_logging(self):
        self.photo()
        self.assertIn("name", self.reply("Save to Pantry").lower())
        self.assertIn("Confirm Save", self.reply("Dot's Pretzels"))
        self.assertEqual(pantry.list_pantry_items(), [])
        self.assertEqual(self.today_entries(), [])
        self.assertIn("Saved", self.reply("Confirm Save"))
        items = pantry.list_pantry_items()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["calories"], 140)
        self.assertIsNone(items[0]["fiber_g"])
        self.assertEqual(self.today_entries(), [])
        self.analysis.assert_called_once()
        self.sync.assert_not_called()

    def test_log_only_uses_scan_without_changing_existing_pantry_nutrition(self):
        food = self.saved()
        pantry.add_pantry_item(display_name="Dot's Pretzels", food_id=food)
        ledger.add_food_entry(entry_date=date(2026, 12, 20), meal_category="lunch",
                              food_id=food, quantity=1, logging_source="manual")
        self.photo()
        self.reply("Log Food")
        self.assertIn("1. Dot's Pretzels", self.reply("pretzels"))
        self.assertIn("servings", self.reply("1"))
        self.assertIn("Confirm Log", self.reply("14 g"))
        self.assertEqual(self.today_entries(), [])
        self.assertIn("Logged", self.reply("Confirm Log"))
        entries = self.today_entries()
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["calories"], 70)
        buttons = self.sent_kwargs[-1]["reply_markup"]["inline_keyboard"]
        self.assertEqual(buttons[0][0]["callback_data"],
                         app.food_receipt_code(entries[0], "amount"))
        self.assertIsNone(entries[0]["fiber_g"])
        self.assertEqual(pantry.list_pantry_items()[0]["calories"], 100)
        self.assertEqual(ledger.list_food_entries(entry_date="2026-12-20")[0]["calories"], 100)
        self.analysis.assert_called_once()
        self.sync.assert_called_once_with(app.datetime.now(app.PACIFIC_TZ).date())

    def test_save_and_log_updates_existing_item_without_duplicate(self):
        old_food = self.saved()
        old_item = pantry.add_pantry_item(display_name="Dot's Pretzels", food_id=old_food)
        self.photo()
        self.reply("Save & Log")
        self.assertIn("1. Dot's Pretzels", self.reply("Dot's Pretzels"))
        self.reply("1")
        self.assertIn("Confirm Save & Log", self.reply("1 serving"))
        self.reply("Confirm Save & Log")
        self.reply("Confirm Save & Log")
        items = pantry.list_pantry_items()
        self.assertEqual([i["pantry_item_id"] for i in items], [old_item["pantry_item_id"]])
        self.assertEqual(items[0]["food_id"], old_food)
        self.assertEqual(items[0]["calories"], 140)
        self.assertEqual(len(self.today_entries()), 1)
        self.assertEqual(len(library.list_user_saved_foods()), 1)

    def test_pending_confirmation_is_not_replaced_by_another_photo(self):
        self.photo()
        self.reply("Log Food")
        self.reply("Pretzels")
        self.reply("1 serving")
        self.assertIn("Finish the current label action", self.photo())
        self.assertEqual(self.today_entries(), [])
        self.assertIn("Logged", self.reply("Confirm Log"))
        self.analysis.assert_called_once()

    def test_exact_pantry_match_cannot_be_added_as_a_second_item(self):
        pantry.add_pantry_item(display_name="Dot's Pretzels")
        self.photo()
        self.reply("Save to Pantry")
        self.assertNotIn("Use new name", self.reply("dot's pretzels"))
        self.assertIn("Choose a listed", self.reply("Use new name"))
        self.assertIsNone(pantry.list_pantry_items()[0]["food_id"])

    def test_cancel_and_invalid_quantity_leave_no_records(self):
        self.photo()
        self.reply("Save & Log")
        self.reply("Pretzels")
        self.assertIn("servings", self.reply("0.5 cups"))
        self.assertIn("cancel", self.reply("Cancel").lower())
        self.assertEqual(self.today_entries(), [])
        self.assertEqual(pantry.list_pantry_items(), [])
        self.assertEqual(library.list_user_saved_foods(), [])
