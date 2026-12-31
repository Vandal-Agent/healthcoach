from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from unittest import TestCase
from unittest.mock import patch
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals, recipes, resolver
from private_web import create_app
from private_web_online_food import register_online_food_routes
DAY=date(2026,12,24)
PAST=date(2026,12,20)

class OnlineTests(TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        temp=Path(stack.enter_context(TemporaryDirectory()))
        for mod in (database,finder,ledger,library,pantry,goals,recipes,resolver):
            stack.enter_context(patch.object(mod,"DATABASE_PATH",temp/"food.db"))
        database.initialize_database(temp/"food.db")
        self.synced=[]
        self.app=create_app(secret="a"*64,password_hash=generate_password_hash("test"),
            today=lambda:DAY,metrics=lambda d:{},sync=self.synced.append,secure=False)
        self.app.testing=True
        self.client=self.app.test_client()
        self.search=stack.enter_context(patch("food.usda_provider.search_foods", return_value=[
            {"fdcId":123,"description":"Pear, raw","dataType":"Foundation"}]))
        self.detail=stack.enter_context(patch("food.usda_provider.get_food_record", return_value={
            "fdcId":123,"description":"Pear, raw","dataType":"Foundation",
            "foodNutrients":[{"nutrient":{"name":"Energy","unitName":"kcal"},"amount":57},
                {"nutrient":{"name":"Protein","unitName":"g"},"amount":0}]}))
        stack.enter_context(patch.dict("os.environ",{"USDA_FDC_API_KEY":"fake"}))
    def token(self,page,key):
        return re.search(rb'name="'+key.encode()+rb'" value="([^"]+)"',page.data)[1].decode()
    def login(self):
        page=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(page,"csrf"),"password":"test"})
    def submit(self,path,page,**data):
        return self.client.post(path,data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),**data})
    def select(self):
        page=self.client.get("/online-food",query_string={"day":str(PAST),"meal":"lunch","query":"pear"})
        self.search.assert_not_called()
        result=self.submit("/online-food/search",page,day=str(PAST),meal="lunch",query="pear")
        self.assertIn(b"Pear, raw",result.data)
        self.assertEqual(finder.list_food_locations(),[])
        self.search.assert_called_once()
        selected=self.submit("/online-food/select",result,key=self.token(result,"key"))
        self.assertIn(b"100 g",selected.data)
        return selected
    def test_review_and_log(self):
        self.assertEqual(self.client.get("/online-food").status_code,302)
        self.login()
        selected=self.select()
        review=self.submit("/online-food/review", selected,key=self.token(selected,"key"),quantity=".5")
        self.assertIn(b"28.5",review.data)
        self.assertEqual(finder.list_food_locations(),[])
        data={"key":self.token(review,"key"),"confirmed":"yes"}
        self.assertEqual(self.submit("/online-food/confirm",review,**data).status_code,303)
        self.assertEqual(self.submit("/online-food/confirm",review,**data).status_code,409)
        r=ledger.list_food_entries(entry_date=PAST)[0]
        self.assertEqual((r["canonical_name"],r["calories"],r["protein_g"],r["meal_category"]),("Pear, raw",28.5,0,"lunch"))
        self.assertIsNone(r["fiber_g"])
        self.assertEqual(self.synced,[PAST])
    def test_online_food_save_adds_selected_favorites_without_extra_diary_entries(self):
        self.login()
        selected=self.select()
        review=self.submit("/online-food/review",selected,key=self.token(selected,"key"),quantity=".5")
        self.assertIn(b'name="favorite_meals" value="dinner"',review.data)
        data={"key":self.token(review,"key"),"confirmed":"yes",
              "favorite_meals":["dinner","afternoon snack"]}
        self.assertEqual(self.submit("/online-food/confirm",review,**data).status_code,303)
        self.assertEqual(self.submit("/online-food/confirm",review,**data).status_code,409)
        rows=ledger.list_food_entries(entry_date=PAST)
        self.assertEqual(len(rows),1)
        self.assertEqual({(f["food_id"],f["meal_category"],f["quantity"]) for f in ledger.list_food_favorites()},
                         {(rows[0]["food_id"],"dinner",1),(rows[0]["food_id"],"afternoon snack",1)})
        self.assertEqual(self.synced,[PAST])

    def test_no_search_on_get_or_bad_csrf(self):
        self.login()
        page=self.client.get("/online-food")
        self.assertEqual(page.status_code,200)
        self.assertEqual(self.client.post("/online-food/search",data={"csrf":"bad","query":"pear"}).status_code,400)
        self.search.assert_not_called()
    def test_off_explicit_name_search_unverified(self):
        self.login()
        page=self.client.get("/online-food",query_string={"day":str(PAST),"meal":"lunch"})
        with patch("food.online_lookup.requests.get") as get:
            get.return_value.json.return_value={"products":[{"code":"036000291452","product_name":"Trail Mix","brands":"Example"}]}
            result=self.submit("/online-food/search",page,day=str(PAST),meal="lunch",query="trail mix",provider="off")
        self.assertIn(b"Trail Mix",result.data)
        self.search.assert_not_called()
        found={"found":True,"food":{"canonical_name":"Trail Mix","brand":"Example","serving_description":"30 g","serving_amount":1,"serving_unit":"serving"},"nutrition":{"calories":160,"protein_g":None}}
        with patch("food.barcode_provider.lookup_open_food_facts_barcode_nutrition",return_value=found):
            selected=self.submit("/online-food/select",result,key=self.token(result,"key"))
        review=self.submit("/online-food/review",selected,key=self.token(selected,"key"),quantity="2")
        self.assertIn(b"320",review.data)
        self.assertIn(b"compare",review.data.lower())
        self.assertEqual(self.submit("/online-food/confirm",review,key=self.token(review,"key"),confirmed="yes",label_checked="yes").status_code,303)
        row=ledger.list_food_entries(entry_date=PAST)[0]
        self.assertEqual(row["calories"],320)
        version=library.get_active_nutrition(row["food_id"])
        self.assertEqual(version["verification_status"],"unverified")
        self.assertEqual(version["source_item_id"],"036000291452")
        self.assertIsNone(row["protein_g"])
    def test_exact_identity_and_expired_token(self):
        self.login()
        selected=self.select()
        review=self.submit("/online-food/review",selected,key=self.token(selected,"key"),quantity="1")
        self.assertEqual(self.submit("/online-food/confirm",review,key="tampered",confirmed="yes").status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=PAST),[])
    def test_nonmatching_detail_not_loggable(self):
        self.login()
        page=self.client.get("/online-food")
        result=self.submit("/online-food/search",page,day=str(DAY),meal="breakfast",query="pear")
        self.detail.return_value["description"]="Different food"
        self.assertEqual(self.submit("/online-food/select",result,key=self.token(result,"key")).status_code,409)
        self.assertEqual(finder.list_food_locations(),[])
    def test_rate_limit(self):
        self.login()
        page=self.client.get("/online-food")
        self.submit("/online-food/search",page,day=str(DAY),meal="breakfast",query="pear")
        page=self.client.get("/online-food")
        self.assertEqual(self.submit("/online-food/search",page,day=str(DAY),meal="breakfast",query="pear").status_code,429)
        self.search.assert_called_once()
    def test_missing_day_and_provider_error_safe(self):
        self.login()
        page=self.client.get("/online-food")
        self.assertEqual(self.submit("/online-food/search",page,meal="lunch",query="pear").status_code,400)
        self.search.assert_not_called()
        self.search.side_effect=RuntimeError("secret-key")
        page=self.client.get("/online-food")
        result=self.submit("/online-food/search",page,day=str(DAY),meal="breakfast",query="pear",provider="usda")
        self.assertEqual(result.status_code,200)
        self.assertNotIn(b"secret-key",result.data)
        self.assertIn(b"unavailable",result.data)
    def test_stale_collision_no_write(self):
        self.login()
        selected=self.select()
        review=self.submit("/online-food/review",selected,key=self.token(selected,"key"),quantity="1")
        library.add_food_with_nutrition(canonical_name="Pear, raw", serving_description="100 g (USDA reference)",serving_amount=100,serving_unit="g",verification_status="verified",verification_source="user_entered",calories=75)
        self.assertEqual(self.submit("/online-food/confirm",review,key=self.token(review,"key"),confirmed="yes").status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=PAST),[])
        self.assertEqual(len(finder.list_food_locations()),1)

    def test_source_identity_prevents_duplicate_after_local_rename(self):
        self.login()
        library.add_food_with_nutrition(canonical_name="Renamed saved pear",
            serving_description="100 g (USDA reference)",serving_amount=100,
            serving_unit="g",verification_status="verified",
            verification_source="fdc.nal.usda.gov",source_item_id="fdc-123",calories=57)
        page=self.client.get("/online-food")
        result=self.submit("/online-food/search",page,day=str(DAY),meal="breakfast",query="pear")
        selected=self.submit("/online-food/select",result,key=self.token(result,"key"))
        self.assertEqual(selected.status_code,409)
        self.assertIn(b"already saved under a different name",selected.data)
        self.assertEqual(len(finder.list_food_locations()),1)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
