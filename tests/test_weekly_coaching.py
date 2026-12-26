from datetime import date, timedelta
from unittest import TestCase

from food.weekly_coaching import build_weekly_review, format_weekly_review


def rec(offset, **fields):
    return {
        "day": date(2026, 12, 18) + timedelta(days=offset),
        "entries_count": 0, "cal_eligible": False, "protein_eligible": False,
        "early_eligible": False, "dietary_cals": None, "protein": None,
        "early_protein": None, "steps": None, "exercise_minutes": None,
        "sleep_hours": None, "weight": None, "total_burn": None,
        **fields,
    }


class WeeklyCoachingTests(TestCase):
    def test_eligible_goals_and_coverage(self):
        records = [
            rec(0, entries_count=3, cal_eligible=True, protein_eligible=True,
                dietary_cals=1800, protein=130, steps=10000, weight=240, sleep_hours=7),
            rec(1, entries_count=2, cal_eligible=True, dietary_cals=2100,
                protein=55, steps=0, weight=239, sleep_hours=0),
            rec(2, entries_count=1, dietary_cals=100, protein=3),
            rec(3), rec(4), rec(5), rec(6),
        ]
        result = build_weekly_review(records, active_goals=[{"type":"steps_daily","target":8000}],
            calculation={"calorie_target_low":1800,"calorie_target_high":1950}, food_available=True)
        text = format_weekly_review(result)
        self.assertIn("Calories: 1 of 2 eligible days", text)
        self.assertIn("Protein: 1 of 1 eligible days", text)
        self.assertIn("Steps: 1 of 2 recorded days", text)
        self.assertIn("3 of 7 days have food logged", text)
        self.assertIn("Weight: 239.5 lb average", text)
        self.assertIn("first to last 240.0", text)
        self.assertIn("239", text)
        self.assertIn("Sleep: 7h 00m (1 of 7", text)
        self.assertIn("review", text.lower())
        self.assertEqual(len(result["actions"]), 2)
        self.assertNotIn("deficit", text.lower())

    def test_all_missing_is_not_zero(self):
        result = build_weekly_review([rec(i) for i in range(7)],
            active_goals=[], calculation=None, food_available=False)
        text = format_weekly_review(result)
        self.assertIn("Food Ledger unavailable", text)
        self.assertIn("No saved calorie target", text)
        self.assertIn("No eligible", text)
        self.assertIn("Weight: not recorded", text)
        self.assertIn("Sleep: not recorded", text)
        self.assertNotIn("0 calories", text)
        self.assertNotIn("failed", text)
        self.assertLessEqual(len(result["actions"]), 2)

    def test_valid_zero_steps_and_unknown_targets(self):
        result = build_weekly_review([rec(i, steps=0, exercise_minutes=0) for i in range(7)],
            active_goals=[], calculation=None, food_available=True)
        text = format_weekly_review(result)
        self.assertIn("Steps: 0 average (7 of 7", text)
        self.assertIn("Exercise: 0 min average (7 of 7", text)
        self.assertNotIn("Steps: 0 of 7", text)
        self.assertIn("No food logged", text)

    def test_two_practical_actions_when_coverage_is_good(self):
        records = [rec(i, entries_count=3, cal_eligible=True, protein_eligible=True,
                       dietary_cals=1800, protein=80, steps=4000,
                       weight=240, sleep_hours=7) for i in range(7)]
        result = build_weekly_review(records, active_goals=[{"type":"steps_daily","target":8000}],
            calculation={"calorie_target_low":1800,"calorie_target_high":1950},food_available=True)
        self.assertIn("protein", result["actions"][0].lower())
        self.assertIn("walk", result["actions"][1].lower())
        self.assertTrue(any("7 of 7" in x for x in result["strengths"]))

    def test_calorie_range_action_when_protein_and_activity_goals_met(self):
        records = [rec(i, entries_count=3, cal_eligible=True, protein_eligible=True,
                       dietary_cals=2150, protein=135, steps=9000, sleep_hours=7.5)
                   for i in range(7)]
        result = build_weekly_review(records, active_goals=[{"type":"steps_daily","target":8000}],
            calculation={"calorie_target_low":1800,"calorie_target_high":1950},food_available=True)
        self.assertIn("7 above", " ".join(result["improvements"]))
        self.assertIn("portion", " ".join(result["actions"]).lower())
        self.assertNotIn("skip", " ".join(result["actions"]).lower())


class TelegramWeeklyCoachingTests(TestCase):
    def test_existing_weekly_report_uses_same_ledger_and_sends_once(self):
        from datetime import datetime
        from unittest.mock import patch
        with patch("logging.basicConfig"):
            import app
        class FixedNow(datetime):
            @classmethod
            def now(cls, tz=None):
                value = datetime(2026, 12, 25, 10, 0)
                return tz.localize(value) if tz else value
        row = ["12/24/2026 05:00 PM", "0", "", "", "7:00", "", "240", "", "99999", "99999"] + [""] * 10
        with patch.object(app, "datetime", FixedNow), \
             patch.object(app, "get_recent_rows", return_value=[row]), \
             patch.object(app, "list_food_entries", return_value=[]), \
             patch.object(app, "get_recent_rows_read_only", return_value=[row]) as sheet, \
             patch.object(app, "get_active_goals", return_value=[{"type":"steps_daily","target":8000}]), \
             patch("private_web_reports.read_food_days", return_value={
                 date(2026,12,24):[{"calories":1800,"protein_g":130,"meal_category":"dinner"}]}), \
             patch("private_web_reports.goals.get_latest_weight_goal_calculation",
                   return_value={"calorie_target_low":1800,"calorie_target_high":1950}), \
             patch.object(app, "save_goals") as save, \
             patch.object(app, "send_telegram_msg", return_value=42) as send:
            self.assertEqual(app.send_weekly_report(chat_id="fake",remove_keyboard=True),42)
        sheet.assert_called_once_with(reference_date=date(2026,12,24),days_back=6)
        save.assert_not_called()
        send.assert_called_once()
        message=send.call_args.args[0]
        self.assertIn("Weekly coaching review",message)
        self.assertIn("Dec 18",message)
        self.assertIn("Dec 24",message)
        self.assertIn("Protein: 1 of 1 eligible days",message)
        self.assertIn("Steps: 0 of 1 recorded days",message)
        self.assertNotIn("99999",message)
        self.assertEqual(send.call_args.kwargs, {"chat_id":"fake","remove_keyboard":True})
