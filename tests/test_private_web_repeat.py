from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import re
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals, recipes
import private_web

DAY=date(2026,12,24)
YESTERDAY=date(2026,12,23)
BEFORE=date(2026,12,22)

class WebRepeatTests(TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        root=Path(stack.enter_context(TemporaryDirectory()))
        for module in (database,finder,ledger,library,pantry,goals,recipes):
            stack.enter_context(patch.object(module,"DATABASE_PATH",root/"food.db"))
        database.initialize_database(root/"food.db")
        self.food=self.saved("Turkey sandwich",300,20)
        self.snack=self.saved("Salted pretzels",140,2)
        self.old=ledger.add_food_entry(entry_date=YESTERDAY,meal_category="lunch",food_id=self.food,quantity=2,logging_source="manual")
        ledger.add_food_entry(entry_date=YESTERDAY,meal_category="afternoon snack",food_id=self.snack,quantity=1,logging_source="manual")
        ledger.add_food_entry(entry_date=BEFORE,meal_category="breakfast",food_id=self.snack,quantity=0.5,logging_source="manual")
        pantry.add_pantry_item(display_name="My snack pretzels",food_id=self.snack)
        pantry.add_pantry_item(display_name="Unknown crackers")
        self.synced=[]
        self.current=DAY
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test"),today=lambda:self.current,
            metrics=lambda d:{},sync=self.synced.append,secure=False)
        self.app.testing=True
        self.client=self.app.test_client()
    def saved(self,name,calories,protein):
        return library.add_food_with_nutrition(canonical_name=name,serving_description="1 serving (100 g)",serving_amount=100,
            serving_unit="g",verification_status="verified",verification_source="user_package_label",calories=calories,protein_g=protein)["food"]["food_id"]
    def token(self,page,name):
        return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',page.data)[1].decode()
    def login(self):
        page=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(page,"csrf"),"password":"test"})
    def preview_copy(self,meal="lunch",target=DAY,source=YESTERDAY):
        page=self.client.get("/repeat",query_string={"day":str(target),"source":str(source)})
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),"day":str(target),"source":str(source),"scope":meal}
        return self.client.post("/repeat/review",data=data),data
    def confirm_copy(self,page,data):
        data={**data,"action":self.token(page,"action"),"csrf":self.token(page,"csrf")}
        return self.client.post("/repeat/confirm",data=data)
    def typed(self,query,day=DAY,meal="lunch"):
        page=self.client.get("/typed-food",query_string={"day":str(day),"meal":meal})
        return self.client.post("/typed-food",data={"csrf":self.token(page,"csrf"),"day":str(day),"meal":meal,"query":query})
    def typed_review(self,page,food_id,quantity,day=DAY,meal="lunch"):
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),"food_id":str(food_id),
              "quantity":quantity,"day":str(day),"meal":meal}
        return self.client.post("/typed-food/review",data=data),data
    def typed_confirm(self,page,data):
        data={**data,"csrf":self.token(page,"csrf"),"action":self.token(page,"action")}
        return self.client.post("/typed-food/confirm",data=data)
    def test_auth_and_copy_exact_frozen_snapshot(self):
        self.assertEqual(self.client.get("/repeat").status_code,302)
        self.login()
        library.add_user_nutrition_version(food_id=self.food,verification_status="verified",
            verification_source="user_package_label",calories=350,protein_g=22,
            carbohydrates_g=None,fat_g=None,fiber_g=None,sugar_g=None,sodium_mg=None)
        review,data=self.preview_copy()
        self.assertEqual(review.status_code,200)
        self.assertIn(b"600",review.data)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.confirm_copy(review,data).status_code,303)
        row=ledger.list_food_entries(entry_date=DAY)[0]
        self.assertEqual((row["calories"],row["quantity"],row["nutrition_version_id"]),(600,2,self.old["nutrition_version_id"]))
        self.assertEqual(row["logging_source"],"manual")
        self.assertEqual(self.synced,[DAY])
        self.assertEqual(self.confirm_copy(review,data).status_code,409)
    def test_copy_entire_day_and_overlapping_meal_blocks_all(self):
        self.login()
        ledger.add_food_entry(entry_date=DAY,meal_category="lunch",food_id=self.food,quantity=1,logging_source="manual")
        review,_=self.preview_copy("all")
        self.assertEqual(review.status_code,409)
        self.assertEqual(len(ledger.list_food_entries(entry_date=DAY)),1)
        review,data=self.preview_copy("afternoon snack")
        self.assertEqual(review.status_code,200)
        self.assertEqual(self.confirm_copy(review,data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(DAY)["calories"],440)
    def test_source_changes_and_target_collision_stale(self):
        self.login()
        review,data=self.preview_copy("all")
        ledger.update_food_entry(self.old["food_entry_id"],quantity=1)
        self.assertEqual(self.confirm_copy(review,data).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        review,data=self.preview_copy("all")
        ledger.add_food_entry(entry_date=DAY,meal_category="afternoon snack",food_id=self.snack,quantity=1,logging_source="manual")
        self.assertEqual(self.confirm_copy(review,data).status_code,409)
        self.assertEqual(len(ledger.list_food_entries(entry_date=DAY)),1)
    def test_prior_source_for_yesterday_and_midnight_preserves_explicit_date(self):
        self.login()
        review,data=self.preview_copy("breakfast",target=YESTERDAY,source=BEFORE)
        self.assertEqual(review.status_code,200)
        self.assertEqual(self.confirm_copy(review,data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(YESTERDAY)["calories"],810)
        self.assertEqual(self.client.get("/repeat",query_string={"day":str(DAY),"source":str(DAY)}).status_code,400)
        review,data=self.preview_copy("lunch",target=DAY,source=YESTERDAY)
        self.current=date(2026,12,26)
        # Historical dates are now supported. A previously reviewed exact
        # calendar date must stay that date, never shift to today.
        self.assertEqual(self.confirm_copy(review,data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(DAY)["calories"],600)
        self.assertEqual(ledger.list_food_entries(entry_date=self.current),[])
        self.assertEqual(self.synced,[YESTERDAY,DAY])
    def test_typed_natural_known_food_and_exact_log_confirmation(self):
        self.login()
        page=self.typed("For lunch I ate 2 servings of turkey sandwich.")
        self.assertEqual(page.status_code,200)
        self.assertIn(b"Turkey sandwich",page.data)
        self.assertIn(b'value="2',page.data)
        review,data=self.typed_review(page,self.food,"2")
        self.assertEqual(review.status_code,200)
        self.assertIn(b"600",review.data)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.typed_confirm(review,data).status_code,303)
        self.assertEqual(self.typed_confirm(review,data).status_code,409)
        self.assertEqual(ledger.get_daily_totals(DAY)["calories"],600)
        self.assertEqual(self.synced,[DAY])
    def test_typed_pantry_typo_and_missing_nutrition(self):
        self.login()
        page=self.typed("pretzl")
        self.assertIn(b"Salted pretzels",page.data)
        self.assertIn(b"Pantry",page.data)
        page=self.typed("unknown crackers")
        self.assertIn(b"Unknown crackers",page.data)
        self.assertIn(b"need nutrition",page.data)
        self.assertNotIn(b'name="food_id"',page.data)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
    def test_typed_mass_conversion_and_unrecognized_quantity(self):
        self.login()
        page=self.typed("50 g of salted pretzels")
        self.assertIn(b'value="0.5"',page.data)
        page=self.typed("2 salted pretzels")
        self.assertIn(b"Enter servings",page.data)
        self.assertIn(b'value=""',page.data)
    def test_typed_conflicting_meal_or_unknown_food_not_logged(self):
        self.login()
        self.assertEqual(self.typed("For dinner I had turkey sandwich").status_code,400)
        page=self.typed("totally unknown food")
        self.assertIn(b"No matching",page.data)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
    def test_typed_stale_food_version_and_csrf_rejected(self):
        self.login()
        page=self.typed("turkey sandwich")
        review,data=self.typed_review(page,self.food,"1")
        library.add_user_nutrition_version(food_id=self.food,verification_status="verified",
            verification_source="user_package_label",calories=330,protein_g=22,
            carbohydrates_g=None,fat_g=None,fiber_g=None,sugar_g=None,sodium_mg=None)
        self.assertEqual(self.typed_confirm(review,data).status_code,409)
        page=self.client.get("/repeat")
        self.assertEqual(self.client.post("/repeat/review",data={"csrf":"bad","action":self.token(page,"action"),
            "day":str(DAY),"source":str(YESTERDAY),"scope":"all"}).status_code,400)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_copy_entire_day_success_counts_and_different_meal_untouched(self):
        self.login()
        ledger.add_food_entry(entry_date=DAY,meal_category="breakfast",food_id=self.snack,quantity=0.5,logging_source="manual")
        review,data=self.preview_copy("all")
        self.assertIn(b"740",review.data)
        self.assertEqual(self.confirm_copy(review,data).status_code,303)
        entries=ledger.list_food_entries(entry_date=DAY)
        self.assertEqual(len(entries),3)
        self.assertEqual(ledger.get_daily_totals(DAY)["calories"],810)
        self.assertEqual(self.synced,[DAY])

    def test_tampered_quantity_and_date_context_rejected(self):
        self.login()
        page=self.typed("Yesterday I had turkey sandwich")
        self.assertEqual(page.status_code,400)
        page=self.typed("I ate turkey sandwich yesterday",day=YESTERDAY)
        self.assertEqual(page.status_code,200)
        review,data=self.typed_review(page,self.food,"1",day=YESTERDAY)
        self.assertEqual(review.status_code,200)
        self.assertEqual(self.typed_confirm(review,{**data,"quantity":"2"}).status_code,409)
        self.assertEqual(ledger.get_daily_totals(YESTERDAY)["calories"],740)
        self.assertEqual(self.synced,[])

    def test_decimal_with_leading_point_not_misread(self):
        self.login()
        page=self.typed("I ate .5 servings of turkey sandwich")
        self.assertIn(b'value="0.5"',page.data)
        page=self.typed(".5 servings of turkey sandwich")
        self.assertIn(b'value="0.5"',page.data)
        review,data=self.typed_review(page,self.food,"0.5")
        self.assertIn(b"150",review.data)
        self.assertEqual(self.typed_confirm(review,data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(DAY)["calories"],150)
