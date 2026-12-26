from datetime import date
from unittest import TestCase
from unittest.mock import patch
import re

import test_private_web
from food import ledger,library,recipes
import private_web


class HistoryWebTests(TestCase):
    token=test_private_web.PrivateWebTests.token
    login=test_private_web.PrivateWebTests.login

    def setUp(self):
        test_private_web.PrivateWebTests.setUp(self)
        recipes_patch=patch.object(recipes,"DATABASE_PATH",ledger.DATABASE_PATH)
        recipes_patch.start()
        self.addCleanup(recipes_patch.stop)
        self.old=date(2026,11,3)
        self.old_entry=ledger.add_food_entry(entry_date=self.old,meal_category="lunch",
            food_id=self.food,quantity=2,logging_source="manual")["food_entry_id"]

    def test_calendar_auth_month_and_logged_marker(self):
        self.assertEqual(self.client.get("/history").status_code,302)
        self.login()
        response=self.client.get("/history?month=2026-11")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"November 2026",response.data)
        self.assertRegex(response.data,rb'data-date="2026-11-03"[^>]*data-logged="true"')
        self.assertIn(b'day=2026-11-03',response.data)
        self.assertIn(b"December 2026",self.client.get("/history").data)
        for month in ("2027-01","2026-13","202611","1899-12"):
            self.assertEqual(self.client.get("/history?month="+month).status_code,400)

    def test_dated_dashboard_and_future_rejection(self):
        self.login()
        r=self.client.get(f"/?day={self.old}")
        self.assertEqual(r.status_code,200)
        self.assertIn(b"November 03, 2026",r.data)
        self.assertIn(b"190 kcal",r.data)
        self.assertIn(b"id=\"log-food\"",r.data)
        self.assertIn(b"day=2026-11-03",r.data)
        self.assertNotIn(b"<h1>Yesterday</h1>",r.data)
        for bad in ("2026-12-25","2026-02-30","20261201","1899-12-31","bad"):
            self.assertEqual(self.client.get("/?day="+bad).status_code,400)

    def test_historical_batch_then_edit_delete_exact_day(self):
        self.login()
        path=f"/add/batch?day={self.old}&meal=breakfast"
        form=self.client.get(path)
        version=library.get_food(self.food)["active_nutrition_version_id"]
        payload={"csrf":self.token(form,"csrf"),"action":self.token(form,"action"),"day":str(self.old),
                 "meal":"breakfast","operation":"review","item":[f"{self.food}:{version}"],f"qty_{self.food}":"2"}
        review=self.client.post("/add/batch",data=payload)
        self.assertEqual(review.status_code,200)
        payload.update(action=self.token(review,"action"),operation="confirm")
        result=self.client.post("/add/batch",data=payload)
        self.assertEqual(result.status_code,303)
        self.assertIn("day=2026-11-03",result.location)
        self.assertEqual(ledger.get_daily_totals(self.old)["calories"],380)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(self.synced,[self.old])
        path=f"/entry/{self.old_entry}?day={self.old}"
        r=self.client.get(path)
        self.assertEqual(self.client.get(f"/entry/{self.old_entry}?day={self.day}").status_code,404)
        data={"csrf":self.token(r,"csrf"),"action":self.token(r,"action"),"operation":"edit","quantity":"0.5","meal":"dinner"}
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(self.old)["calories"],237.5)
        r=self.client.get(path)
        data={"csrf":self.token(r,"csrf"),"action":self.token(r,"action"),"operation":"delete","confirm":"yes"}
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(self.old)["calories"],190)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(self.synced,[self.old]*3)

    def test_historical_typed_date_prefilled_and_repeat_boundaries(self):
        self.login()
        response=self.client.get(f"/typed-food?day={self.old}&meal=lunch")
        self.assertEqual(response.status_code,200)
        self.assertRegex(response.data,rb'name="day"[^>]*value="2026-11-03"')
        r=self.client.post("/typed-food",data={"csrf":self.token(response,"csrf"),"day":str(self.old),
                                                "meal":"lunch","query":"Today I had Test apple"})
        self.assertEqual(r.status_code,400)
        self.assertEqual(self.client.get("/repeat?day=1900-01-01").status_code,400)
        response=self.client.get(f"/repeat?day={self.old}")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"2026-11-02",response.data)

    def test_recipe_list_keeps_day(self):
        self.login()
        response=self.client.get(f"/recipes?day={self.old}")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"day=2026-11-03",response.data)

    def test_valid_but_wrong_date_rejects_batch_action(self):
        self.login()
        page=self.client.get(f"/add/batch?day={self.old}&meal=lunch")
        version=library.get_food(self.food)["active_nutrition_version_id"]
        payload={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),"day":str(self.old),
                 "meal":"lunch","operation":"review","item":[f"{self.food}:{version}"],f"qty_{self.food}":"1"}
        review=self.client.post("/add/batch",data=payload)
        payload.update(action=self.token(review,"action"),operation="confirm",day="2026-11-04")
        self.assertEqual(self.client.post("/add/batch",data=payload).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date="2026-11-04"),[])
        self.assertEqual(self.synced,[])


