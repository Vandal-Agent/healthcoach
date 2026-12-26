from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from werkzeug.security import generate_password_hash
import csv
import io
import re

from food import database, finder, ledger, library, pantry, goals
import private_web

DAY=date(2026,12,24)
PAST=date(2026,12,23)

class WebExportsTests(TestCase):
    def setUp(self):
        stack=ExitStack(); self.addCleanup(stack.close)
        db=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for mod in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(mod,"DATABASE_PATH",db))
        database.initialize_database(db)
        result=library.add_food_with_nutrition(canonical_name="=HYPERLINK(1)",serving_description="1 item",
            serving_amount=1,serving_unit="item",verification_status="verified",verification_source="user_entered",
            calories=100,protein_g=0,sugar_g=None)
        self.fid=result["food"]["food_id"]
        ledger.add_food_entry(entry_date=PAST,meal_category="lunch",food_id=self.fid,quantity=1.5,logging_source="manual")
        library.add_user_nutrition_version(food_id=self.fid,calories=500,protein_g=8,carbohydrates_g=5,
            fat_g=2,fiber_g=0,sugar_g=0,sodium_mg=5)
        self.reader=Mock(return_value={"sheet_available":True,"completed":{"records_by_date":{
            PAST:{"weight":240,"steps":0,"sleep_hours":None},
            DAY:{"weight":239,"steps":123}}},"heart":{"days":[{"date":PAST,"resting_heart_rate":65}]}})
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test"),
            metrics=lambda d:{},today=lambda:DAY,secure=False,report_reader=self.reader,sync=Mock())
        self.client=self.app.test_client()
    def token(self,page):
        return re.search(rb'name="csrf" value="([^"]+)"',page.data)[1].decode()
    def login(self):
        page=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(page),"password":"test"})
    def request_export(self,kind,start=PAST,end=DAY,**overrides):
        page=self.client.get("/reports/export")
        self.assertEqual(page.status_code,200)
        data={"csrf":self.token(page),"start":str(start),"end":str(end),"format":kind}
        data.update(overrides)
        return self.client.post("/reports/export",data=data)
    def rows(self,response):
        self.assertEqual(response.status_code,200)
        self.assertIn("attachment",response.headers["Content-Disposition"])
        self.assertIn("no-store",response.headers["Cache-Control"])
        return list(csv.DictReader(io.StringIO(response.data.decode("utf-8-sig"))))
    def test_food_snapshot_csv_private_and_formula_safe(self):
        self.assertEqual(self.client.get("/reports/export").status_code,302)
        self.login()
        rows=self.rows(self.request_export("food"))
        self.assertEqual(len(rows),1)
        row=rows[0]
        self.assertEqual(row["date"],str(PAST))
        self.assertEqual(row["meal"],"lunch")
        self.assertEqual(row["food_name"],"'=HYPERLINK(1)")
        self.assertEqual(float(row["calories_kcal"]),150)
        self.assertEqual(float(row["protein_g"]),0)
        self.assertEqual(row["sugar_g"],"")
        self.reader.assert_not_called()
        self.assertEqual(ledger.get_daily_totals(PAST)["calories"],150)
    def test_health_zero_and_unknown_and_today_status(self):
        self.login()
        rows=self.rows(self.request_export("health",date(2026,12,22),DAY))
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[0]["steps"],"")
        self.assertEqual(float(rows[1]["steps"]),0)
        self.assertEqual(rows[1]["sleep_hours"],"")
        self.assertEqual(float(rows[1]["resting_heart_rate_bpm"]),65)
        self.assertEqual(rows[2]["day_status"],"in-progress")
        self.reader.assert_called_once_with(DAY,"export",3)
    def test_no_get_fetch_bad_dates_or_csrf(self):
        self.login()
        for start,end in ((DAY,PAST),(date(2026,1,1),DAY),(DAY,date(2026,12,25))):
            self.assertEqual(self.request_export("health",start,end).status_code,400)
        self.assertEqual(self.request_export("health",csrf="bad").status_code,400)
        self.reader.assert_not_called()
    def test_unavailable_health_no_false_csv(self):
        self.login()
        self.reader.return_value={"sheet_available":False}
        r=self.request_export("health")
        self.assertEqual(r.status_code,503)
        self.assertNotIn("Content-Disposition",r.headers)
        self.assertEqual(self.request_export("food").status_code,200)
    def test_print_summary(self):
        self.login()
        r=self.request_export("print")
        self.assertEqual(r.status_code,200)
        self.assertIn(b"Printable summary",r.data)
        self.assertIn(b"Health Tracker",r.data)
        self.assertIn(b"150",r.data)
        self.assertIn(b"Not recorded",r.data)
        self.assertIn(b"In progress",r.data)
    def test_unused_notes_feature_not_exposed(self):
        self.login()
        self.assertNotIn(b"Download wellness notes",self.client.get("/reports/export").data)
        self.assertEqual(self.request_export("notes").status_code,400)
        self.assertEqual(self.client.get("/daily-notes").status_code,404)
        with database.get_connection(database.DATABASE_PATH) as conn:
            self.assertIsNone(conn.execute("SELECT 1 FROM sqlite_master WHERE name='daily_wellness_notes'").fetchone())
    def test_print_when_tracker_unavailable(self):
        self.login()
        self.reader.side_effect=RuntimeError("private-token")
        result=self.request_export("print")
        self.assertEqual(result.status_code,200)
        self.assertIn(b"Health Tracker unavailable",result.data)
        self.assertNotIn(b"private-token",result.data)
    def test_real_reader_exact_window_single_tracker_read(self):
        from private_web_reports import make_reports_reader
        with patch("logging.basicConfig"):
            import app as bot
        from types import SimpleNamespace
        rows=[
            ["12/23/2026 06:00 AM","100","350","50","8","65","240","32","",""]+[""]*10,
            ["12/23/2026 10:00 AM","0","","","0:00","","239","","",""]+[""]*10,
            ["09/30/2026 06:00 AM","500","","","7","","245","","",""]+[""]*10,
        ]
        read=Mock(return_value=rows)
        fake=SimpleNamespace(get_recent_rows_read_only=read,
            build_completed_day_report_data=bot.build_completed_day_report_data,
            build_health_history_data=bot.build_health_history_data)
        reader=make_reports_reader(fake)
        data=reader(DAY,"export",90)
        self.assertTrue(data["sheet_available"])
        read.assert_called_once_with(reference_date=DAY,days_back=89)
        from private_web_exports import health_rows
        records=health_rows(lambda *args:data,date(2026,12,23),DAY,DAY)
        self.assertEqual(len(records),2)
        self.assertEqual(records[0]["weight"],239)
        self.assertEqual(records[0]["sleep_hours"],8)
        self.assertEqual(records[0]["steps"],0)
        self.assertIsNone(records[1]["weight"])
