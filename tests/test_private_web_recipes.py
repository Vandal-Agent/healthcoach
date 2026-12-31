from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from html import unescape
from unittest import TestCase
from unittest.mock import patch
from werkzeug.security import generate_password_hash

import private_web
from food import database, finder, ledger, library, pantry, goals, recipes

DAY=date(2026,12,24)

class WebRecipeTests(TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        root=Path(stack.enter_context(TemporaryDirectory()))
        for module in (database,finder,ledger,library,pantry,goals,recipes):
            stack.enter_context(patch.object(module,"DATABASE_PATH",root/"food.db"))
        database.initialize_database(root/"food.db")
        self.apple=self.food("Test apple",100,2)
        self.cheese=self.food("Test cheese",80,8)
        self.synced=[]
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test"),
            today=lambda:DAY,metrics=lambda d:{},sync=self.synced.append,secure=False)
        self.app.testing=True
        self.client=self.app.test_client()
    def food(self,name,calories,protein):
        return library.add_food_with_nutrition(canonical_name=name,serving_description="1 item (100g)",
            serving_amount=100,serving_unit="g",verification_status="verified",verification_source="user_package_label",
            calories=calories,protein_g=protein,carbohydrates_g=5,fat_g=2,fiber_g=0,sugar_g=0,sodium_mg=10)["food"]["food_id"]
    def token(self,page,name):
        return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',page.data)[1].decode()
    def login(self):
        page=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(page,"csrf"),"password":"test"})
    def form(self,path,**overrides):
        page=self.client.get(path)
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),
              "name":"Test plate","meal_type":"lunch","yield_servings":"2","summary":"A snack",
              "steps":"Mix then serve","ingredient_id":[str(self.apple),str(self.cheese)],"amount":["2 servings","100 g"]}
        data.update(overrides)
        return data
    def confirm_recipe(self, review, path, data, **extra):
        # Submit the actual rendered review form's hidden fields, not merely
        # the initial editor form (which can have unused ingredient rows).
        body=review.data.decode()
        form=re.search(r'<form method="post" action="'+re.escape(path)+r'">(.*?)</form>',body,re.S)[1]
        fields={}
        for key,value in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)">',form):
            value=unescape(value)
            if key in ("ingredient_id","amount"):
                fields.setdefault(key,[]).append(value)
            else:
                fields[key]=value
        fields["steps"]=unescape(re.search(r'<textarea hidden name="steps">(.*?)</textarea>',form,re.S)[1])
        return self.client.post(path,data={**fields,**extra})
    def make_recipe(self):
        self.login()
        data=self.form("/recipes/new")
        review=self.client.post("/recipes/new",data=data)
        self.assertEqual(review.status_code,200)
        self.assertIn(b"140",review.data)
        self.assertEqual(recipes.list_saved_recipes(),[])
        self.assertEqual(self.confirm_recipe(review,"/recipes/new/confirm",data).status_code,303)
        return recipes.list_saved_recipes()[0]

    def test_browse_create_confirm_replay_and_no_log(self):
        self.assertEqual(self.client.get("/recipes").status_code,302)
        saved=self.make_recipe()
        self.assertEqual(saved["calories"],140)
        self.assertEqual(saved["yield_servings"],2)
        self.assertEqual(len(recipes.list_saved_recipe_ingredients(saved["saved_recipe_id"])),2)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.synced,[])
        self.assertIn(b"Test plate", self.client.get("/recipes").data)
        self.assertIn(b"Test apple",self.client.get("/recipes/"+str(saved["saved_recipe_id"])).data)

    def test_recipe_save_favorites_additive_preserving_custom_portions(self):
        self.login()
        data=self.form("/recipes/new")
        review=self.client.post("/recipes/new",data=data)
        for meal in ("breakfast","lunch","dinner","afternoon snack"):
            self.assertIn(f'name="favorite_meals" value="{meal}"'.encode(),review.data)
        self.assertNotRegex(review.data,rb'name="favorite_meals"[^>]*checked')
        invalid=self.confirm_recipe(review,"/recipes/new/confirm",data,favorite_meals=["invalid"])
        self.assertEqual(invalid.status_code,400)
        self.assertEqual(recipes.list_saved_recipes(),[])
        self.assertEqual(self.confirm_recipe(review,"/recipes/new/confirm",data,
                            favorite_meals=["breakfast","lunch"]).status_code,303)
        saved=recipes.list_saved_recipes()[0]
        fid=saved["food_id"]
        self.assertEqual({(f["food_id"],f["meal_category"],f["quantity"]) for f in ledger.list_food_favorites()},
                         {(fid,"breakfast",1),(fid,"lunch",1)})
        # Legacy snack and a custom-portion existing dinner must remain unchanged.
        ledger.save_food_favorite(food_id=fid,quantity=2,meal_category="school snack")
        ledger.save_food_favorite(food_id=fid,quantity=3,meal_category="dinner")
        path=f"/recipes/{saved['saved_recipe_id']}/edit"
        review=self.client.post(path,data=self.form(path,yield_servings="4"))
        self.assertEqual(self.confirm_recipe(review,path+"/confirm",data,
                           favorite_meals=["dinner","afternoon snack"]).status_code,303)
        favorites=ledger.list_food_favorites()
        self.assertEqual(len(favorites),4)
        self.assertEqual({(f["meal_category"],f["quantity"]) for f in favorites},
                         {("breakfast",1),("lunch",1),("school snack",2),("dinner",3)})
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.synced,[])

    def test_change_recipe_preserves_original_logged_nutrition(self):
        saved=self.make_recipe();rid=saved["saved_recipe_id"]
        log=ledger.add_food_entry(entry_date=DAY,meal_category="lunch",food_id=saved["food_id"],quantity=1,logging_source="recipe")
        data=self.form(f"/recipes/{rid}/edit",yield_servings="4")
        review=self.client.post(f"/recipes/{rid}/edit",data=data)
        self.assertIn(b"70",review.data)
        self.assertEqual(self.confirm_recipe(review,f"/recipes/{rid}/edit/confirm",data).status_code,303)
        self.assertEqual(recipes.get_saved_recipe(rid)["calories"],70)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY)[0]["calories"],140)
        self.assertEqual(len(ledger.list_food_entries(entry_date=DAY)),1)

    def test_stale_ingredient_rejects_confirm(self):
        self.login()
        data=self.form("/recipes/new")
        review=self.client.post("/recipes/new",data=data)
        library.add_user_nutrition_version(food_id=self.apple,verification_status="verified",
            verification_source="user_package_label",calories=150,protein_g=2,carbohydrates_g=5,
            fat_g=2,fiber_g=0,sugar_g=0,sodium_mg=10)
        self.assertEqual(self.confirm_recipe(review,"/recipes/new/confirm",data).status_code,409)
        self.assertEqual(recipes.list_saved_recipes(),[])

    def test_bad_amount_and_missing_csrf_do_not_write(self):
        self.login()
        self.assertEqual(self.client.post("/recipes/new",data=self.form("/recipes/new",csrf="wrong")).status_code,400)
        self.assertEqual(self.client.post("/recipes/new",data=self.form("/recipes/new",amount=["nan","1 serving"])).status_code,400)
        self.assertEqual(recipes.list_saved_recipes(),[])

    def test_log_confirm_exact_day_quantity_and_replay(self):
        saved=self.make_recipe();rid=saved["saved_recipe_id"]
        path=f"/recipes/{rid}/log"
        page=self.client.get(path)
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),"day":"2026-12-23","meal":"dinner","quantity":"1.5"}
        review=self.client.post(path,data=data)
        self.assertIn(b"210",review.data)
        self.assertEqual(ledger.list_food_entries(entry_date="2026-12-23"),[])
        data.update(csrf=self.token(review,"csrf"),action=self.token(review,"action"))
        self.assertEqual(self.client.post(path+"/confirm",data=data).status_code,303)
        self.assertEqual(self.client.post(path+"/confirm",data=data).status_code,409)
        self.assertEqual(ledger.get_daily_totals("2026-12-23")["calories"],210)
        self.assertEqual(self.synced,[date(2026,12,23)])

    def test_remove_recipe_only_preserves_log(self):
        saved=self.make_recipe();rid=saved["saved_recipe_id"]
        ledger.add_food_entry(entry_date=DAY,meal_category="lunch",food_id=saved["food_id"],quantity=1,logging_source="recipe")
        page=self.client.get(f"/recipes/{rid}/remove")
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action")}
        self.assertEqual(self.client.post(f"/recipes/{rid}/remove",data=data).status_code,400)
        data["confirm"]="yes"
        self.assertEqual(self.client.post(f"/recipes/{rid}/remove",data=data).status_code,303)
        self.assertIsNone(recipes.get_saved_recipe(rid))
        self.assertEqual(ledger.get_daily_totals(DAY)["calories"],140)

    def test_legacy_recipe_readable_but_not_recalculated(self):
        legacy=recipes.save_pantry_meal_idea({"name":"Legacy recipe","ingredients":[{"name":"Apple","amount":"1","source":"pantry"}],
            "preparation_steps":["Serve"],"calories":100},meal_type="lunch")["recipe"]
        self.login()
        rid=legacy["saved_recipe_id"]
        page=self.client.get(f"/recipes/{rid}")
        self.assertIn(b"Older recipe",page.data)
        self.assertEqual(self.client.get(f"/recipes/{rid}/edit").status_code,409)
        self.assertEqual(self.client.get(f"/recipes/{rid}/log").status_code,200)

    def test_tampered_confirmation_and_replay_never_create_duplicate(self):
        self.login()
        data=self.form("/recipes/new")
        review=self.client.post("/recipes/new",data=data)
        tampered={**data,"csrf":self.token(review,"csrf"),"action":self.token(review,"action"),
                  "yield_servings":"4"}
        self.assertEqual(self.client.post("/recipes/new/confirm",data=tampered).status_code,409)
        self.assertEqual(recipes.list_saved_recipes(),[])
        data=self.form("/recipes/new")
        review=self.client.post("/recipes/new",data=data)
        self.assertEqual(self.confirm_recipe(review,"/recipes/new/confirm",data).status_code,303)
        self.assertEqual(self.confirm_recipe(review,"/recipes/new/confirm",data).status_code,409)
        self.assertEqual(len(recipes.list_saved_recipes()),1)

    def test_stale_recipe_blocks_log_and_edit(self):
        saved=self.make_recipe();rid=saved["saved_recipe_id"]
        path=f"/recipes/{rid}/edit"
        data=self.form(path,yield_servings="4")
        edit_review=self.client.post(path,data=data)
        log_path=f"/recipes/{rid}/log"
        page=self.client.get(log_path)
        log_data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),
                  "day":str(DAY),"meal":"lunch","quantity":"1"}
        log_review=self.client.post(log_path,data=log_data)
        recipes.update_saved_recipe(rid,summary="Changed by Telegram")
        self.assertEqual(self.confirm_recipe(edit_review,path+"/confirm",data).status_code,409)
        log_data.update(csrf=self.token(log_review,"csrf"),action=self.token(log_review,"action"))
        self.assertEqual(self.client.post(log_path+"/confirm",data=log_data).status_code,409)
        self.assertEqual(recipes.get_saved_recipe(rid)["calories"],140)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_changed_ingredient_version_visible_and_recalculated(self):
        saved=self.make_recipe();rid=saved["saved_recipe_id"]
        library.add_user_nutrition_version(food_id=self.apple,verification_status="verified",
            verification_source="user_package_label",calories=150,protein_g=2,carbohydrates_g=5,
            fat_g=2,fiber_g=0,sugar_g=0,sodium_mg=10)
        page=self.client.get(f"/recipes/{rid}/edit")
        self.assertIn(b"saved nutrition changed",page.data)
        data=self.form(f"/recipes/{rid}/edit")
        review=self.client.post(f"/recipes/{rid}/edit",data=data)
        self.assertIn(b"190",review.data)
        self.assertIn(b"saved serving",review.data)
        self.assertEqual(self.confirm_recipe(review,f"/recipes/{rid}/edit/confirm",data).status_code,303)
        self.assertEqual(recipes.get_saved_recipe(rid)["calories"],190)
