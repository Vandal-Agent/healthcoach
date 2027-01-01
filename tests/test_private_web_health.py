from datetime import date, timedelta
import re
from threading import RLock
from unittest import TestCase
from unittest.mock import patch, Mock
from werkzeug.security import generate_password_hash
import private_web

class WebHealthTests(TestCase):
    def setUp(self):
        from contextlib import ExitStack
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from food import database, finder, ledger, library, pantry, goals
        stack=ExitStack()
        self.addCleanup(stack.close)
        path=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",path))
        database.initialize_database(path)
        self.day = date(2026,12,24)
        self.values = {"sleep_hours":None,"weight":240.5}
        self.writes = []
        def record(day,kind,value):
            self.writes.append((day,kind,value))
            if kind == "sleep":
                self.values["sleep_hours"] = 7.25
            else:
                self.values["weight"] = float(value)
            return True, "Saved."
        self.record = Mock(side_effect=record)
        self.app = private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test-password"),
            today=lambda:self.day, metrics=lambda day:dict(self.values),
            record_health=self.record, health_lock=RLock(),secure=False)
        self.app.testing = True
        self.client = self.app.test_client()

    def token(self,response,name):
        return re.search(rb'name="' + name.encode() + rb'" value="([^"]+)"',response.data)[1].decode()

    def login(self):
        form=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(form,"csrf"),"password":"test-password"})

    def form(self,kind):
        response=self.client.get("/inputs")
        self.assertEqual(response.status_code,200)
        # Each independent form carries its own one-time token.
        part=response.data.split(('action="/health/'+kind+'"').encode())[1].split(b"</form>")[0]
        return {"csrf":self.token(response,"csrf"),
                "action":re.search(rb'name="action" value="([^"]+)"',part)[1].decode(),
                "day":str(self.day)}

    def test_auth_and_display(self):
        self.assertEqual(self.client.get("/health").status_code,302)
        self.login()
        response=self.client.get("/health")
        self.assertIn(b"Not recorded",response.data)
        self.assertIn(b"240.5",response.data)
        self.assertNotIn(b'action="/health/sleep"',response.data)
        self.assertIn(b"Last night",self.client.get("/inputs").data)
        self.assertEqual(self.client.post("/health/sleep",data={"value":"7:15"}).status_code,400)
        self.record.assert_not_called()

    def test_save_only_selected_metric_and_prevent_duplicate(self):
        self.login()
        form=self.form("sleep");form["value"]="7:15"
        r=self.client.post("/health/sleep",data=form,follow_redirects=True)
        self.assertEqual(r.status_code,200)
        self.assertIn(b"Saved.",r.data)
        self.assertEqual(self.writes,[(self.day,"sleep","7:15")])
        self.assertEqual(self.client.post("/health/sleep",data=form).status_code,409)
        form=self.form("weight");form["value"]="239.8"
        self.assertEqual(self.client.post("/health/weight",data=form).status_code,303)
        self.assertEqual(self.values["weight"],239.8)

    def test_invalid_blank_or_zero_never_saved(self):
        self.login()
        for kind,value in (("sleep",""),("sleep","0:00"),("sleep","7:99"),("weight","nan"),("weight","0"),("weight","701")):
            with self.subTest(kind=kind,value=value):
                form=self.form(kind);form["value"]=value
                self.assertEqual(self.client.post("/health/"+kind,data=form).status_code,400)
        self.record.assert_not_called()

    def test_reject_stale_value_or_date(self):
        self.login()
        form=self.form("weight");form["value"]="239.8"
        self.values["weight"]=240
        self.assertEqual(self.client.post("/health/weight",data=form).status_code,409)
        form=self.form("sleep");form["value"]="7:15"
        self.day+=timedelta(days=1)
        self.assertEqual(self.client.post("/health/sleep",data=form).status_code,409)
        self.record.assert_not_called()

    def test_storage_failure_is_not_success(self):
        self.login()
        form=self.form("weight");form["value"]="239.8"
        self.record.side_effect=RuntimeError("secret detail")
        r=self.client.post("/health/weight",data=form)
        self.assertEqual(r.status_code,503)
        self.assertNotIn(b"secret detail",r.data)
