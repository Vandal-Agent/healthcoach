from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from unittest import TestCase
from unittest.mock import patch
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals, recipes, resolver
from food.health_check import build_food_library_health_check
import private_web

DAY=date(2026,12,24)
PAST=date(2026,12,20)

class QuickCalorieTests(TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        temp=Path(stack.enter_context(TemporaryDirectory()))
        for mod in (database,finder,ledger,library,pantry,goals,recipes,resolver):
            stack.enter_context(patch.object(mod,"DATABASE_PATH",temp/"food.db"))
        database.initialize_database(temp/"food.db")
        self.synced=[]
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test"),
            today=lambda:DAY,metrics=lambda d:{},sync=self.synced.append,secure=False)
        self.app.testing=True
        self.client=self.app.test_client()
    def token(self,page,key):
        return re.search(rb'name="'+key.encode()+rb'" value="([^"]+)"',page.data)[1].decode()
    def login(self):
        page=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(page,"csrf"),"password":"test"})
    def review(self,protein="",calories="125",name="Roadside snack",day=PAST,meal="afternoon snack"):
        page=self.client.get("/quick-calorie",query_string={"day":str(day),"meal":meal})
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),"day":str(day),"meal":meal,
              "name":name,"calories":calories,"protein":protein}
        return self.client.post("/quick-calorie",data=data),data
    def confirm(self,page,data):
        return self.client.post("/quick-calorie/confirm",data={**data,"csrf":self.token(page,"csrf"),"action":self.token(page,"action")})
    def test_auth_review_exact_date_replay_unknown_and_no_pollution(self):
        self.assertEqual(self.client.get("/quick-calorie").status_code,302)
        self.login()
        page,data=self.review()
        self.assertIn(b"125",page.data)
        self.assertEqual(ledger.list_food_entries(entry_date=PAST),[])
        self.assertEqual(self.confirm(page,data).status_code,303)
        self.assertEqual(self.confirm(page,data).status_code,409)
        rows=ledger.list_food_entries(entry_date=PAST)
        self.assertEqual(len(rows),1);r=rows[0]
        self.assertEqual((r["canonical_name"],r["calories"],r["meal_category"]),("Roadside snack",125,"afternoon snack"))
        self.assertIsNone(r["protein_g"])
        self.assertIsNone(r["fiber_g"])
        self.assertEqual(self.synced,[PAST])
        self.assertEqual(finder.list_food_locations(),[])
        self.assertEqual(ledger.recent_food_ids(entry_date=PAST,meal_category="afternoon snack"),[])
        self.assertEqual(library.list_user_saved_foods(),[])
        self.assertEqual(library.list_nutrition_ready_foods(),[])
        self.assertEqual(resolver.find_saved_item_suggestions("Roadside snack"),[])
        with self.assertRaises(ValueError):
            ledger.save_food_favorite_from_entry(r["food_entry_id"])
        self.assertEqual(pantry.list_pantry_items(),[])
        self.assertIn(b"Roadside snack", self.client.get("/nutrition?day=2026-12-20").data)
        self.assertIn(b"Roadside snack", self.client.get("/?day=2026-12-20").data)
    def test_zero_explicit_protein_calories_and_tamper(self):
        self.login()
        page,data=self.review(protein="0",calories="0",name="Zero drink")
        tampered={**data,"calories":"99"}
        self.assertEqual(self.confirm(page,tampered).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=PAST),[])
        page,data=self.review(protein="0",calories="0",name="Zero drink")
        self.assertEqual(self.confirm(page,data).status_code,303)
        r=ledger.list_food_entries(entry_date=PAST)[0]
        self.assertEqual(r["calories"],0)
        self.assertEqual(r["protein_g"],0)
        self.assertIn(b"0 g",self.client.get("/nutrition?day=2026-12-20").data)
    def test_copy_edit_delete_and_distinct_labels(self):
        self.login()
        for name,cals in (("Snack one","100"),("Snack two","200")):
            page,data=self.review(name=name,calories=cals)
            self.assertEqual(self.confirm(page,data).status_code,303)
        originals=ledger.list_food_entries(entry_date=PAST)
        copied=ledger.copy_food_entries_to_date(source_date=PAST,target_date=DAY,logging_source="manual")
        self.assertEqual([r["canonical_name"] for r in copied],["Snack one","Snack two"])
        ledger.update_food_entry(copied[0]["food_entry_id"],quantity=2)
        rows=ledger.list_food_entries(entry_date=DAY)
        self.assertEqual((rows[0]["canonical_name"],rows[0]["calories"]),("Snack one",200))
        self.assertEqual(ledger.list_food_entries(entry_date=PAST)[0]["calories"],100)
        ledger.delete_food_entry(rows[0]["food_entry_id"])
        self.assertEqual(len(ledger.list_food_entries(entry_date=DAY)),1)
        self.assertEqual(len(ledger.list_food_entries(entry_date=PAST)),2)
    def test_invalid_inputs_never_write(self):
        self.login()
        for data in ({"calories":"nan"},{"protein":"-1"},{"name":""}):
            page,_=self.review(**data)
            self.assertEqual(page.status_code,400)
        self.assertEqual(ledger.list_food_entries(entry_date=PAST),[])

    def test_transaction_rolls_back_anchor_version_and_entry(self):
        from sqlite3 import IntegrityError
        with database.get_connection(database.DATABASE_PATH) as db:
            db.execute("CREATE TRIGGER reject_quick_entry BEFORE INSERT ON food_entries BEGIN SELECT RAISE(ABORT, 'test'); END")
            db.commit()
        with self.assertRaises(IntegrityError):
            ledger.add_quick_calorie_entry(entry_date=PAST,meal_category="dinner",name="Test",calories=100)
        with database.get_connection(database.DATABASE_PATH) as db:
            for table in ("foods","nutrition_versions","food_entries"):
                self.assertEqual(db.execute("SELECT COUNT(*) FROM "+table).fetchone()[0],0)

    def test_anchor_hidden_from_lookup_and_pantry_direct(self):
        self.login()
        page,data=self.review()
        self.assertEqual(self.confirm(page,data).status_code,303)
        row=ledger.list_food_entries(entry_date=PAST)[0]
        anchor=library.get_food(row["food_id"])
        self.assertIsNone(anchor["active_nutrition_version_id"])
        self.assertIsNone(library.find_food(canonical_name=anchor["canonical_name"],
                                          serving_description=anchor["serving_description"]))
        self.assertIsNone(resolver.find_by_search_key(anchor["search_key"]))
        with self.assertRaises(ValueError):
            pantry.add_pantry_item(display_name="Not allowed",food_id=row["food_id"])
        self.assertEqual(pantry.list_pantry_items(),[])
        self.assertNotIn("Internal quick calorie diary",str(build_food_library_health_check()))

    def test_direct_shortcut_can_choose_meal_but_not_tamper_date(self):
        self.login()
        initial=self.client.get("/quick-calorie?day=2026-12-20")
        self.assertIn(b'<select name="meal">',initial.data)
        data={"csrf":self.token(initial,"csrf"),"action":self.token(initial,"action"),
              "day":str(PAST),"meal":"dinner","name":"Meal","calories":"155","protein":""}
        review=self.client.post("/quick-calorie",data=data)
        self.assertEqual(review.status_code,200)
        self.assertIn(b"Dinner",review.data)
        self.assertEqual(self.confirm(review,data).status_code,303)
        self.assertEqual(ledger.list_food_entries(entry_date=PAST)[0]["meal_category"],"dinner")
        fresh=self.client.get("/quick-calorie?day=2026-12-20")
        data.update(csrf=self.token(fresh,"csrf"),action=self.token(fresh,"action"),day=str(DAY))
        self.assertEqual(self.client.post("/quick-calorie",data=data).status_code,409)
