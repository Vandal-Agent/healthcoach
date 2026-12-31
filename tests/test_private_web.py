from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from unittest import TestCase
from unittest.mock import patch
from werkzeug.security import generate_password_hash

from food import database, finder, ledger, library, pantry, goals
import private_web

class PrivateWebTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for module in (database, finder, ledger, library, pantry, goals):
            stack.enter_context(patch.object(module, "DATABASE_PATH", root / "food.db"))
        database.initialize_database(root / "food.db")
        self.day = date(2026, 12, 24)
        self.food = library.add_food_with_nutrition(
            canonical_name="Test apple", serving_description="1 apple", serving_amount=1,
            serving_unit="serving", verification_status="verified",
            verification_source="user_label", calories=95, protein_g=0.5,
        )["food"]["food_id"]
        self.entry = ledger.add_food_entry(entry_date=self.day, meal_category="breakfast",
            food_id=self.food, quantity=1, logging_source="manual")["food_entry_id"]
        self.yesterday = ledger.add_food_entry(entry_date="2026-12-23", meal_category="lunch",
            food_id=self.food, quantity=2, logging_source="manual")["food_entry_id"]
        ledger.save_food_favorite(food_id=self.food, quantity=2, meal_category="breakfast")
        self.synced = []
        self.app = private_web.create_app(secret="a" * 64, password_hash=generate_password_hash("test-password"),
            today=lambda: self.day, metrics=lambda day: {"steps":0, "sleep_hours":None},
            sync=self.synced.append, secure=False)
        self.app.testing = True
        self.client = self.app.test_client()

    def token(self, response, name):
        return re.search(rb'name="' + name.encode() + rb'" value="([^"]+)"', response.data)[1].decode()

    def login(self):
        form = self.client.get("/login")
        return self.client.post("/login", data={"csrf":self.token(form,"csrf"), "password":"test-password"})

    def test_config_required(self):
        with self.assertRaises(ValueError):
            private_web.create_app(secret="", password_hash="", metrics=lambda d:{}, sync=None)

    def test_private_and_no_store(self):
        self.assertEqual(self.client.get("/").status_code, 302)
        self.assertEqual(self.client.post("/login", data={"password":"test-password"}).status_code, 400)
        self.login()
        r = self.client.get("/food")
        self.assertIn(b"Test apple", r.data)
        self.assertIn("no-store", r.headers["Cache-Control"])
        self.assertIn(b"95", r.data)
        self.assertIn(b"Not recorded", r.data)
        self.assertIn(b"0 steps", r.data)
        self.assertNotIn(b"190 kcal", r.data)
        self.assertIn(b"190", self.client.get("/?day=2026-12-23").data)

    def test_add_once_exact_day_and_sync(self):
        self.login()
        form = self.client.get(f"/add?day={self.day}&meal=breakfast")
        self.assertIn(b"Test apple", form.data)
        self.assertIn(b'value="2.0"', form.data)
        data = {"csrf":self.token(form,"csrf"), "action":self.token(form,"action"),
                "day":str(self.day), "meal":"breakfast", "food_id":str(self.food),"quantity":"2"}
        self.assertEqual(self.client.post("/add", data=data).status_code, 303)
        self.assertEqual(self.client.post("/add", data=data).status_code, 409)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],285)
        self.assertEqual(self.synced,[self.day])

    def test_cross_day_edit_rejected(self):
        self.login()
        self.assertEqual(self.client.get(f"/entry/{self.yesterday}?day={self.day}").status_code,404)

    def test_edit_and_delete_refresh(self):
        self.login()
        path=f"/entry/{self.entry}?day={self.day}"
        r=self.client.get(path)
        data={"csrf":self.token(r,"csrf"),"action":self.token(r,"action"),"quantity":"0.5","meal":"dinner","operation":"edit"}
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],47.5)
        r=self.client.get(path)
        data={"csrf":self.token(r,"csrf"),"action":self.token(r,"action"),"operation":"delete","confirm":"yes"}
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],0)
        self.assertEqual(ledger.get_daily_totals("2026-12-23")["calories"],190)

    def test_bad_quantity(self):
        self.login()
        path=f"/entry/{self.entry}?day={self.day}"
        r=self.client.get(path)
        data={"csrf":self.token(r,"csrf"),"action":self.token(r,"action"),"quantity":"nan","meal":"dinner","operation":"edit"}
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)

    def test_stale_day_and_invalid_csrf(self):
        self.login()
        self.assertEqual(self.client.get("/?day=2026-12-25").status_code,400)
        self.assertEqual(self.client.post("/add",data={"day":str(self.day)}).status_code,400)

    def test_manifest(self):
        self.assertEqual(self.client.get("/manifest.webmanifest").json["display"],"standalone")

    def test_short_search_does_not_crash(self):
        self.login()
        r=self.client.get(f"/add?day={self.day}&meal=breakfast")
        r=self.client.post("/add",data={"csrf":self.token(r,"csrf"),"day":str(self.day),"meal":"breakfast","query":"a"})
        self.assertEqual(r.status_code,400)

    def test_pantry_search_and_library(self):
        pantry.add_pantry_item(display_name="Test apple",food_id=self.food)
        self.login()
        r=self.client.get("/library?kind=pantry")
        self.assertIn(b"Test apple",r.data)
        r=self.client.post("/library",data={"csrf":self.token(r,"csrf"),"kind":"pantry","query":"apple"})
        self.assertIn(b"Test apple",r.data)

    def test_stale_edit_does_not_overwrite_new_amount(self):
        self.login()
        path=f"/entry/{self.entry}?day={self.day}"
        r=self.client.get(path)
        ledger.update_food_entry(self.entry,quantity=2)
        data={"csrf":self.token(r,"csrf"),"action":self.token(r,"action"),"quantity":"0.5","meal":"dinner","operation":"edit"}
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],190)

    def test_sync_failure_does_not_duplicate(self):
        self.login()
        path=f"/entry/{self.entry}?day={self.day}"
        r=self.client.get(path)
        data={"csrf":self.token(r,"csrf"),"action":self.token(r,"action"),"quantity":"0.5","meal":"dinner","operation":"edit"}
        def fail(day): raise RuntimeError("private error")
        # A failing callback must not undo a valid ledger operation.
        app = private_web.create_app(secret="b"*64,password_hash=generate_password_hash("test-password"),
            today=lambda:self.day,metrics=lambda d:{},sync=fail,secure=False)
        self.client=app.test_client()
        self.login()
        r=self.client.get(path)
        data.update(csrf=self.token(r,"csrf"),action=self.token(r,"action"))
        r=self.client.post(path,data=data,follow_redirects=True)
        self.assertIn(b"Tracker synchronization needs attention",r.data)
        self.assertNotIn(b"private error",r.data)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],47.5)

    def test_production_requires_shared_lock(self):
        with self.assertRaises(ValueError):
            private_web.create_app(secret="b"*64,password_hash=generate_password_hash("test-password"),
                metrics=lambda d:{},sync=lambda d:None)

    def test_logout_revokes_old_session_cookie(self):
        self.login()
        old = self.client.get_cookie("healthcoach_private").value
        report=self.client.get("/")
        self.client.post("/logout",data={"csrf":self.token(report,"csrf")})
        self.client.set_cookie("healthcoach_private",old)
        self.assertEqual(self.client.get("/").status_code,302)

    def test_favorites_dashboard_and_meal_navigation(self):
        self.login()
        home=self.client.get("/food")
        self.assertIn(b"Manage favorites",home.data)
        self.assertIn(b"/favorites?",home.data)
        self.assertNotIn(b"Log from photo",home.data)
        meal=self.client.get(f"/add?day={self.day}&meal=breakfast")
        self.assertIn(b"Manage Favorites",meal.data)

    def test_photo_navigation_when_configured(self):
        photo_app=private_web.create_app(secret="b"*64,password_hash=generate_password_hash("test-password"),
            today=lambda:self.day,metrics=lambda d:{},sync=self.synced.append,secure=False,
            photo_reader=lambda *args,**kwargs:None)
        self.client=photo_app.test_client()
        self.login()
        home=self.client.get("/food")
        self.assertIn(b"Log from photo",home.data)
        self.assertIn(b"/photo?",home.data)
        meal=self.client.get(f"/add?day={self.day}&meal=breakfast")
        self.assertIn(b"Log from photo",meal.data)
        self.assertIn(b"/photo?",meal.data)
