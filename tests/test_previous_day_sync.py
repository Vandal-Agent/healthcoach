from contextlib import ExitStack
from datetime import datetime, date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import re
import gspread
from werkzeug.security import generate_password_hash
import private_web_runtime
with patch("logging.basicConfig"):
    import app

class JanOne(datetime):
    @classmethod
    def now(cls, tz=None):
        dt = datetime(2027, 1, 1, 8)
        return tz.localize(dt) if tz else dt

class Sheet:
    col_count = 20
    def __init__(self, rows):
        self.rows = [list(r) for r in rows]
        self.fail = False
    def get_all_values(self):
        return [list(r) for r in self.rows]
    def append_row(self, row):
        if self.fail: raise RuntimeError("private sheet unavailable")
        self.rows.append(list(row))
    def batch_update(self, data, **kwargs):
        if self.fail: raise RuntimeError("private sheet unavailable")
        for item in data:
            match = re.fullmatch(r"([A-T])(\d+)(?::([A-T])(\d+))?", item["range"])
            assert match, item
            col = ord(match[1])-65
            idx = int(match[2])-1
            while len(self.rows[idx]) < col+1: self.rows[idx].append("")
            self.rows[idx][col] = item["values"][0][0]
    def update(self, *, range_name, values, **kw):
        # Existing current-day handler would change this row; keep its real effect.
        match = re.fullmatch(r"A(\d+):T\d+", range_name)
        assert match, range_name
        self.rows[int(match[1])-1] = list(values[0])

class Book:
    def __init__(self, tabs): self.tabs = tabs
    def worksheet(self, name):
        if name not in self.tabs: raise gspread.WorksheetNotFound(name)
        return self.tabs[name]
    def add_worksheet(self, title, rows, cols):
        assert title not in self.tabs
        self.tabs[title] = Sheet([])
        return self.tabs[title]

