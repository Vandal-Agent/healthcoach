from contextlib import ExitStack
from datetime import date, datetime
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

with patch("logging.basicConfig"):
    import app


class RecapClock(datetime):
    @classmethod
    def now(cls, tz=None):
        value=datetime(2026,12,29,8,30,tzinfo=ZoneInfo("America/Los_Angeles"))
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)


class MorningGameRecapTests(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.send=stack.enter_context(patch.object(app,"send_telegram_msg",return_value=123))
        self.recap=stack.enter_context(patch.object(app,"build_morning_game_recap",return_value="Daily Game\nYesterday: 80/100 points.\nToday's workout: Sample.",create=True))
        stack.enter_context(patch.object(app,"datetime",RecapClock))
        stack.enter_context(patch.object(app,"list_food_entries",return_value=[{"meal_category":"breakfast","calories":100,"protein_g":10}]))
        self.totals=stack.enter_context(patch.object(app,"get_daily_totals",return_value={"calories":1600,"protein_g":100}))
        self.row=stack.enter_context(patch.object(app,"get_row_for_date",return_value=["row"]))
        self.metrics=stack.enter_context(patch.object(app,"row_to_metrics",return_value={"steps":8000,"total_cals":2400,"weight":240,"sleep_hours":7}))
        stack.enter_context(patch.object(app,"get_recent_average_weight",return_value=240))
        stack.enter_context(patch.object(app,"build_food_coaching",return_value="Existing coaching."))

    def test_recap_is_in_the_existing_single_morning_message(self):
        self.assertTrue(app.send_food_coaching_for_yesterday())
        self.send.assert_called_once()
        self.assertIn("Existing coaching.",self.send.call_args.args[0])
        self.assertIn("Yesterday: 80/100 points",self.send.call_args.args[0])
        self.recap.assert_called_once_with(date(2026,12,29))

    def test_missing_food_review_keeps_buttons_and_recap(self):
        self.totals.return_value={"calories":100}
        self.assertTrue(app.send_food_coaching_for_yesterday())
        self.send.assert_called_once()
        self.assertIn("Today's workout",self.send.call_args.args[0])
        self.assertIn("Did you forget",self.send.call_args.args[0])
        codes=[b["callback_data"] for row in self.send.call_args.kwargs["reply_markup"]["inline_keyboard"] for b in row]
        self.assertIn("mfr:2026-12-28:done",codes)

    def test_workout_still_delivered_when_tracker_has_no_row(self):
        self.row.return_value=[]
        self.metrics.return_value=None
        self.assertTrue(app.send_food_coaching_for_yesterday())
        self.send.assert_called_once()
        self.assertIn("Today's workout",self.send.call_args.args[0])

    def test_manual_food_review_never_repeats_scheduled_recap(self):
        app.send_morning_food_review(date(2026,12,28),totals={"calories":100})
        self.send.assert_called_once()
        self.assertNotIn("Daily Game",self.send.call_args.args[0])
        self.recap.assert_not_called()

    def test_workout_still_delivered_when_food_ledger_unavailable(self):
        self.totals.side_effect=RuntimeError("food store offline")
        self.assertTrue(app.send_food_coaching_for_yesterday())
        self.send.assert_called_once()
        self.assertIn("Today's workout",self.send.call_args.args[0])
        self.assertIn("unavailable",self.send.call_args.args[0])
        self.assertNotIn("reply_markup",self.send.call_args.kwargs)
