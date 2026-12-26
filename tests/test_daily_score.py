from datetime import date, timedelta
import unittest

from food.daily_score import daily_score, leaderboard_summary


class DailyScoreTests(unittest.TestCase):
    def test_capped_targets_and_workout(self):
        score = daily_score(
            [{"meal_category": meal, "protein_g": 100} for meal in
             ["breakfast", "lunch", "dinner", "dessert"]],
            {"steps": 16000, "sleep_hours": 9, "total_cals": 10_000}, True)
        self.assertEqual([p["points"] for p in score["parts"]], [25, 20, 20, 20, 15])
        self.assertEqual(score["total"], 100)
        self.assertTrue(score["complete"])
        self.assertTrue(score["protein_goal_met"])
        self.assertTrue(score["step_goal_met"])

    def test_snacks_grouped_and_partial_proportions(self):
        score = daily_score(
            [{"meal_category": meal, "protein_g": 13} for meal in
             ["school snack", "afternoon snack", "dessert", "before breakfast", "breakfast"]],
            {"steps": 6000, "sleep_hours": 3.5}, False)
        self.assertEqual([p["points"] for p in score["parts"]], [20, 10, 10, 0, 7])
        self.assertFalse(score["protein_goal_met"])
        self.assertFalse(score["step_goal_met"])

    def test_no_food_no_fake_zero_but_zero_steps_valid(self):
        score = daily_score([], {"steps": 0, "sleep_hours": 0}, False)
        self.assertEqual([p["points"] for p in score["parts"]], [None, None, 0, 0, None])
        self.assertFalse(score["complete"])
        self.assertEqual(score["total"], 0)
        self.assertFalse(score["protein_goal_met"])

    def test_partial_unknown_protein_is_pending_even_when_known_meets_target(self):
        score = daily_score([
            {"meal_category": "lunch", "protein_g": 150},
            {"meal_category": "dinner", "protein_g": None},
        ], {"steps": float("nan"), "sleep_hours": 7}, True)
        self.assertEqual([p["points"] for p in score["parts"]], [20, None, None, 20, 15])
        self.assertEqual(score["total"], 55)
        self.assertFalse(score["complete"])
        self.assertFalse(score["protein_goal_met"])

    def test_invalid_readings_pending(self):
        for bad in (None, False, float("inf"), -1, "no"):
            score = daily_score(None, {"steps": bad, "sleep_hours": bad}, False)
            self.assertIsNone(score["parts"][2]["points"])
            self.assertIsNone(score["parts"][4]["points"])
        self.assertIsNone(daily_score([], {"sleep_hours": 25}, False)["parts"][4]["points"])


class LeaderboardTests(unittest.TestCase):
    def test_complete_days_only_rank_recent_ties_and_seven_calendar_day_average(self):
        day = date(2026, 12, 26)
        rows = [
            {"day": day - timedelta(days=offset), "score": {"total": total, "complete": complete},
             "readings": {}}
            for offset, total, complete in [(0, 80, False), (2, 65, True), (6, 75, True),
                                           (7, 90, True), (8, 90, True), (9, 80, True),
                                           (10, 79, True)]
        ]
        summary = leaderboard_summary(rows)
        self.assertEqual(summary["best_days"], [rows[i] for i in [3, 4, 5, 6, 2]])
        self.assertEqual(summary["weekly_count"], 2)
        self.assertEqual(summary["weekly_average"], 70.0)

    def test_raw_records_are_independent_of_score_and_ignore_missing(self):
        today = date(2026, 12, 26)
        rows = [
            {"day": today, "score": {"complete": False, "total": 20},
             "readings": {"steps": 500, "active_cals": 150, "total_cals": None,
                          "exercise_minutes": 30, "sleep_score": 101}},
            {"day": today - timedelta(days=1), "score": {"complete": True, "total": 50},
             "readings": {"steps": 500, "active_cals": float("nan"), "total_cals": 2400,
                          "exercise_minutes": 0, "sleep_score": 90}},
        ]
        summary = leaderboard_summary(rows)
        self.assertEqual([(r["value"], r["day"]) for r in summary["records"]],
                         [(500, today), (150, today), (2400, rows[1]["day"]),
                          (30, today), (90, rows[1]["day"])])
        self.assertEqual(len(summary["best_days"]), 1)

    def test_no_days(self):
        self.assertEqual(leaderboard_summary([]),
                         {"best_days": [], "weekly_average": None, "weekly_count": 0, "records": []})


if __name__ == "__main__":
    unittest.main()
