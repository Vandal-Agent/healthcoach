from contextlib import ExitStack
from datetime import date,timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from unittest import TestCase
from unittest.mock import patch
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals, meal_targets
import private_web

DAY=date(2026,12,25)

class WebGoalEditorTests(TestCase):
    def setUp(self):
        stack=ExitStack(); self.addCleanup(stack.close)
        db=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",db))
        database.initialize_database(db)
        self.records={DAY:{"weight":240,"total_burn":100},
            **{DAY-timedelta(days=i):{"total_burn":2600 if i<=7 else 9000}
                for i in range(1,9)}}
        self.sync=[]
        self.app=private_web.create_app(secret="g"*64,password_hash=generate_password_hash("test"),
            metrics=lambda d:{},today=lambda:DAY,secure=False,sync=self.sync.append,
            report_reader=lambda day,view,days:{"sheet_available":True,"completed":{"records_by_date":self.records}})
        self.client=self.app.test_client()

    def token(self,page,key):
        return re.search(rb'name="'+key.encode()+rb'" value="([^"]+)"',page.data)[1].decode()

    def login(self):
        page=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(page,"csrf"),"password":"test"})

    def post(self,path,page,**data):
        return self.client.post(path,data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),**data})

    def preview(self,weight="220",day="2027-05-01"):
        return self.post("/goals/edit",self.client.get("/goals/edit"),target_weight=weight,target_date=day)

    def confirm(self,preview,weight="220",day="2027-05-01"):
        return self.post("/goals/edit/confirm",preview,target_weight=weight,target_date=day)

    def test_auth_preview_save_new_goal_and_replay(self):
        self.assertEqual(self.client.get("/goals/edit").status_code,302)
        self.login()
        self.assertIn(b"Set weight goal",self.client.get("/reports?view=goals").data)
        preview=self.preview()
        self.assertEqual(preview.status_code,200)
        self.assertIn(b"2,600",preview.data)
        self.assertIn(b"130 g",preview.data)
        self.assertIsNone(goals.get_active_weight_goal())
        self.assertEqual(meal_targets.load_targets(),meal_targets.blank_targets())
        self.assertEqual(self.confirm(preview).status_code,303)
        goal=goals.get_active_weight_goal()
        self.assertEqual(goal["target_weight"],220)
        calc=goals.get_latest_weight_goal_calculation()
        self.assertEqual(calc["average_daily_burn"],2600)
        self.assertEqual(calc["burn_days"],7)
        self.assertEqual(calc["current_weight"],240)
        self.assertEqual(self.confirm(preview).status_code,409)
        self.assertIn(b"Edit goal",self.client.get("/reports?view=goals").data)
        self.assertEqual(self.sync,[])
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_edit_preserves_start_and_history_and_rejects_stale(self):
        existing=goals.create_weight_goal(start_date=DAY-timedelta(days=10),start_weight=245,target_weight=210,target_date=date(2027,7,1))
        old=goals.calculate_weight_goal(current_date=DAY,current_weight=240,target_weight=210,target_date=date(2027,7,1),average_daily_burn=2600,burn_days=7)
        goals.save_weight_goal_calculation(existing["weight_goal_id"],old)
        self.login(); preview=self.preview()
        self.records[DAY]["weight"]=239
        self.assertEqual(self.confirm(preview).status_code,409)
        self.assertEqual(goals.get_active_weight_goal()["target_weight"],210)
        self.assertEqual(self.confirm(self.preview()).status_code,303)
        goal=goals.get_active_weight_goal()
        self.assertEqual(goal["weight_goal_id"],existing["weight_goal_id"])
        self.assertEqual(goal["start_weight"],245)
        self.assertEqual(goal["target_weight"],220)
        with database.get_connection(database.DATABASE_PATH) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM weight_goal_calculations").fetchone()[0],2)

    def test_invalid_or_insufficient_never_writes(self):
        self.login()
        for weight,day in (("nan","2027-05-01"),("74","2027-05-01"),("240","2027-05-01"),("220","2026-12-25")):
            self.assertEqual(self.preview(weight,day).status_code,400)
        self.records={DAY:{"weight":240,"total_burn":9000},DAY-timedelta(days=1):{"total_burn":2600}}
        self.assertEqual(self.preview().status_code,400)
        self.assertIsNone(goals.get_active_weight_goal())

    def test_suggestion_preserves_existing_targets_until_explicit_save(self):
        self.login(); self.assertEqual(self.confirm(self.preview()).status_code,303)
        old=meal_targets.blank_targets();old["breakfast"]["calories"]=500
        meal_targets.save_targets(old,meal_targets.fingerprint(meal_targets.load_targets()))
        form=self.client.get("/meal-targets?suggest=1")
        self.assertEqual(form.status_code,200)
        self.assertIn(b"Suggested meal targets",form.data)
        self.assertEqual(meal_targets.load_targets(),old)
        data={field:val for field,val in re.findall(r'name="((?:breakfast|lunch|dinner|snack)_(?:calories|protein))"[^>]*value="([^"]*)"',form.data.decode())}
        self.assertEqual(len(data),8)
        self.assertEqual(self.post("/meal-targets",form,**data).status_code,303)
        totals=meal_targets.target_sums(meal_targets.load_targets())
        calc=goals.get_latest_weight_goal_calculation()
        self.assertEqual(totals["protein"]["total"],130)
        self.assertEqual(totals["calories"]["total"],(calc["calorie_target_low"]+calc["calorie_target_high"])/2)

    def test_goal_changed_in_telegram_after_preview_is_rejected(self):
        goal=goals.create_weight_goal(start_date=DAY-timedelta(days=2),start_weight=245,target_weight=210,target_date=date(2027,7,1))
        self.login(); preview=self.preview()
        goals.update_active_weight_goal(target_weight=205,target_date=date(2027,7,1))
        self.assertEqual(self.confirm(preview).status_code,409)
        self.assertEqual(goals.get_active_weight_goal()["target_weight"],205)
        self.assertIsNone(goals.get_latest_weight_goal_calculation())

    def test_tampered_confirmation_and_csrf(self):
        self.login(); preview=self.preview()
        self.assertEqual(self.confirm(preview,weight="219").status_code,409)
        self.assertIsNone(goals.get_active_weight_goal())
        self.assertEqual(self.client.post("/goals/edit",data={"target_weight":"220","target_date":"2027-05-01"}).status_code,400)

    def test_preview_error_keeps_entered_weight_and_date_and_allows_retry(self):
        self.login()
        page=self.preview("220","2026-12-25")
        self.assertEqual(page.status_code,400)
        self.assertIn(b'Choose a future goal date',page.data)
        self.assertIn(b'value="220"',page.data)
        self.assertIn(b'value="2026-12-25"',page.data)
        retried=self.post("/goals/edit",page,target_weight="220",target_date="2027-05-01")
        self.assertEqual(retried.status_code,200)
        self.assertIsNone(goals.get_active_weight_goal())

    def test_atomic_save_failure_preserves_old_goal_and_calculations(self):
        goal=goals.create_weight_goal(start_date=DAY-timedelta(days=2),start_weight=245,target_weight=210,target_date=date(2027,7,1))
        self.login(); preview=self.preview()
        with database.get_connection(database.DATABASE_PATH) as conn:
            conn.execute("""CREATE TRIGGER reject_calculation BEFORE INSERT ON weight_goal_calculations
              BEGIN SELECT RAISE(ABORT,'simulated insert failure'); END""")
        self.assertEqual(self.confirm(preview).status_code,503)
        self.assertEqual(goals.get_active_weight_goal()["target_weight"],goal["target_weight"])
        self.assertIsNone(goals.get_latest_weight_goal_calculation())

    def test_ambitious_date_warns_and_optional_suggestions_never_saved_implicitly(self):
        self.login()
        preview=self.preview("190","2026-12-26")
        self.assertEqual(preview.status_code,200)
        self.assertIn(b"exceeds the calculator",preview.data)
        self.assertEqual(self.confirm(preview,"190","2026-12-26").status_code,303)
        self.assertFalse(goals.get_latest_weight_goal_calculation()["safely_reachable"])
        self.assertEqual(meal_targets.load_targets(),meal_targets.blank_targets())
