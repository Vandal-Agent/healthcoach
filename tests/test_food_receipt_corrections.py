from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import conversation_engine
from food import database, ledger, library, pantry
with patch("logging.basicConfig"):
    import app


class ReceiptCorrectionTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        db = root / "food.db"
        stack.enter_context(patch.object(conversation_engine, "CONVERSATION_FILE", root / "conversations.json"))
        init = database.initialize_database
        for module in (database, ledger, library, pantry):
            stack.enter_context(patch.object(module, "DATABASE_PATH", db))
            stack.enter_context(patch.object(module, "initialize_database",
                                             lambda *_a, **_k: init(db)))
        stack.enter_context(patch.object(app, "CHAT_ID", "123"))
        stack.enter_context(patch.object(app, "TELEGRAM_TOKEN", "99:fake"))
        self.send = stack.enter_context(patch.object(app, "send_telegram_msg"))
        self.answer = stack.enter_context(patch.object(app, "answer_food_receipt_callback"))
        self.close = stack.enter_context(patch.object(app, "close_food_receipt_choice"))
        self.sync = stack.enter_context(patch.object(app, "sync_food_ledger_totals_to_sheet"))
        self.food = library.add_food_with_nutrition(
            canonical_name="Pretzels", serving_description="1 package (28g)",
            serving_amount=28, serving_unit="g", verification_status="verified",
            verification_source="user_label", calories=140, protein_g=2,
        )["food"]
        pantry.add_pantry_item(display_name="Pretzels", food_id=self.food["food_id"])
        self.day = "2026-12-20"
        self.first, self.second = [ledger.add_food_entry(
            entry_date=self.day, meal_category="dinner", food_id=self.food["food_id"],
            quantity=1, logging_source="telegram_manual",
        ) for _ in range(2)]

    def entries(self):
        return {row["food_entry_id"]: row for row in ledger.list_food_entries(entry_date=self.day)}

    def code(self, action, entry=None):
        return f"fcr:{self.day}:{(entry or self.first)['food_entry_id']}:{action}"

    def tap(self, action, entry=None, chat=123):
        app.process_telegram_update({"callback_query": {
            "id": "cb", "data": self.code(action, entry),
            "from": {"id": chat},
            "message": {"chat": {"id": chat, "type": "private"}, "message_id": 80},
        }})

    def amount_reply(self, value, *, sender=99, chat=123):
        app.process_telegram_update({"message": {
            "chat": {"id": chat}, "text": value,
            "reply_to_message": {
                "from": {"id": sender, "is_bot": True},
                "text": f"Change amount for Pretzels.\nReply with servings.\n[{self.code('amount')}]",
            },
        }})

    def test_receipt_buttons_bind_to_id(self):
        app.send_food_receipt(123, self.first, "Pretzels")
        buttons = self.send.call_args.kwargs["reply_markup"]["inline_keyboard"]
        self.assertEqual([b["text"] for row in buttons for b in row],
                         ["Change amount", "Change meal", "Undo", "Main menu"])
        self.assertEqual(buttons[0][0]["callback_data"], self.code("amount"))
        self.assertIn("140", self.send.call_args.args[0])

    def test_amount_changes_only_exact_entry_and_syncs_original_day(self):
        self.tap("amount")
        self.assertTrue(self.send.call_args.kwargs["remove_keyboard"])
        self.plain_reply("0.5")
        entries = self.entries()
        self.assertEqual(entries[self.first["food_entry_id"]]["calories"], 70)
        self.assertEqual(entries[self.second["food_entry_id"]]["calories"], 140)
        self.sync.assert_called_once_with(date.fromisoformat(self.day))
        self.assertEqual(pantry.list_pantry_items()[0]["calories"], 140)

    def test_bad_amount_does_not_write(self):
        self.tap("amount")
        for amount in ("nan", "inf", "-1", "0", "abc", "1e100"):
            self.plain_reply(amount)
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 1)
        self.sync.assert_not_called()

    def test_meal_changes_exact_entry(self):
        self.tap("meal")
        buttons = self.send.call_args.kwargs["reply_markup"]["inline_keyboard"]
        self.assertIn("Afternoon Snack", [b["text"] for row in buttons for b in row])
        self.tap("meal3")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["meal_category"], "afternoon snack")
        self.assertEqual(self.entries()[self.second["food_entry_id"]]["meal_category"], "dinner")
        self.sync.assert_called_once_with(date.fromisoformat(self.day))

    def test_undo_requires_confirmation_and_preserves_pantry(self):
        self.tap("undo")
        self.assertEqual(len(self.entries()), 2)
        self.tap("cancel")
        self.close.assert_called_once_with(123, 80)
        self.assertEqual(len(self.entries()), 2)
        self.tap("undo")
        self.tap("remove")
        self.tap("remove")
        self.assertEqual(set(self.entries()), {self.second["food_entry_id"]})
        self.assertEqual(len(pantry.list_pantry_items()), 1)
        self.sync.assert_called_once_with(date.fromisoformat(self.day))

    def test_wrong_chat_ignored_and_deleted_receipt_never_targets_new_entry(self):
        self.tap("remove", chat=456)
        self.assertEqual(len(self.entries()), 2)
        ledger.delete_food_entry(self.first["food_entry_id"])
        self.tap("meal3")
        self.amount_reply("2")
        self.assertEqual(self.entries()[self.second["food_entry_id"]]["quantity"], 1)
        self.sync.assert_not_called()

    def test_correction_restores_active_conversation(self):
        conversation_engine.start_conversation(chat_id=123, conversation_type="healthcoach_menu",
                                               current_step="quick_log_list", known_data={"example": 1})
        self.tap("amount")
        self.plain_reply("2")
        self.tap("meal3")
        active = conversation_engine.get_active_conversation(123)
        self.assertEqual(active["current_step"], "quick_log_list")
        self.assertEqual(active["known_data"], {"example": 1})
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 2)
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["meal_category"], "afternoon snack")

    def test_sync_failure_does_not_claim_sheet_was_updated(self):
        self.sync.side_effect = RuntimeError("offline")
        self.tap("amount")
        self.plain_reply("2")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 2)
        self.assertIn("Google Sheet totals could not be updated", self.send.call_args.args[0])

    def test_retry_amount_keeps_same_receipt(self):
        self.tap("amount")
        self.plain_reply("oops")
        self.assertTrue(self.send.call_args.kwargs["remove_keyboard"])
        self.plain_reply("1.5")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["calories"], 210)

    def test_matching_reply_from_another_bot_is_not_a_correction(self):
        message = {"reply_to_message": {"from": {"id": 98, "is_bot": True},
            "text": f"Change amount for Pretzels.\n[{self.code('amount')}]"}}
        self.assertFalse(app.handle_food_receipt_amount_reply(message, 123, "2"))
        self.sync.assert_not_called()

    def test_missing_configured_owner_fails_closed(self):
        with patch.object(app, "CHAT_ID", None):
            self.tap("remove")
        self.assertEqual(len(self.entries()), 2)
        self.sync.assert_not_called()

    def plain_reply(self, value):
        app.process_telegram_update({"message": {"chat": {"id": 123}, "text": value}})

    def test_amount_prompt_accepts_plain_text_and_does_not_force_reply(self):
        self.tap("amount")
        self.assertTrue(self.send.call_args.kwargs.get("remove_keyboard"))
        self.assertNotIn("force_reply", self.send.call_args.kwargs.get("reply_markup", {}))
        self.plain_reply(".5")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["calories"], 70)
        self.assertIsNone(conversation_engine.get_active_conversation(123))

    def test_menu_command_escapes_even_when_replying_to_old_amount_prompt(self):
        self.tap("amount")
        self.amount_reply("/menu")
        self.assertIn("HealthCoach Menu", self.send.call_args.args[0])
        self.assertEqual(conversation_engine.get_active_conversation(123)["current_step"], "main")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 1)
        self.sync.assert_not_called()

    def test_old_amount_prompt_cannot_change_entry_after_correction(self):
        self.tap("amount")
        self.plain_reply("0.5")
        self.amount_reply("2")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 0.5)
        self.sync.assert_called_once()

    def test_cancel_restores_menu_without_changing_amount(self):
        conversation_engine.start_conversation(chat_id=123, conversation_type="healthcoach_menu",
                                               current_step="quick_log_list", known_data={"example": 1})
        self.tap("amount")
        self.plain_reply("Cancel")
        self.assertEqual(conversation_engine.get_active_conversation(123)["current_step"], "quick_log_list")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 1)
        self.sync.assert_not_called()

    def test_new_amount_prompt_supersedes_old_target(self):
        self.tap("amount", self.first)
        self.tap("amount", self.second)
        self.plain_reply(".5")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 1)
        self.assertEqual(self.entries()[self.second["food_entry_id"]]["quantity"], .5)

    def test_menu_command_from_closed_legacy_prompt_goes_home(self):
        self.amount_reply("/menu")
        self.assertIn("HealthCoach Menu", self.send.call_args.args[0])
        self.sync.assert_not_called()

    def test_reply_to_current_prompt_is_optional_but_older_prompt_is_ignored(self):
        self.send.return_value = 100
        self.tap("amount")
        prompt = self.send.call_args.args[0]
        self.amount_reply("2")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 1)
        app.process_telegram_update({"message": {"chat": {"id": 123}, "message_id": 101,
            "text": "0.5", "reply_to_message": {"from": {"id": 99, "is_bot": True},
            "text": prompt, "message_id": 100}}})
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], .5)

    def test_main_menu_receipt_button_leaves_food_unchanged(self):
        conversation_engine.start_conversation(chat_id=123, conversation_type="healthcoach_menu",
                                               current_step="quick_log_list", known_data={"example": 1})
        self.tap("home")
        active = conversation_engine.get_active_conversation(123)
        self.assertEqual(active["current_step"], "main")
        self.assertEqual(active["known_data"], {})
        self.assertIn("HealthCoach Menu", self.send.call_args.args[0])
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 1)
        self.sync.assert_not_called()

    def test_main_menu_closes_pending_amount(self):
        self.tap("amount")
        self.tap("home")
        self.assertEqual(conversation_engine.get_active_conversation(123)["current_step"], "main")
        self.assertEqual(self.entries()[self.first["food_entry_id"]]["quantity"], 1)
        self.sync.assert_not_called()

    def test_main_menu_works_on_deleted_receipt(self):
        ledger.delete_food_entry(self.first["food_entry_id"])
        self.tap("home")
        self.assertIn("HealthCoach Menu", self.send.call_args.args[0])
        self.assertEqual(len(self.entries()), 1)
        self.sync.assert_not_called()

    def test_main_menu_button_ignores_other_chat(self):
        self.tap("home", chat=456)
        self.assertIsNone(conversation_engine.get_active_conversation(456))
        self.send.assert_not_called()
