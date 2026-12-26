from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import re

from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals, meal_targets
import private_web

DAY=date(2026,12,25)

class WebAdaptiveCoachingTests(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        db=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",db))
        database.initialize_database(db)
        self.records={DAY-timedelta(days=i):{"weight":239 if i<=7 else 240,"total_burn":2400}
                      for i in range(1,15)}
        self.reads=[]
        self.sync=[]
        self.valid=True
        def reader(day,view,days):
            self.reads.append((day,view,days))
            return {"sheet_available":self.valid,"completed":{"records_by_date":self.records}}
        self.app=private_web.create_app(secret="g"*64,password_hash=generate_password_hash("test"),
            metrics=lambda d:{},today=lambda:DAY,secure=False,sync=self.sync.append,report_reader=reader)
        self.client=self.app.test_client()

    def login(self):
        page=self.client.get("/login")
        csrf=re.search(rb'name="csrf" value="([^"]+)"',page.data)[1].decode()
        self.client.post("/login",data={"csrf":csrf,"password":"test"})

    def test_auth_report_links_and_true_get_only(self):
        self.assertEqual(self.client.get("/reports/weight-check-in").status_code,302)
        self.assertEqual(self.reads,[])
        self.login()
        page=self.client.get("/reports/weight-check-in")
        self.assertEqual(page.status_code,200)
        self.assertIn(b"Weight goal check-in",page.data)
        self.assertIn(b"No active weight goal",page.data)
        self.assertIn(b"130 g",page.data)
        self.assertEqual(self.reads,[(DAY,"progress",30)])
        self.assertEqual(self.client.post("/reports/weight-check-in").status_code,405)
        self.assertIsNone(goals.get_active_weight_goal())
        self.assertIn(b"/reports/weight-check-in",self.client.get("/reports?view=coaching").data)

    def test_plan_unchanged_and_insufficient_caveat(self):
        goal=goals.create_weight_goal(start_date=DAY-timedelta(days=20),start_weight=245,
            target_weight=220,target_date=date(2027,5,1))
        calc=goals.calculate_weight_goal(current_date=DAY-timedelta(days=14),
            current_weight=241,target_weight=220,target_date=date(2027,5,1),average_daily_burn=2400,burn_days=7)
        goals.save_weight_goal_calculation(goal["weight_goal_id"],calc)
        before=goals.get_latest_weight_goal_calculation()
        self.login()
        result=self.client.get("/reports/weight-check-in")
        self.assertIn(b"239 lb",result.data)
        self.assertIn(b"240 lb",result.data)
        self.assertIn(b"2,400 kcal/day",result.data)
        self.assertIn(b"/goals/edit", result.data)
        self.assertEqual(goals.get_latest_weight_goal_calculation(),before)
        self.assertEqual(goals.get_active_weight_goal()["target_weight"],220)
        self.assertEqual(meal_targets.load_targets(),meal_targets.blank_targets())
        self.assertEqual(self.sync,[])
        self.records={}
        limited=self.client.get("/reports/weight-check-in")
        self.assertIn(b"More completed-day data",limited.data)
        self.valid=False
        self.assertIn(b"Health Tracker is unavailable",self.client.get("/reports/weight-check-in").data)
