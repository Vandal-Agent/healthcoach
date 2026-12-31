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


class WebLibraryTests(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        root=Path(stack.enter_context(TemporaryDirectory()))
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",root/"food.db"))
        database.initialize_database(root/"food.db")
        self.food=self.create_food("Test crackers")
        self.other=self.create_food("Test milk")
        self.official=self.create_food("Official apple","usda")
        self.day=date(2026,12,24)
        self.entry=ledger.add_food_entry(entry_date=self.day,meal_category="breakfast",
                                         food_id=self.food,quantity=1,logging_source="manual")
        self.item=pantry.add_pantry_item(display_name="Blue box",food_id=self.food)["pantry_item_id"]
        self.unlinked=pantry.add_pantry_item(display_name="Loose tea")["pantry_item_id"]
        self.sync=[]
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("password"),
            today=lambda:self.day,metrics=lambda day:{},sync=self.sync.append,secure=False)
        self.app.testing=True
        self.client=self.app.test_client()

    def create_food(self,name,source="user_entered"):
        return library.add_food_with_nutrition(canonical_name=name,serving_description="1 serving",
            serving_amount=1,serving_unit="serving",verification_status="verified",
            verification_source=source,calories=100,protein_g=5)["food"]["food_id"]

    @staticmethod
    def token(html,name):
        return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',html)[1].decode()

    def login(self,client=None):
        client=client or self.client
        response=client.get("/login")
        client.post("/login",data={"csrf":self.token(response.data,"csrf"),"password":"password"})

    def form(self,path,operation=None):
        response=self.client.get(path)
        self.assertEqual(response.status_code,200)
        html=response.data
        if operation:
            html=re.search(rb'<form[^>]+data-operation="'+operation.encode()+rb'"[^>]*>.*?</form>',html,re.S)[0]
        return {"csrf":self.token(html,"csrf"),"action":self.token(html,"action"),
                **({"operation":operation} if operation else {})}

    def saved(self,food_id=None):
        return library.get_food(food_id or self.food)

    def food_path(self,food_id=None):
        return f"/library/food/{food_id or self.food}"

    def pantry_path(self,item_id=None):
        return f"/library/pantry/{item_id or self.item}"

    def pantry_item(self,item_id=None):
        return next(p for p in pantry.list_pantry_items() if p["pantry_item_id"]==(item_id or self.item))

    def test_auth_and_browse_real_pantry(self):
        self.assertEqual(self.client.get("/library/food/add").status_code,302)
        self.login()
        response=self.client.get("/library?kind=pantry")
        self.assertIn(b"Blue box",response.data)
        self.assertIn(b"Loose tea",response.data)
        self.assertIn(b"Add Pantry item",response.data)
        response=self.client.post("/library",data={"kind":"pantry","csrf":self.token(response.data,"csrf"),"query":"tea"})
        self.assertIn(b"Loose tea",response.data)
        self.assertNotIn(b"Blue box",response.data)
        self.assertIn(b"Add food",self.client.get("/library").data)

    def test_create_and_duplicate(self):
        self.login();path="/library/food/add"
        data=self.form(path)
        data.update(name="Homemade meal",serving="1 bowl",calories="220",protein_g="15",verification="estimated")
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        food=library.find_food(canonical_name="Homemade meal",serving_description="1 bowl")
        self.assertEqual(food["verification_status"],"estimated")
        self.assertEqual(library.get_active_nutrition(food["food_id"])["calories"],220)
        data.update(self.form(path));data["calories"]="300"
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assertEqual(library.get_active_nutrition(food["food_id"])["calories"],220)

    def test_add_food_can_select_any_meal_favorites_without_logging(self):
        self.login();path="/library/food/add"
        page=self.client.get(path)
        for meal in ("breakfast","lunch","dinner","afternoon snack"):
            self.assertIn(f'name="favorite_meals" value="{meal}"'.encode(),page.data)
        self.assertNotRegex(page.data,rb'name="favorite_meals"[^>]*checked')
        data=self.form(path)
        data.update(name="New favorite",serving="1 bowl",calories="220",
                    verification="label",favorite_meals=["breakfast","dinner","afternoon snack","dinner"])
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        food=library.find_food(canonical_name="New favorite",serving_description="1 bowl")
        favorites=ledger.list_food_favorites()
        self.assertEqual({(f["food_id"],f["meal_category"],f["quantity"]) for f in favorites},
            {(food["food_id"],m,1) for m in ("breakfast","dinner","afternoon snack")})
        self.assertEqual(len(favorites),3)
        self.assertIn(b"New favorite",self.client.get("/add?meal=afternoon+snack").data)
        self.assertNotIn(b"New favorite",self.client.get("/add?meal=lunch").data)
        self.assertEqual(len(ledger.list_food_entries(entry_date=self.day)),1)
        self.assertEqual(self.sync,[])

    def test_invalid_meal_selection_does_not_save_food(self):
        self.login();path="/library/food/add"
        data=self.form(path)
        data.update(name="Invalid favorite",serving="1 bowl",calories="220",
                    verification="label",favorite_meals=["breakfast","unknown"])
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        self.assertIsNone(library.find_food(canonical_name="Invalid favorite",serving_description="1 bowl"))
        self.assertEqual(ledger.list_food_favorites(),[])

    def test_rename_and_versioned_nutrition_preserve_old_entry(self):
        self.login();path=self.food_path()
        rename=self.form(path,"rename")
        rename["name"]="Better crackers"
        self.assertEqual(self.client.post(path,data=rename).status_code,303)
        self.assertEqual(self.saved()["canonical_name"],"Better crackers")
        data=self.form(path,"nutrition")
        data.update(serving="1 box",calories="160",protein_g="3",verification="label")
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        active=library.get_active_nutrition(self.food)
        self.assertEqual(active["version_number"],2)
        self.assertEqual(active["calories"],160)
        entry=ledger.list_food_entries(entry_date=self.day)[0]
        self.assertEqual(entry["nutrition_version_id"],self.entry["nutrition_version_id"])
        self.assertEqual(entry["calories"],100)
        self.assertEqual(self.pantry_item()["food_id"],self.food)
        self.assertEqual(self.sync,[])

    def test_stale_rename_and_external_protection(self):
        self.login();path=self.food_path()
        data=self.form(path,"rename")
        library.update_user_saved_food_identity(food_id=self.food,canonical_name="Changed elsewhere")
        data["name"]="Stale"
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assertEqual(self.saved()["canonical_name"],"Changed elsewhere")
        response=self.client.get(self.food_path(self.official))
        self.assertIn(b"read-only",response.data)
        self.assertNotIn(b'data-operation="nutrition"',response.data)
        data=self.form(self.food_path(),"rename")
        data["name"]="Cannot edit provider"
        self.assertEqual(self.client.post(self.food_path(self.official),data=data).status_code,403)

    def test_archive_linked_then_unlinked_keeps_history(self):
        self.login();path=self.food_path()
        response=self.client.get(path)
        self.assertIn(b"Pantry",response.data)
        # A dependency may be added after a previously available archive form.
        path2=self.food_path(self.other)
        data=self.form(path2,"archive")
        ledger.save_food_favorite(food_id=self.other,quantity=1,meal_category="breakfast")
        data["confirm"]="yes"
        self.assertEqual(self.client.post(path2,data=data).status_code,409)
        self.assertNotEqual(self.saved(self.other)["verification_source"],"archived_user_food")
        removal=self.form(self.pantry_path(),"remove")
        removal["confirm"]="yes"
        self.assertEqual(self.client.post(self.pantry_path(),data=removal).status_code,303)
        data=self.form(path,"archive")
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        data["confirm"]="yes"
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(self.saved()["verification_source"],"archived_user_food")
        self.assertEqual(ledger.list_food_entries(entry_date=self.day)[0]["calories"],100)

    def test_pantry_add_rename_organize_link_remove(self):
        self.login();path="/library/pantry/add"
        data=self.form(path)
        data.update(name="Spice jar",storage_area="pantry_shelf",food_category="baking_spices")
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        new=next(p for p in pantry.list_pantry_items() if p["display_name"]=="Spice jar")
        self.assertIsNone(new["food_id"])
        data.update(self.form(path))
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        ppath=self.pantry_path(new["pantry_item_id"])
        data=self.form(ppath,"rename");data["name"]="Spices"
        self.assertEqual(self.client.post(ppath,data=data).status_code,303)
        data=self.form(ppath,"organize");data.update(storage_area="counter_produce",food_category="other")
        self.assertEqual(self.client.post(ppath,data=data).status_code,303)
        p=self.pantry_item(new["pantry_item_id"])
        self.assertEqual((p["display_name"],p["storage_area"],p["food_category"]),("Spices","counter_produce","other"))
        data=self.form(ppath,"link");data["food_choice"]=f'{self.other}:{self.saved(self.other)["active_nutrition_version_id"]}'
        self.assertEqual(self.client.post(ppath,data=data).status_code,303)
        self.assertEqual(self.pantry_item(new["pantry_item_id"])["food_id"],self.other)
        data=self.form(ppath,"remove");self.assertEqual(self.client.post(ppath,data=data).status_code,400)
        data["confirm"]="yes"
        self.assertEqual(self.client.post(ppath,data=data).status_code,303)
        self.assertIsNotNone(self.saved(self.other))
        self.assertEqual(self.sync,[])

    def test_add_linked_from_food_detail_and_no_overwrite(self):
        self.login();path=f"/library/pantry/add?food_id={self.other}"
        data=self.form(path);data.update(name="Blue box",storage_area="refrigerator",food_category="dairy")
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assertEqual(self.pantry_item()["food_id"],self.food)
        data.update(self.form(path));data["name"]="Milk carton"
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        milk=next(p for p in pantry.list_pantry_items() if p["display_name"]=="Milk carton")
        self.assertEqual((milk["food_id"],milk["storage_area"]),(self.other,"refrigerator"))

    def test_invalid_values_csrf_and_stale_pantry(self):
        self.login()
        path=self.food_path();data=self.form(path,"nutrition")
        data.update(serving="1 serving",calories="nan",verification="estimated")
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        data["calories"]="100";data["csrf"]="invalid"
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        ppath=self.pantry_path();data=self.form(ppath,"organize")
        pantry.rename_pantry_item(self.item,display_name="Changed elsewhere")
        data.update(storage_area="refrigerator",food_category="other")
        self.assertEqual(self.client.post(ppath,data=data).status_code,409)
        self.assertEqual(self.pantry_item()["storage_area"],"unsorted")

    def test_read_only_mode_still_browses(self):
        app=private_web.create_app(secret="b"*64,password_hash=generate_password_hash("password"),
            today=lambda:self.day,metrics=lambda day:{},secure=False)
        client=app.test_client();self.login(client)
        response=client.get("/library?kind=pantry")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"Loose tea",response.data)
        self.assertNotIn(b"Add Pantry item",response.data)
        self.assertEqual(client.get("/library/food/add").status_code,403)
        response=client.get(self.food_path())
        self.assertEqual(response.status_code,200)
        self.assertNotIn(b'data-operation="nutrition"',response.data)

    def test_barcode_link_requires_explicit_unlink_before_replacement(self):
        self.login()
        item=pantry.add_pantry_item(display_name="Scanned package",food_id=self.food,
                                    source="barcode",barcode_text="036000291452")
        path=self.pantry_path(item["pantry_item_id"])
        data=self.form(path,"link")
        data.update(food_choice=f'{self.other}:{self.saved(self.other)["active_nutrition_version_id"]}',confirm="yes")
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assertEqual(self.pantry_item(item["pantry_item_id"])["food_id"],self.food)
        data=self.form(path,"unlink")
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        data["confirm"]="yes"
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        unlinked=self.pantry_item(item["pantry_item_id"])
        self.assertIsNone(unlinked["food_id"])
        self.assertIsNone(unlinked["barcode_text"])
        data=self.form(path,"link")
        data["food_choice"]=f'{self.other}:{self.saved(self.other)["active_nutrition_version_id"]}'
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(self.pantry_item(item["pantry_item_id"])["food_id"],self.other)

    def test_archive_protects_portion_profiles(self):
        self.login();path=self.food_path(self.other)
        data=self.form(path,"archive");data["confirm"]="yes"
        database.save_portion_profile(food_id=self.other,phrase="small glass",estimated_amount=4,estimated_unit="oz")
        response=self.client.post(path,data=data)
        self.assertEqual(response.status_code,409)
        self.assertIn(b"saved portion profiles",response.data)
        self.assertNotEqual(self.saved(self.other)["verification_source"],"archived_user_food")

    def test_confirmed_user_entered_nutrition_remains_verified(self):
        self.login();path=self.food_path()
        response=self.client.get(path)
        self.assertRegex(response.data,rb'<option value="confirmed"\s+selected>')
        data=self.form(path,"nutrition")
        data.update(serving="1 serving",calories="105",protein_g="5",verification="confirmed")
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual((self.saved()["verification_status"],self.saved()["verification_source"]),
                         ("verified","user_entered"))
        self.assertEqual(library.get_active_nutrition(self.food)["calories"],105)