class PreviousDaySyncTests(TestCase):
    def setUp(self):
        stack = ExitStack(); self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(patch.object(app, "datetime", JanOne))
        stack.enter_context(patch.object(app, "APPLE_HEALTH_SYNC_FILE", str(self.root/"current.json")))
        stack.enter_context(patch.object(app, "APPLE_HEALTH_YESTERDAY_SYNC_FILE", str(self.root/"yesterday.json"), create=True))
        stack.enter_context(patch.dict("os.environ", {"HEALTH_LEGACY_WEBHOOK_DISABLED":"0"}))
        self.old = ["12/31/2026 09:00 PM", 1000, 1800, 200, "7:30", 60, 240, 30, "=SUM(2,3)", 120,
                    12, 31, 88, 110, 70, "12/31/2026 8:00 AM", "12/31/2026 8:00 AM", "12/31/2026 8:00 AM", "", ""]
        self.today = ["01/01/2027 07:00 AM", 472, 500, 100, "8:00", 61, 239, 29, 200, 30, 5]+[""]*9
        self.dec=Sheet([app.HEADERS,self.old]); self.jan=Sheet([app.HEADERS,self.today])
        self.book=Book({"December 2026":self.dec,"January 2027":self.jan})
        self.client=Mock()
        self.client.open.return_value=self.book
        self.client.open_by_key.return_value=self.book
        stack.enter_context(patch.object(app,"get_gspread_client",return_value=self.client))
        stack.enter_context(patch.object(app,"GOOGLE_SHEET_ID","account-1-sheet"))
        self.env={"HEALTH_PRIVATE_WEB_ENABLED":"1","HEALTH_PRIVATE_WEB_HOST":"first.example.com",
                  "HEALTH_PRIVATE_WEB_SECRET":"s"*64,"HEALTH_PRIVATE_WEB_PASSWORD_HASH":generate_password_hash("test-only"),
                  "HEALTH_SYNC_TOKEN":"t"*64}
        self.web=private_web_runtime.make_live_app(app,self.env).test_client()
        self.base="https://first.example.com"; self.auth={"Authorization":"Bearer "+"t"*64}
    def post(self, data, **kw):
        return self.web.post("/webhook",json=data,base_url=kw.get("base",self.base),headers=kw.get("headers",self.auth))
    def test_retry_replaces_correct_prior_year_and_preserves_every_other_cell(self):
        payload={"activity_date":"2026-12-31","steps":12345,"total_calories":2500,"active_calories":500,"exercise_minutes":44}
        for i in range(2):
            res=self.post(payload); self.assertEqual(res.status_code,200,res.data)
            self.assertEqual(res.json["activity_date"],"2026-12-31")
        expected=list(self.old); expected[1:4]=[12345,2500,500]; expected[10]=44
        self.assertEqual(self.dec.rows,[app.HEADERS,expected])
        self.assertEqual(self.jan.rows,[app.HEADERS,self.today])
        self.assertFalse((self.root/"current.json").exists())
        self.client.open.assert_not_called()
        self.client.open_by_key.assert_called_with("account-1-sheet")
    def test_missing_preserves_and_legitimate_zero_updates(self):
        res=self.post({"activity_date":"2026-12-31","steps":0,"total_calories":"missing","active_calories":None,"exercise_minutes":0})
        self.assertEqual(res.status_code,200,res.data)
        expected=list(self.old); expected[1]=0; expected[10]=0
        self.assertEqual(self.dec.rows,[app.HEADERS,expected])
    def test_invalid_requests_are_rejected_before_any_sheet_access(self):
        for payload in ({"activity_date":"2027-01-01","steps":10},{"activity_date":"2026-12-30","steps":10},
                        {"activity_date":"2026-12-31T00:00:00","steps":10},{"activity_date":None,"steps":10},
                        {"activity_date":"2026-12-31","weight":123,"steps":10},
                        {"activity_date":"2026-12-31","steps":True}, {"activity_date":"2026-12-31","steps":"NaN"},
                        {"activity_date":"2026-12-31","steps":-1},{"activity_date":"2026-12-31","steps":1.5},
                        {"activity_date":"2026-12-31","total_calories":0},
                        {"activity_date":"2026-12-31","steps":"missing"}):
            with self.subTest(payload=payload):
                self.assertEqual(self.post(payload).status_code,400)
        self.client.open_by_key.assert_not_called()
    def test_legacy_and_foreign_token_cannot_backfill(self):
        payload={"activity_date":"2026-12-31","steps":10}
        self.assertEqual(app.app.test_client().post("/webhook",json=payload).status_code,401)
        self.assertEqual(self.post(payload,headers={"Authorization":"Bearer "+"q"*64}).status_code,401)
        self.assertEqual(self.post(payload,headers={}).status_code,401)
        self.assertEqual(self.post(payload,base="http://first.example.com").status_code,400)
        self.client.open_by_key.assert_not_called()
    def test_missing_month_creates_only_dated_activity_row(self):
        del self.book.tabs["December 2026"]
        self.assertEqual(self.post({"activity_date":"2026-12-31","steps":12}).status_code,200)
        row=self.book.tabs["December 2026"].rows[1]
        self.assertEqual(row[:2],["12/31/2026 12:00 AM",12])
        self.assertEqual(row[2:],[""]*18)
        self.assertEqual(self.jan.rows,[app.HEADERS,self.today])
    def test_failure_does_not_claim_sync_or_leak_error(self):
        self.dec.fail=True
        res=self.post({"activity_date":"2026-12-31","steps":10})
        self.assertEqual(res.status_code,503)
        self.assertNotIn(b"private sheet unavailable",res.data)
        self.assertFalse((self.root/"yesterday.json").exists())
        self.assertFalse((self.root/"current.json").exists())
    def test_bad_sheet_headers_are_not_written(self):
        self.dec.rows[0][1]="Protein"
        res=self.post({"activity_date":"2026-12-31","steps":777})
        self.assertEqual(res.status_code,503)
        self.assertEqual(self.dec.rows[1],self.old)
    def test_partial_success_marker_distinguishes_previous_day_from_current_sync(self):
        self.assertEqual(self.post({"activity_date":"2026-12-31","steps":100}).status_code,200)
        self.assertIn("partial",app.format_yesterday_activity_sync().lower())
        self.assertEqual(self.post({"activity_date":"2026-12-31","total_calories":2000,"active_calories":400,"exercise_minutes":20}).status_code,200)
        summary=app.format_yesterday_activity_sync()
        self.assertIn("Dec 31",summary)
        self.assertIn("4 of 4",summary)
        self.assertFalse((self.root/"current.json").exists())
        login=self.web.get("/login",base_url=self.base)
        csrf=re.search(rb'name="csrf" value="([^"]+)"',login.data)[1].decode()
        self.web.post("/login",base_url=self.base,data={"csrf":csrf,"password":"test-only"})
        page=self.web.get("/health/sync",base_url=self.base)
        self.assertEqual(page.status_code,200)
        self.assertIn(b"4 of 4",page.data)
        self.assertIn(b"not yet recorded",page.data)

    def test_spring_forward_uses_calendar_yesterday_not_24_hour_subtraction(self):
        class MarchFifteen(datetime):
            @classmethod
            def now(cls, tz=None):
                dt = datetime(2027, 3, 15, 0, 15)
                return tz.localize(dt) if tz else dt
        march=Sheet([app.HEADERS])
        self.book.tabs["March 2027"]=march
        with patch.object(app,"datetime",MarchFifteen):
            self.assertEqual(self.post({"activity_date":"2027-03-14","steps":8000}).status_code,200)
            self.assertEqual(self.post({"activity_date":"2027-03-13","steps":8000}).status_code,400)
        self.assertEqual(march.rows[1][:2],["03/14/2027 12:00 AM",8000])

    def test_two_account_tokens_books_and_marker_paths_are_independent(self):
        other=Book({"December 2026":Sheet([app.HEADERS])})
        self.client.open_by_key.side_effect=lambda key: {"account-1-sheet":self.book,"account-2-sheet":other}[key]
        second_env=dict(self.env,HEALTH_PRIVATE_WEB_HOST="second.example.com",HEALTH_SYNC_TOKEN="q"*64,
                        HEALTH_PRIVATE_WEB_SECRET="r"*64)
        second=private_web_runtime.make_live_app(app,second_env).test_client()
        payload={"activity_date":"2026-12-31","steps":6000}
        self.assertEqual(self.post(payload).status_code,200)
        with patch.object(app,"GOOGLE_SHEET_ID","account-2-sheet"),patch.object(app,"APPLE_HEALTH_YESTERDAY_SYNC_FILE",str(self.root/"second.json")):
            self.assertEqual(second.post("/webhook",base_url="https://second.example.com",
                                        headers=self.auth,json=payload).status_code,401)
            self.assertEqual(second.post("/webhook",base_url="https://second.example.com",
                                        headers={"Authorization":"Bearer "+"q"*64},
                                        json={"activity_date":"2026-12-31","steps":123}).status_code,200)
        self.assertEqual(self.dec.rows[1][1],6000)
        self.assertEqual(other.tabs["December 2026"].rows[1][1],123)
        self.assertTrue((self.root/"second.json").exists())
        self.assertTrue((self.root/"yesterday.json").exists())
