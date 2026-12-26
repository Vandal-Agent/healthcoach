from contextlib import ExitStack
from datetime import date
from unittest import TestCase
from unittest.mock import patch

with patch("logging.basicConfig"):
    import app
from test_yesterday_food_logging import FixedDateTime, apple_interpretation


class MorningFoodReviewTests(TestCase):
    yesterday = date(2026, 8, 22)

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.send = stack.enter_context(patch.object(app, "send_telegram_msg", return_value=123))
        self.start = stack.enter_context(patch.object(app, "start_conversation"))
        self.complete = stack.enter_context(patch.object(app, "complete_conversation"))
        self.cancel = stack.enter_context(patch.object(app, "cancel_conversation"))
        self.answer = stack.enter_context(patch.object(app, "answer_food_receipt_callback"))
        self.close = stack.enter_context(patch.object(app, "close_food_receipt_choice"))
        self.review = stack.enter_context(patch.object(app,"confirm_food_day"))
        self.active = stack.enter_context(patch.object(app, "get_active_conversation", return_value=None))
        self.entries = stack.enter_context(patch.object(app, "list_food_entries",
            return_value=[{"canonical_name": "Apple", "calories": 95, "meal_category": "breakfast"}]))
        self.totals = stack.enter_context(patch.object(app, "get_daily_totals",
            return_value={"calories": 1250, "protein_g": 60}))
        stack.enter_context(patch.object(app, "datetime", FixedDateTime))
        stack.enter_context(patch.object(app, "CHAT_ID", "123"))
        self.row = stack.enter_context(patch.object(app, "get_row_for_date", return_value=["some row"]))
        stack.enter_context(patch.object(app, "row_to_metrics",
            return_value={"total_cals": 2400, "steps": 5000, "weight": None, "sleep_hours": None}))
        stack.enter_context(patch.object(app, "get_recent_average_weight", return_value=None))

    def button_codes(self):
        return [button["callback_data"] for row in self.send.call_args.kwargs["reply_markup"]["inline_keyboard"]
                for button in row]

    def tap(self, action, day="2026-08-22", chat=123, sender=123, chat_type="private"):
        app.process_telegram_update({"callback_query": {"id": "cb", "data": f"mfr:{day}:{action}",
            "from": {"id": sender}, "message": {"chat": {"id": chat, "type": chat_type}, "message_id": 80}}})

    def test_low_total_shows_review_without_deficit(self):
        self.assertTrue(app.send_food_coaching_for_yesterday())
        message = self.send.call_args.args[0]
        self.assertIn("1250", message.replace(",", ""))
        self.assertIn("Did you forget", message)
        self.assertNotIn("Estimated deficit:", message)
        self.assertNotIn("no foods recorded", message)
        codes = self.button_codes()
        self.assertIn("mfr:2026-08-22:lunch", codes)
        self.assertIn("mfr:2026-08-22:done", codes)
        self.start.assert_not_called()  # scheduled message cannot disrupt active logging

    def test_threshold_is_strict(self):
        self.totals.return_value = {"calories": 1500, "protein_g": 80}
        self.assertTrue(app.send_food_coaching_for_yesterday())
        self.assertNotIn("Did you forget", self.send.call_args.args[0])
        self.assertNotIn("reply_markup", self.send.call_args.kwargs)

    def test_no_health_row_or_food_still_gets_review(self):
        self.row.return_value = None
        self.entries.return_value = []
        self.totals.return_value = {"calories": 0}
        with patch.object(app, "row_to_metrics", return_value=None):
            self.assertTrue(app.send_food_coaching_for_yesterday())
        self.assertIn("Did you forget", self.send.call_args.args[0])
        self.assertIn("mfr:2026-08-22:breakfast", self.button_codes())

    def test_meal_button_starts_exact_previous_date(self):
        self.tap("lunch")
        args = self.start.call_args.kwargs
        self.assertEqual(args["conversation_type"], "food_meal")
        self.assertEqual(args["current_step"], "awaiting_food")
        self.assertEqual(args["known_data"]["_entry_date"], "2026-08-22")
        self.assertEqual(args["known_data"]["meal_category"], "lunch")
        self.assertTrue(args["known_data"]["_morning_food_review"])
        self.assertIn("Aug 22", self.send.call_args.args[0])

    def test_reject_stale_and_untrusted_callbacks(self):
        self.tap("lunch", day="2026-08-21")
        self.tap("lunch", chat=456, sender=456)
        self.tap("lunch", sender=456)
        self.tap("lunch", chat_type="group")
        self.start.assert_not_called()
        self.review.assert_not_called()

    def test_nothing_missing_does_not_edit_food(self):
        with patch.object(app, "add_food_entry") as add, patch.object(app, "delete_food_entry") as delete:
            self.tap("done")
        self.assertIn("1250", self.send.call_args.args[0].replace(",", ""))
        self.review.assert_called_once_with(self.yesterday)
        add.assert_not_called()
        delete.assert_not_called()
        self.start.assert_not_called()

    def test_chosen_meal_carries_review_context_to_food_interpretation(self):
        self.active.return_value = {"conversation_type": "food_meal", "current_step": "awaiting_food",
            "known_data": {"_entry_date": "2026-08-22", "meal_category": "lunch", "_morning_food_review": True}}
        with patch.object(app, "interpret_food_message", return_value=apple_interpretation(meal_category="dinner")):
            app.process_telegram_update({"message": {"chat": {"id": 123}, "text": "one apple"}})
        known = self.start.call_args.kwargs["known_data"]
        self.assertEqual(known["_entry_date"], "2026-08-22")
        self.assertEqual(known["meal_category"], "lunch")
        self.assertTrue(known["_morning_food_review"])

    def test_confirmed_food_returns_new_review_total(self):
        self.active.return_value = {"conversation_type": "food_interpretation",
            "current_step": "nutrition_confirmation", "original_message": "one apple",
            "known_data": {"meal_category": "lunch", "_entry_date": "2026-08-22",
                "_morning_food_review": True, "_pending_components": [
                    {"food_id": 42, "canonical_name": "Apple, raw", "quantity": 1.0,
                     "calories": 95.0, "protein_g": 0.5}]}}
        self.totals.return_value = {"calories": 1345, "protein_g": 60.5}
        entry = {"food_entry_id": 77, "entry_date": "2026-08-22", "meal_category": "lunch",
                 "quantity": 1.0, "calories": 95.0, "protein_g": 0.5}
        with (
            patch.object(app, "find_recent_duplicate_entry", return_value=None),
            patch.object(app, "add_food_entry", return_value=entry) as add,
            patch.object(app, "sync_food_ledger_totals_to_sheet"),
        ):
            app.process_telegram_update({"message": {"chat": {"id": 123}, "message_id": 50, "text": "Log It"}})
        self.assertEqual(add.call_args.kwargs["entry_date"], self.yesterday)
        self.assertEqual(add.call_args.kwargs["meal_category"], "lunch")
        self.assertIn("1345", self.send.call_args.args[0].replace(",", ""))
        self.assertIn("mfr:2026-08-22:dinner", self.button_codes())

    def test_today_health_lookup_failure_does_not_block_review(self):
        self.row.side_effect = [["yesterday"], RuntimeError("sheet unavailable")]
        self.assertTrue(app.send_food_coaching_for_yesterday())
        self.assertIn("Did you forget", self.send.call_args.args[0])

    def test_cancel_selected_meal_returns_review_without_interpretation(self):
        self.active.return_value = {"conversation_type": "food_meal", "current_step": "awaiting_food",
            "known_data": {"_entry_date": "2026-08-22", "meal_category": "lunch", "_morning_food_review": True}}
        with patch.object(app, "interpret_food_message") as interpret:
            app.process_telegram_update({"message": {"chat": {"id": 123}, "text": "Cancel"}})
        interpret.assert_not_called()
        self.cancel.assert_called_once_with(123)
        self.assertIn("mfr:2026-08-22:lunch", self.button_codes())

    def test_review_save_failure_is_not_reported_complete(self):
        self.review.side_effect=RuntimeError("offline")
        self.tap("done")
        self.assertIn("Could not save",self.send.call_args.args[0])
        self.close.assert_not_called()
