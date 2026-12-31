from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from food import database
from food.competition import (
    daily_points, weekly_points, personal_points, week_start, editable_day,
    load_settings, save_settings, get_checkoffs, set_checkoff, sharing, set_sharing,
    reward_status, stretch_for_day, validate_snapshot, build_week
)

MON=date(2027,1,4)
NOW=MON+timedelta(days=2)
TARGETS={"protein":100,"steps":10000,"sleep":8}

class ScoringTests(TestCase):
    def test_everyday_and_exercise_cap(self):
        rows=[{"meal_category":m,"protein_g":25} for m in ("breakfast","lunch","dinner","afternoon snack")]
        result=daily_points(rows,{"steps":10000,"sleep_hours":8},TARGETS,["home_cardio","kroc_flexibility"])
        self.assertEqual(result,[12.5,12.5,12.5,12.5,50])
        r=daily_points(rows[:1],{"steps":5000,"sleep_hours":4},TARGETS,[])
        self.assertAlmostEqual(r[0],12.5/3)
        self.assertEqual(r[1:],[3.125,6.25,6.25,0])
        self.assertEqual(daily_points([rows[-1]],{},TARGETS,[]),[0,3.125,None,None,0])
        self.assertEqual(daily_points(None,{},None,None),[None]*5)
    def test_weekly_not_normalized_by_elapsed_days(self):
        days=[[12.5]*4+[50]]*3+[None]*4
        self.assertAlmostEqual(weekly_points(days,20), 80*3/7+20)
    def test_goals_equal_max_and_cap(self):
        gs=[{"id":"a","name":"IV","days":4,"source":"manual"},{"id":"b","name":"Strength","days":3,"source":"strength"}]
        self.assertEqual(personal_points(gs,{"a":["1","2","3","4","5"],"b":["1","2","3"]}),20)
        self.assertAlmostEqual(personal_points(gs,{"a":["1","2","3"],"b":["1"]}),10*.75+10/3)
        self.assertEqual(personal_points([],{}),0)
    def test_review(self):
        self.assertEqual(week_start(NOW),MON)
        self.assertTrue(editable_day(MON+timedelta(days=6),MON+timedelta(days=7)))
        self.assertFalse(editable_day(MON+timedelta(days=6),MON+timedelta(days=8)))
        self.assertFalse(editable_day(NOW+timedelta(days=1),NOW))
    def test_rewards(self):
        self.assertFalse(reward_status(200,0.9,True)[0]["eligible"])
        self.assertTrue(reward_status(150,1.0,True)[1]["eligible"])
        self.assertFalse(reward_status(200,1.4,True)[2]["eligible"])
        self.assertTrue(reward_status(200,1.5,True)[3]["eligible"])
        self.assertFalse(any(x["eligible"] for x in reward_status(200,2,False)))
    def test_stretch_is_stable(self):
        self.assertEqual(stretch_for_day(NOW),stretch_for_day(NOW))
        self.assertNotEqual(stretch_for_day(NOW),stretch_for_day(NOW+timedelta(days=1)))
        self.assertIn("15–20",stretch_for_day(NOW)["duration"])

class StorageTests(TestCase):
    def setUp(self):
        self.root=TemporaryDirectory(); self.addCleanup(self.root.cleanup)
        self.path=Path(self.root.name)/"food.db"
        p=patch.object(database,"DATABASE_PATH",self.path); p.start(); self.addCleanup(p.stop)
        database.initialize_database(self.path)
    def test_settings_version_and_private_consent(self):
        first=load_settings(MON)
        self.assertFalse(sharing()["scores"])
        self.assertFalse(sharing()["weights"])
        set_sharing(True,True); self.assertTrue(sharing()["weights"])
        g=[{"id":"iv","name":"Liquid IV","days":4,"source":"manual"}]
        save_settings(NOW,g,TARGETS,1,1.5)
        self.assertEqual(load_settings(MON)["goals"],g)
        save_settings(NOW,[{"id":"iv","name":"Liquid IV","days":7,"source":"manual"}],TARGETS,1,1.5)
        self.assertEqual(load_settings(MON)["goals"],g)
        self.assertEqual(load_settings(MON+timedelta(days=7))["goals"][0]["days"],7)
        set_checkoff(NOW,NOW,"goal:iv",True)
        self.assertIn("goal:iv",get_checkoffs(MON,NOW)[NOW])
        with self.assertRaises(ValueError):set_checkoff(NOW,NOW,"goal:fake",True)
        with self.assertRaises(ValueError):set_checkoff(NOW,NOW,"home_strength",True)
        with self.assertRaises(ValueError):set_checkoff(NOW,NOW+timedelta(days=7),"goal:iv",False)
    def test_snapshot_no_private_fields(self):
        snap=build_week(MON,NOW,lambda *a:{"sheet_available":True,"completed":{"records_by_date":{}}})
        self.assertEqual(validate_snapshot(snap,MON,NOW),snap)
        snap["password"]="not allowed"
        with self.assertRaises(ValueError):validate_snapshot(snap,MON,NOW)

