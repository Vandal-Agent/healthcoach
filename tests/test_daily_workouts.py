import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from food import database


class DailyWorkoutTests(TestCase):
    def setUp(self):
        from food import daily_workouts
        self.workouts=daily_workouts
        td=TemporaryDirectory();self.addCleanup(td.cleanup)
        self.db=Path(td.name)/"food.db"
        patcher=patch.object(database,"DATABASE_PATH",self.db)
        patcher.start();self.addCleanup(patcher.stop)
        database.initialize_database(self.db)
        self.today=date(2026,12,26)

    def test_catalog_deterministic_variety_and_direct_links(self):
        period=[self.workouts.workout_for_day(self.today+timedelta(days=i)) for i in range(14)]
        self.assertEqual(len({p["id"] for p in period}),14)
        self.assertEqual({p["category"] for p in period},{"cardio","strength","mobility","recovery"})
        for i, workout in enumerate(period):
            self.assertEqual(workout,self.workouts.workout_for_day(self.today+timedelta(days=i)))
            self.assertTrue(workout["url"].startswith("https://darebee.com/workouts/"))
            self.assertTrue(workout["title"]);self.assertIn("min",workout["duration"])
        # Caller cannot change the fixed catalog.
        period[0]["title"]="Changed"
        self.assertNotEqual(self.workouts.workout_for_day(self.today)["title"],"Changed")

    def test_empty_read_and_undo_do_not_create_storage(self):
        self.assertEqual(self.workouts.read_workout_completions(self.today,self.today),{})
        self.workouts.set_workout_completion(self.today,None)
        with database.get_connection(self.db) as conn:
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='daily_workout_completions'").fetchone())

    def test_completion_upsert_idempotence_range_and_undo(self):
        prior=self.today-timedelta(days=1)
        self.workouts.set_workout_completion(prior,"workout")
        self.workouts.set_workout_completion(self.today,"recovery")
        self.workouts.set_workout_completion(self.today,"recovery")
        self.assertEqual(self.workouts.read_workout_completions(prior,self.today),{prior:"workout",self.today:"recovery"})
        self.workouts.set_workout_completion(self.today,"workout")
        self.assertEqual(self.workouts.read_workout_completions(self.today,self.today),{self.today:"workout"})
        self.workouts.set_workout_completion(self.today,None)
        self.workouts.set_workout_completion(self.today,None)
        self.assertEqual(self.workouts.read_workout_completions(prior,self.today),{prior:"workout"})
        with database.get_connection(self.db) as conn:
            self.assertEqual(conn.execute("SELECT count(*) FROM daily_workout_completions").fetchone()[0],1)

    def test_unavailable_and_invalid(self):
        for bad in ["2026-12-32","20261226",datetime(2026,12,26),None]:
            with self.assertRaises((ValueError,TypeError)):
                self.workouts.workout_for_day(bad)
        with self.assertRaises(ValueError):
            self.workouts.set_workout_completion(self.today,"done")
        with self.assertRaises(ValueError):
            self.workouts.read_workout_completions(self.today,self.today-timedelta(days=1))
        self.db.unlink()
        with self.assertRaises(FileNotFoundError):
            self.workouts.read_workout_completions(self.today,self.today)
        with self.assertRaises(FileNotFoundError):
            self.workouts.set_workout_completion(self.today,"workout")
        self.assertFalse(self.db.exists())
