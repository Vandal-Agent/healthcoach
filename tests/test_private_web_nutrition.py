from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from unittest import TestCase
from unittest.mock import patch
from werkzeug.security import generate_password_hash

import private_web
from food import database, finder, ledger, library, pantry, goals, recipes

DAY=date(2026,12,24)

class NutritionWebTests(TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        temp=Path(stack.enter_context(TemporaryDirectory()))
        for mod in (database,finder,ledger,library,pantry,goals,recipes):
            stack.enter_context(patch.object(mod,"DATABASE_PATH",temp/"food.db"))
        database.initialize_database(temp/"food.db")
        self.synced=[]
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test"),
               today=lambda:DAY,metrics=lambda d:{},sync=self.synced.append,secure=False)
        self.app.testing=True
        self.client=self.app.test_client()
    def login(self):
        page=self.client.get("/login")
        csrf=re.search(rb'name="csrf" value="([^"]+)"',page.data)[1].decode()
        self.client.post("/login",data={"csrf":csrf,"password":"test"})
    def food(self,name,calories,**kwargs):
        return library.add_food_with_nutrition(canonical_name=name,serving_description="1 serving",
            serving_amount=1,serving_unit="serving",verification_status=kwargs.pop("verification_status","verified"),
            verification_source="user_package_label",calories=calories,**kwargs)["food"]["food_id"]
    def log(self,food,quantity=1,day=DAY,**kwargs):
        return ledger.add_food_entry(entry_date=day,meal_category="lunch",food_id=food,quantity=quantity,
            logging_source="manual",**kwargs)
    def test_auth_and_empty_day_not_recorded(self):
        self.assertEqual(self.client.get("/nutrition").status_code,302)
        self.login()
        page=self.client.get("/nutrition")
        self.assertEqual(page.status_code,200)
        self.assertEqual(page.data.count(b"Not recorded"),7)
        self.assertIn(b"0 of 0",page.data)
        self.assertIn(b"No food entries",page.data)
        self.assertEqual(self.synced,[])
    def test_coverage_zero_missing_and_exact_day(self):
        food=self.food("Known snack",100,protein_g=3,carbohydrates_g=0,fat_g=2,sugar_g=0)
        other=self.food("Unknown label",80,protein_g=None)
        self.log(food);self.log(other)
        self.log(food,quantity=4,day="2026-12-23")
        self.login()
        page=self.client.get("/nutrition?day=2026-12-24")
        self.assertIn(b"180 kcal",page.data)
        self.assertIn(b"3 g",page.data)
        self.assertIn(b"0 g",page.data)
        self.assertIn(b"1 of 2",page.data)
        self.assertIn(b"0 of 2",page.data)
        self.assertIn(b"Partial",page.data)
        self.assertNotIn(b"400 kcal",page.data)
        prev=self.client.get("/nutrition?day=2026-12-23")
        self.assertIn(b"400 kcal",prev.data)
        self.assertIn(b"/?day=2026-12-23",prev.data)
        self.assertEqual(self.synced,[])
    def test_frozen_versions_and_contributors_never_merge(self):
        fid=self.food("Test snack",100,protein_g=1,sodium_mg=100)
        self.log(fid,quantity=2,quantity_is_estimated=True)
        self.log(fid,quantity=1)
        library.add_user_nutrition_version(food_id=fid,verification_status="estimated",verification_source="visual_estimate",
            calories=200,protein_g=2,carbohydrates_g=None,fat_g=None,fiber_g=None,sugar_g=None,sodium_mg=400)
        self.log(fid,quantity=1)
        self.login()
        page=self.client.get("/nutrition?nutrient=sodium_mg")
        self.assertIn(b"700 mg",page.data)
        self.assertIn(b"Version 1",page.data)
        self.assertIn(b"Version 2",page.data)
        self.assertIn(b"400 mg",page.data)
        self.assertIn(b"300 mg",page.data)
        self.assertIn(b"Estimated amount",page.data)
        self.assertIn(b"Estimated nutrition",page.data)
        self.assertLess(page.data.index(b"Version 2"),page.data.index(b"Version 1"))
        self.assertEqual(self.synced,[])
    def test_bad_metric_and_date_rejected(self):
        self.login()
        self.assertEqual(self.client.get("/nutrition?nutrient=bogus").status_code,400)
        self.assertEqual(self.client.get("/nutrition?day=2026-12-25").status_code,400)

    def test_positive_small_amount_not_rendered_as_zero(self):
        fid=self.food("Small amount",10,fiber_g=0.02,sugar_g=0)
        self.log(fid)
        self.login()
        page=self.client.get("/nutrition?nutrient=fiber_g")
        self.assertIn(b"0.02 g",page.data)
        self.assertIn(b"1 of 1",page.data)
        self.assertNotIn(b"Partial total",page.data)

    def test_direct_get_unavailable_does_not_create_database(self):
        self.login()
        missing=Path(database.DATABASE_PATH).parent/"missing.db"
        with patch.object(ledger,"DATABASE_PATH",missing):
            page=self.client.get("/nutrition")
            self.assertEqual(page.status_code,503)
            self.assertIn(b"Food Ledger is temporarily unavailable",page.data)
            self.assertFalse(missing.exists())