class ReceiptTests(TestCase):
    def test_per_date_receipts_survive_next_day_and_keep_accounts_separate(self):
        from datetime import datetime,timezone
        from health_activity_sync import record_sync_marker, read_activity_receipt
        with TemporaryDirectory() as directory:
            p=Path(directory)/"mine.json"; q=Path(directory)/"hers.json"
            now=datetime(2027,1,5,8,tzinfo=timezone.utc)
            record_sync_marker(p,MON,now,["steps"])
            record_sync_marker(p,MON,now,["total_calories"])
            record_sync_marker(p,MON+timedelta(days=1),now+timedelta(days=1),["steps"])
            self.assertEqual(read_activity_receipt(p,MON),{"steps","total_calories"})
            self.assertEqual(read_activity_receipt(q,MON),set())
            self.assertEqual(read_activity_receipt(p,MON+timedelta(days=1)),{"steps"})

class SnapshotTests(TestCase):
    def setUp(self):
        StorageTests.setUp(self)
    def test_automated_strength_goal_and_closed_snapshot(self):
        from food.strength_training import save_session, plan_for_day
        save_settings(NOW,[{"id":"strength","name":"Strength","days":3,"source":"strength"}],TARGETS,1,1.5)
        plan=plan_for_day(NOW)
        save_session(NOW,{plan["exercises"][0]["id"]:{"resistance":"light","reps":[10]}},True)
        report={"sheet_available":True,"completed":{"records_by_date":{
            str(MON+timedelta(days=i)):{"weight":220 if i>=0 else 221.5,"total_burn":2400,"steps":10000,"sleep_hours":8}
            for i in range(-7,7)}}}
        receipts=lambda d: ["steps","total_calories","active_calories","exercise_minutes"]
        current=MON+timedelta(days=8)
        first=build_week(MON,current,lambda *a:report,receipts)
        self.assertTrue(first["closed"])
        self.assertTrue(first["complete"])  # missing protein earns no points but does not invalidate known points
        self.assertEqual(first["goals"][0]["checked"],[str(NOW)])
        self.assertEqual(first["days"][2]["activities"],["home_strength"])
        self.assertEqual(first["weight"]["loss"],1.5)
        report["completed"]["records_by_date"][str(NOW)]["weight"]=300
        self.assertEqual(build_week(MON,current+timedelta(days=1),lambda *a:report,receipts),first)
    def test_partial_points_do_not_erase_other_earned_points(self):
        snap=build_week(MON,NOW,lambda *a:{"sheet_available":True,"completed":{"records_by_date":{str(NOW):{"steps":5000}}}})
        self.assertFalse(snap["closed"])
        self.assertFalse(snap["days"][2]["activity_final"])
        self.assertGreater(snap["weekly"],0)

    def test_competition_recap_matches_daily_score_and_new_stretch(self):
        from food.competition import format_competition_recap
        set_checkoff(NOW,NOW,"home_cardio",True)
        report={"sheet_available":True,"completed":{"records_by_date":{str(NOW):{"steps":12000,"sleep_hours":7,"total_burn":2400}}}}
        text=format_competition_recap(NOW+timedelta(days=1),lambda *a:report,lambda d:["steps","total_calories","active_calories","exercise_minutes"])
        self.assertIn("Yesterday: 75/100",text)
        self.assertIn("Stretching",text)
        self.assertIn("/competition",text)
