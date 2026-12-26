from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from html import unescape
from unittest import TestCase
from unittest.mock import patch
from werkzeug.security import generate_password_hash

from food import database, finder, ledger, library, pantry, goals, recipes
import private_web

DAY=date(2026,12,24)

class RecipeImportTests(TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        root=Path(stack.enter_context(TemporaryDirectory()))
        for mod in (database,finder,ledger,library,pantry,goals,recipes):
            stack.enter_context(patch.object(mod,"DATABASE_PATH",root/"food.db"))
        database.initialize_database(root/"food.db")
        self.apple=self.food("Test apple",100)
        self.cheese=self.food("Test cheese",80)
        database.save_food_alias(food_id=self.cheese,alias_text="Cheese")
        self.synced=[]
        self.app=private_web.create_app(secret="a"*64,password_hash=generate_password_hash("test"),
            today=lambda:DAY,metrics=lambda d:{},sync=self.synced.append,secure=False)
        self.app.testing=True;self.client=self.app.test_client()
    def food(self,name,calories):
        return library.add_food_with_nutrition(canonical_name=name,serving_description="100 g",
            serving_amount=100,serving_unit="g",verification_status="verified",verification_source="user_package_label",
            calories=calories,protein_g=2,carbohydrates_g=5,fat_g=2,fiber_g=0,sugar_g=0,sodium_mg=10)["food"]["food_id"]
    def token(self,page,name):
        return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',page.data)[1].decode()
    def login(self):
        page=self.client.get("/login")
        self.client.post("/login",data={"csrf":self.token(page,"csrf"),"password":"test"})
    def submit(self,path,page,**data):
        return self.client.post(path,data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),**data})
    def preview(self,text):
        page=self.client.get("/recipes/import")
        self.assertEqual(page.status_code,200)
        return self.submit("/recipes/import",page,ingredients=text)
    def test_import_auth_and_complete_review_save(self):
        self.assertEqual(self.client.get("/recipes/import").status_code,302)
        self.login()
        original="100 g Test apple\n50 g Cheese\nSalt to taste"
        page=self.preview(original)
        self.assertEqual(page.status_code,200)
        self.assertIn(b"Salt to taste",page.data)
        self.assertIn(b'50 g',page.data)
        self.assertEqual(recipes.list_saved_recipes(),[])
        resolved=self.submit("/recipes/import/resolve",page,ingredients=original,
            ingredient_id=[str(self.apple),str(self.cheese),"omit"],amount=["100 g","50 g",""])
        self.assertEqual(resolved.status_code,200)
        self.assertIn(b"Create recipe",resolved.data)
        self.assertEqual(recipes.list_saved_recipes(),[])
        data={"name":"Imported plate","meal_type":"lunch","yield_servings":"2","summary":"","steps":"Mix",
            "ingredient_id":[str(self.apple),str(self.cheese)],"amount":["100 g","50 g"]}
        review=self.submit("/recipes/new",resolved,**data)
        self.assertEqual(review.status_code,200)
        self.assertIn(b"70",review.data)
        self.assertEqual(recipes.list_saved_recipes(),[])
        self.assertEqual(self.submit("/recipes/new/confirm",review,**data).status_code,303)
        self.assertEqual(self.submit("/recipes/new/confirm",review,**data).status_code,409)
        self.assertEqual(recipes.list_saved_recipes()[0]["calories"],70)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
    def test_unresolved_is_not_silently_dropped(self):
        self.login()
        original="100 g Test apple\n2 cups mystery food"
        page=self.preview(original)
        self.assertEqual(page.status_code,200)
        for ids,amounts in (([str(self.apple)],["100 g"]),([str(self.apple),""],["100 g",""])):
            page=self.preview(original)
            reply=self.submit("/recipes/import/resolve",page,ingredients=original,ingredient_id=ids,amount=amounts)
            self.assertEqual(reply.status_code,400)
        self.assertEqual(recipes.list_saved_recipes(),[])
    def test_tampered_original_lines_rejected(self):
        self.login()
        page=self.preview("100 g Test apple\n50 g Cheese")
        self.assertEqual(self.submit("/recipes/import/resolve",page,ingredients="100 g Test apple",
            ingredient_id=[str(self.apple)],amount=["100 g"]).status_code,409)
        self.assertEqual(recipes.list_saved_recipes(),[])
    def test_ambiguous_and_bad_amount_require_review(self):
        self.login()
        self.food("Cheese",99)
        page=self.preview("1 1/2 servings Cheese\n1 cup Test apple\n2 Test apple")
        self.assertIn(b"Several saved foods",page.data)
        self.assertIn(b"Amount cannot be converted",page.data)
        self.assertIn(b"Count without a unit",page.data)
        self.assertEqual(recipes.list_saved_recipes(),[])
    def test_bounded_paste_and_stale_choices(self):
        self.login()
        self.assertEqual(self.preview("100 g Test apple\n"*31).status_code,400)
        page=self.preview("100 g Test apple")
        library.add_user_nutrition_version(food_id=self.apple,calories=200,protein_g=2,
            carbohydrates_g=5,fat_g=2,fiber_g=0,sugar_g=0,sodium_mg=10)
        self.assertEqual(self.submit("/recipes/import/resolve",page,ingredients="100 g Test apple",
            ingredient_id=[str(self.apple)],amount=["100 g"]).status_code,409)
        self.assertEqual(recipes.list_saved_recipes(),[])
    def test_parser_common_units_and_no_guess(self):
        from food.recipe_import import parse
        self.assertEqual(parse("• 1½ servings of Test apple"),("Test apple","1 1/2 serving",None))
        self.assertEqual(parse("100g Test apple"),("Test apple","100 g",None))
        self.assertEqual(parse("0.25 kg Test apple"),("Test apple","250 g",None))
        self.assertEqual(parse("1/2 cup Test apple"),("Test apple","1/2 cup",None))
        self.assertEqual(parse("2 Test apple")[1],"")
        self.assertEqual(parse("1/0 cup Test apple")[1],"")
        self.assertEqual(parse("1-2 cups Cheese")[1],"")
    def test_resolution_retry_preserves_mapping_and_omissions(self):
        self.login()
        original="100 g Test apple\n50 g Cheese\nSalt to taste"
        page=self.preview(original)
        data={"ingredients":original,"ingredient_id":[str(self.apple),str(self.cheese),"omit"],"amount":["1 cup","50 g",""]}
        reply=self.submit("/recipes/import/resolve",page,**data)
        self.assertEqual(reply.status_code,400)
        self.assertIn(b'Salt to taste',reply.data)
        self.assertIn(b'value="1 cup"',reply.data)
        self.assertIn(b'value="50 g"',reply.data)
        self.assertIn(b'value="omit" selected',reply.data)
        self.assertIn(b'Check the amount',reply.data)
        corrected={**data,"amount":["100 g","50 g",""]}
        self.assertEqual(self.submit("/recipes/import/resolve",page,**corrected).status_code,409)
        self.assertEqual(self.submit("/recipes/import/resolve",reply,**corrected).status_code,200)
        self.assertEqual(recipes.list_saved_recipes(),[])
    def test_all_omitted_can_be_corrected_without_repasting(self):
        self.login()
        original="100 g Test apple"
        page=self.preview(original)
        reply=self.submit("/recipes/import/resolve",page,ingredients=original,ingredient_id=["omit"],amount=["100 g"])
        self.assertEqual(reply.status_code,400)
        self.assertIn(b'Include at least one',reply.data)
        self.assertIn(b'value="omit" selected',reply.data)
        self.assertEqual(self.submit("/recipes/import/resolve",reply,ingredients=original,ingredient_id=[str(self.apple)],amount=["100 g"]).status_code,200)