class HistoricalPhotoTests(TestCase):
    def test_historical_scan_and_confirmation(self):
        import test_private_web_photo as f
        f.PhotoTests.setUp(self)
        self.token=f.PhotoTests.token.__get__(self)
        f.PhotoTests.login(self)
        old="2026-11-03"
        scan=f.PhotoTests.scan(self,day=old)
        self.assertEqual(scan.status_code,200)
        self.assertRegex(scan.data,rb'name="day"[^>]*value="2026-11-03"')
        missing=f.PhotoTests.review(self,scan,operation="log",day="")
        self.assertEqual(missing.status_code,400)
        review=f.PhotoTests.review(self,scan,operation="log",day=old)
        self.assertEqual(review.status_code,200)
        self.assertEqual(f.PhotoTests.confirm(self,review).status_code,303)
        self.assertEqual(ledger.get_daily_totals(old)["calories"],280)
        self.assertEqual(self.synced,[date.fromisoformat(old)])


class HistoricalRecipeTests(TestCase):
    def test_browse_to_date_prefill_and_log(self):
        import test_private_web_recipes as f
        for name in ("food","token","login","form","confirm_recipe"):
            setattr(self,name,getattr(f.WebRecipeTests,name).__get__(self))
        f.WebRecipeTests.setUp(self)
        saved=f.WebRecipeTests.make_recipe(self)
        old="2026-11-03"
        rid=saved["saved_recipe_id"]
        response=self.client.get(f"/recipes?day={old}")
        self.assertIn(f"/recipes/{rid}?day={old}".encode(),response.data)
        response=self.client.get(f"/recipes/{rid}?day={old}")
        self.assertIn(f"/recipes/{rid}/log?day={old}".encode(),response.data)
        path=f"/recipes/{rid}/log?day={old}"
        page=self.client.get(path)
        self.assertRegex(page.data,rb'name="day"[^>]*value="2026-11-03"')
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),"day":old,"meal":"dinner","quantity":"1"}
        review=self.client.post(path,data=data)
        data.update(action=self.token(review,"action"))
        self.assertEqual(self.client.post(f"/recipes/{rid}/log/confirm",data=data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(old)["calories"],140)
        self.assertEqual(self.synced,[date.fromisoformat(old)])


class HistoricalRestaurantTests(TestCase):
    def test_historical_search_result_log_date(self):
        import test_private_web_restaurant as f
        for name in ("token","form"):
            setattr(self,name,getattr(f.RestaurantTests,name).__get__(self))
        f.RestaurantTests.setUp(self)
        old="2026-11-03"
        page=self.client.get(f"/restaurant?day={old}&meal=dinner")
        result=self.client.post("/restaurant/online",data=self.form(page,"/restaurant/online")|
            {"query":"Test Cafe","day":old,"meal":"dinner"})
        self.assertEqual(result.status_code,200)
        link=re.search(rb'href="(/restaurant/log/[^"]+)"',result.data)[1].decode()
        page=self.client.get(link)
        self.assertRegex(page.data,rb'name="day"[^>]*value="2026-11-03"')
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),"restaurant":"Test Cafe",
              "quantity":"1","meal":"dinner"}
        self.assertEqual(self.client.post(link,data=data).status_code,400)
        data["day"]=old
        review=self.client.post(link,data=data)
        self.assertEqual(review.status_code,200)
        self.assertEqual(self.client.post(link+"/confirm",data={"csrf":self.token(review,"csrf"),
            "action":self.token(review,"action"),"confirmed":"yes"}).status_code,303)
        self.assertEqual(ledger.get_daily_totals(old)["calories"],300)
        self.assertEqual(self.synced,[date.fromisoformat(old)])
