from datetime import date, timedelta
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from food import database
from food.daily_score import daily_score
from food.score_targets import (DEFAULT_TARGETS, load_targets_for_day,
                                load_targets_for_range, save_targets, validate_targets)


class ScoreTargetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "food.db"
        with sqlite3.connect(self.path) as conn:
            conn.execute("CREATE TABLE fixture(value TEXT)")
        patcher = patch.object(database, "DATABASE_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.today = date(2026, 12, 26)
        self.tomorrow = self.today + timedelta(days=1)
        self.new = {"protein": 100, "steps": 8000, "sleep": 7.5}

    def save(self, day=None, targets=None, expected=None, today=None):
        return save_targets(effective_day=day or self.tomorrow,
                            targets=targets if targets is not None else self.new,
                            expected=expected if expected is not None else DEFAULT_TARGETS,
                            today=today or self.today)

    def test_defaults_read_does_not_create_table(self):
        self.assertEqual(load_targets_for_day(self.today), DEFAULT_TARGETS)
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),
                             [("fixture",)])

    def test_versions_do_not_retroactively_rescore(self):
        self.save()
        self.assertEqual(load_targets_for_day(self.today), DEFAULT_TARGETS)
        self.assertEqual(load_targets_for_day(self.tomorrow), self.new)
        later = self.tomorrow + timedelta(days=4)
        newer = {"protein": 150, "steps": 10000, "sleep": 8}
        self.save(later, newer, self.new, later-timedelta(days=1))
        dates = load_targets_for_range(self.today, later)
        self.assertEqual(dates[self.today], DEFAULT_TARGETS)
        self.assertEqual(dates[self.tomorrow], self.new)
        self.assertEqual(dates[later-timedelta(days=1)], self.new)
        self.assertEqual(dates[later], newer)
        self.assertEqual(load_targets_for_day(later+timedelta(days=20)), newer)

    def test_stale_write_and_update_same_tomorrow(self):
        self.save()
        with self.assertRaises(ValueError):
            self.save(targets={"protein": 150, "steps": 10000, "sleep": 8})
        self.assertEqual(load_targets_for_day(self.tomorrow), self.new)
        self.save(targets=DEFAULT_TARGETS, expected=self.new)
        self.assertEqual(load_targets_for_day(self.tomorrow), DEFAULT_TARGETS)

    def test_reject_non_tomorrow_date_and_invalid_targets(self):
        for day in [self.today, self.today-timedelta(days=1), self.tomorrow+timedelta(days=1), "not a date"]:
            with self.subTest(day=day), self.assertRaises(ValueError):
                self.save(day=day)
        for key, bad in [("protein", 29), ("protein", 251), ("protein", float("nan")),
                         ("steps", 999), ("steps", 1000.1), ("steps", True),
                         ("sleep", 5.5), ("sleep", 10.5), ("sleep", 7.2)]:
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                self.save(targets={**self.new, key: bad})
        self.assertEqual(validate_targets({"protein":"130", "steps":"12000", "sleep":"7.5"}),
                         {"protein":130, "steps":12000, "sleep":7.5})

    def test_missing_or_corrupt_database_is_not_default(self):
        self.path.unlink()
        with self.assertRaises(FileNotFoundError):
            load_targets_for_day(self.today)
        self.assertFalse(self.path.exists())
        self.path.write_bytes(b"not sqlite")
        with self.assertRaises(sqlite3.Error):
            load_targets_for_day(self.today)

    def test_bounded_range_and_independent_result_dicts(self):
        with self.assertRaises(ValueError):
            load_targets_for_range(self.today, self.today+timedelta(days=366))
        with self.assertRaises(ValueError):
            load_targets_for_range(self.tomorrow, self.today)
        days = load_targets_for_range(self.today, self.tomorrow)
        days[self.today]["protein"] = 200
        self.assertEqual(days[self.tomorrow], DEFAULT_TARGETS)

    def test_daily_score_uses_versioned_references(self):
        entries = [{"meal_category":"breakfast", "protein_g":100}]
        readings = {"steps":8000, "sleep_hours":7.5}
        old = daily_score(entries, readings, True)
        new = daily_score(entries, readings, True, targets=self.new)
        self.assertEqual(old["total"], 73)
        self.assertEqual(new["total"], 85)
        self.assertTrue(new["protein_goal_met"])
        self.assertTrue(new["step_goal_met"])
        self.assertEqual(new["targets"], self.new)
        self.assertIn("8,000 steps", new["parts"][2]["detail"])
        self.assertIn("7.5h", new["parts"][4]["detail"])


if __name__ == "__main__":
    unittest.main()
