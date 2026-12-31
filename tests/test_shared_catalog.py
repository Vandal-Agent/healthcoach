import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from food import database, library, ledger, pantry

class SharedCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.a = self.root / "a.db"
        self.b = self.root / "b.db"
        self.out = self.root / "stage"
        for p in (self.a, self.b):
            database.initialize_database(p)

    def account(self,p, shared=None):
        from contextlib import ExitStack
        stack=ExitStack()
        for module in (database,library,ledger,pantry):
            stack.enter_context(patch.object(module,"DATABASE_PATH",p))
        # initialize_database has a bound default path; route calls to this module's test DB.
        original=database.initialize_database
        for module in (library,ledger,pantry):
            stack.enter_context(patch.object(module,"initialize_database",lambda: original(p)))
        stack.enter_context(patch.dict(os.environ,{"HEALTH_SHARED_CATALOG_PATH":str(shared) if shared else ""}))
        return stack

    def add(self,p,name,cal=100,shared=None):
        with self.account(p,shared):
            return library.add_food_with_nutrition(canonical_name=name,serving_description="1 piece",serving_amount=1,
              serving_unit="piece",verification_status="verified",verification_source="user_package_label",
              calories=cal,protein_g=5,carbohydrates_g=10,fat_g=2,fiber_g=1,sugar_g=1,sodium_mg=20)["food"]["food_id"]

    def seed(self):
        from food.shared_catalog import stage_household
        return stage_household(self.a,self.b,self.out)

    def test_merge_and_both_directions(self):
        self.add(self.a,"Apple"); self.add(self.b,"Pear")
        a,b,shared=self.seed()
        with self.account(b,shared):
            self.assertIsNotNone(library.find_food(canonical_name="Apple",serving_description="1 piece"))
        self.add(b,"Orange",shared=shared)
        with self.account(a,shared):
            self.assertIsNotNone(library.find_food(canonical_name="Orange",serving_description="1 piece"))
        with self.account(a,shared):
            pantry.add_pantry_item(display_name="Household cereal")
        with self.account(b,shared):
            item=next(r for r in pantry.list_pantry_items() if r["display_name"]=="Household cereal")
            self.assertTrue(pantry.remove_pantry_item(item["pantry_item_id"]))
        with self.account(a,shared):
            self.assertFalse(any(r["display_name"]=="Household cereal" for r in pantry.list_pantry_items()))

    def test_quick_entry_and_usage_private(self):
        fid=self.add(self.a,"Apple")
        with self.account(self.a):
            ledger.add_quick_calorie_entry(entry_date="2026-12-28",meal_category="lunch",name="PRIVATE LABEL",calories=42)
        a,b,shared=self.seed()
        with self.account(a,shared):
            ledger.add_quick_calorie_entry(entry_date="2026-12-28",meal_category="lunch",name="MORE PRIVATE",calories=99)
            library.increment_food_usage(fid)
        with self.account(b,shared):
            with database.get_connection(b) as c:
                self.assertEqual(c.execute("SELECT count(*) FROM food_entries").fetchone()[0],0)
                self.assertEqual(c.execute("SELECT uses_since_verification FROM foods WHERE food_id=?",(fid,)).fetchone()[0],0)
                self.assertEqual(c.execute("SELECT count(*) FROM nutrition_versions WHERE verification_source='quick_calorie_diary_only'").fetchone()[0],0)
        with sqlite3.connect(shared) as c:
            payload=c.execute("SELECT payload FROM catalog").fetchone()[0]
        self.assertNotIn("PRIVATE LABEL",payload)
        self.assertNotIn("MORE PRIVATE",payload)

    def test_conflicting_existing_foods_stop_without_modifying_sources(self):
        self.add(self.a,"Apple",100); self.add(self.b,"Apple",999)
        before=[p.read_bytes() for p in (self.a,self.b)]
        with self.assertRaises(ValueError):
            self.seed()
        self.assertEqual(before,[p.read_bytes() for p in (self.a,self.b)])

    def test_rollback_and_missing_shared_file(self):
        self.add(self.a,"Apple")
        a,b,shared=self.seed()
        with self.account(a,shared):
            with self.assertRaises(RuntimeError):
                with database.get_connection(a) as c:
                    c.execute("UPDATE foods SET canonical_name='Not committed'")
                    raise RuntimeError("abort")
        with self.account(b,shared):
            self.assertIsNotNone(library.find_food(canonical_name="Apple",serving_description="1 piece"))
        shared.unlink()
        with self.account(a,shared), self.assertRaises((OSError,RuntimeError,sqlite3.Error,ValueError)):
            database.get_connection(a)

    def test_migration_keeps_both_diaries_and_food_reviews(self):
        from food import day_reviews
        fa=self.add(self.a,"Apple"); fb=self.add(self.b,"Pear")
        for p,fid in [(self.a,fa),(self.b,fb)]:
            with self.account(p):
                ledger.add_food_entry(entry_date="2026-12-28",meal_category="lunch",food_id=fid,quantity=2,logging_source="manual")
                day_reviews.confirm_food_day("2026-12-28")
        a,b,shared=self.seed()
        for p,expected in [(a,"Apple"),(b,"Pear")]:
            with self.account(p,shared):
                rows,confirmed=day_reviews.read_reviewed_food_days("2026-12-28","2026-12-28")
                from datetime import date
                day=date(2026,12,28)
                self.assertEqual([r["canonical_name"] for r in rows[day]],[expected])
                self.assertEqual(rows[day][0]["calories"],200)
                self.assertIn(day,confirmed)
        with self.account(b,shared):
            fid=library.find_food(canonical_name="Apple",serving_description="1 piece")["food_id"]
            library.add_user_nutrition_version(food_id=fid,calories=200,protein_g=8,carbohydrates_g=10,fat_g=2,fiber_g=1,sugar_g=1,sodium_mg=20,
                verification_status="verified",verification_source="user_package_label")
        with self.account(a,shared):
            self.assertEqual(library.get_active_nutrition(fa)["calories"],200)
            rows,confirmed=day_reviews.read_reviewed_food_days("2026-12-28","2026-12-28")
            self.assertEqual(rows[day][0]["calories"],200)
            self.assertIn(day,confirmed)

    def test_pending_recovery_blocks_peer_and_recovers_owner(self):
        self.add(self.a,"Apple")
        a,b,shared=self.seed()
        # Simulate failure just after the local commit, before shared publication.
        import food.shared_catalog as m
        with self.account(a,shared):
            with patch.object(m,"finalize",side_effect=OSError("simulated disk interruption")):
                with self.assertRaises(OSError):
                    with database.get_connection(a) as c:
                        c.execute("UPDATE foods SET canonical_name='Corrected Apple'")
        with self.account(b,shared), self.assertRaises(RuntimeError):
            database.get_connection(b)
        with self.account(a,shared):
            with database.get_connection(a) as c:
                self.assertEqual(c.execute("SELECT canonical_name FROM foods").fetchone()[0],"Corrected Apple")
        with self.account(b,shared):
            with database.get_connection(b) as c:
                self.assertEqual(c.execute("SELECT canonical_name FROM foods").fetchone()[0],"Corrected Apple")

    def test_concurrent_processes_do_not_lose_foods(self):
        import subprocess,sys
        a,b,shared=self.seed()
        code="""import os,sys
from pathlib import Path
from food import database,pantry
p=Path(sys.argv[1]);database.DATABASE_PATH=pantry.DATABASE_PATH=p
original=database.initialize_database
pantry.initialize_database=lambda:original(p)
os.environ['HEALTH_SHARED_CATALOG_PATH']=sys.argv[2]
for i in range(8): pantry.add_pantry_item(display_name=sys.argv[3]+str(i))
"""
        procs=[subprocess.Popen([sys.executable,"-c",code,str(p),str(shared),prefix]) for p,prefix in ((a,"A"),(b,"B"))]
        for proc in procs: self.assertEqual(proc.wait(timeout=30),0)
        with self.account(b,shared):
            self.assertEqual(len(pantry.list_pantry_items()),16)

    def test_shared_web_library_and_pantry(self):
        from datetime import date
        from unittest.mock import Mock
        from werkzeug.security import generate_password_hash
        from private_web import create_app
        from food import finder
        import re
        self.add(self.a,"Shared apple")
        a,b,shared=self.seed()
        with self.account(b,shared), patch.object(finder,"DATABASE_PATH",b), patch.object(finder,"initialize_database",lambda:database.initialize_database(b)):
            app=create_app(secret="x"*64,password_hash=generate_password_hash("test-pw"),
                           metrics=Mock(return_value={}),sync=Mock(),today=lambda:date(2026,12,28),secure=False)
            client=app.test_client()
            csrf=re.search(rb'name="csrf" value="([^"]+)"',client.get("/login").data)[1].decode()
            client.post("/login",data={"csrf":csrf,"password":"test-pw"})
            response=client.get("/library?kind=library")
            self.assertEqual(response.status_code,200)
            self.assertIn(b"Shared apple",response.data)
            self.assertIn(b"Shared household",response.data)

    def test_private_favorites_and_recipe_links(self):
        from food import recipes
        fa=self.add(self.a,"Flour")
        fb=self.add(self.b,"Milk")
        with self.account(self.b), patch.object(recipes,"DATABASE_PATH",self.b), patch.object(recipes,"initialize_database",lambda:database.initialize_database(self.b)):
            ledger.save_food_favorite(food_id=fb,quantity=1,meal_category="breakfast")
            ingredient=recipes.prepare_recipe_ingredient(food_id=fb,amount_description="1 piece")
            recipes.create_saved_recipe_from_ingredients(name="Milk recipe",meal_type="lunch",yield_servings=1,
                 ingredients=[ingredient],preparation_steps=["Combine"])
        a,b,shared=self.seed()
        with self.account(a,shared):
            self.assertEqual(ledger.list_food_favorites(),[])
            with patch.object(recipes,"DATABASE_PATH",a),patch.object(recipes,"initialize_database",lambda:database.initialize_database(a)):
                shared_recipes=recipes.list_saved_recipes()
                self.assertEqual([r["canonical_name"] for r in shared_recipes],["Milk recipe"])
                ingredients=recipes.list_saved_recipe_ingredients(shared_recipes[0]["saved_recipe_id"])
                self.assertEqual(ingredients[0]["canonical_name"],"Milk")
        with self.account(b,shared):
            self.assertEqual(len(ledger.list_food_favorites()),1)
            with database.get_connection(b) as c:
                self.assertEqual(c.execute("SELECT canonical_name FROM food_favorites JOIN foods USING(food_id)").fetchone()[0],"Milk")

    def test_web_save_favorites_remain_private_with_shared_food_and_recipe(self):
        from datetime import date
        from unittest.mock import Mock
        from werkzeug.security import generate_password_hash
        from private_web import create_app
        from food import finder, recipes
        import re
        a,b,shared=self.seed()
        password=generate_password_hash("test-pw")
        def token(page,key):
            return re.search(rb'name="'+key.encode()+rb'" value="([^"]+)"',page.data)[1].decode()
        def client():
            app=create_app(secret="x"*64,password_hash=password,metrics=Mock(return_value={}),
                           sync=Mock(),today=lambda:date(2026,12,28),secure=False)
            c=app.test_client()
            c.post("/login",data={"csrf":token(c.get("/login"),"csrf"),"password":"test-pw"})
            return c
        with self.account(a,shared), patch.object(finder,"DATABASE_PATH",a), \
             patch.object(finder,"initialize_database",lambda:database.initialize_database(a)):
            c=client()
            page=c.get("/library/food/add")
            data={"csrf":token(page,"csrf"),"action":token(page,"action"),
                  "name":"New household favorite","serving":"1 serving","calories":"100",
                  "protein_g":"10","carbohydrates_g":"5","fat_g":"2","fiber_g":"0",
                  "sodium_mg":"10","sugar_g":"0","verification":"label",
                  "favorite_meals":["breakfast","afternoon snack"]}
            self.assertEqual(c.post("/library/food/add",data=data).status_code,303)
            fid=ledger.list_food_favorites()[0]["food_id"]
            self.assertEqual({f["meal_category"] for f in ledger.list_food_favorites()},
                             {"breakfast","afternoon snack"})
            self.assertEqual(ledger.list_food_entries(entry_date="2026-12-28"),[])
        with self.account(b,shared), patch.object(finder,"DATABASE_PATH",b), \
             patch.object(finder,"initialize_database",lambda:database.initialize_database(b)), \
             patch.object(recipes,"DATABASE_PATH",b), \
             patch.object(recipes,"initialize_database",lambda:database.initialize_database(b)):
            self.assertEqual(library.get_food(fid)["canonical_name"],"New household favorite")
            self.assertEqual(ledger.list_food_favorites(),[])
            c=client()
            page=c.get("/recipes/new")
            recipe_form={"csrf":token(page,"csrf"),"action":token(page,"action"),
                         "name":"Shared recipe favorite","meal_type":"lunch","yield_servings":"1",
                         "steps":"Mix","ingredient_id":[str(fid)],"amount":["1 serving"]}
            review=c.post("/recipes/new",data=recipe_form)
            self.assertEqual(review.status_code,200)
            data={**recipe_form,"csrf":token(review,"csrf"),"action":token(review,"action"),
                  "favorite_meals":["lunch","dinner"]}
            self.assertEqual(c.post("/recipes/new/confirm",data=data).status_code,303)
            rid=recipes.list_saved_recipes()[0]["food_id"]
            self.assertEqual({(f["food_id"],f["meal_category"]) for f in ledger.list_food_favorites()},
                             {(rid,"lunch"),(rid,"dinner")})
            self.assertEqual(ledger.list_food_entries(entry_date="2026-12-28"),[])
        with self.account(a,shared), patch.object(recipes,"DATABASE_PATH",a), \
             patch.object(recipes,"initialize_database",lambda:database.initialize_database(a)):
            self.assertEqual(recipes.list_saved_recipes()[0]["food_id"],rid)
            self.assertEqual({(f["food_id"],f["meal_category"]) for f in ledger.list_food_favorites()},
                             {(fid,"breakfast"),(fid,"afternoon snack")})

    def test_coherent_backup(self):
        from scripts.backup_household_catalog import backup_set
        a,b,shared=self.seed()
        path=backup_set(a,b,shared,self.root/"backups")
        self.assertEqual({p.name for p in path.iterdir()},{"primary","secondary","household"})
        for sub in path.iterdir():
            db=next(sub.glob("*.db"))
            with sqlite3.connect(db) as c:
                self.assertEqual(c.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_schema_drift_not_silently_exported(self):
        self.add(self.a,"Apple")
        a,b,shared=self.seed()
        with sqlite3.connect(a) as c:
            c.execute("ALTER TABLE foods ADD COLUMN future_private_detail TEXT")
        with self.account(a,shared), self.assertRaises(ValueError):
            with database.get_connection(a) as c:
                c.execute("UPDATE foods SET future_private_detail='secret'")
