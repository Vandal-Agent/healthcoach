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


class WebFavoriteTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(TemporaryDirectory()))
        for module in (database, finder, ledger, library, pantry, goals):
            stack.enter_context(patch.object(module, "DATABASE_PATH", root / "food.db"))
        database.initialize_database(root / "food.db")
        self.day = date(2026, 12, 24)
        self.apple = self.food("Apple")
        self.cracker = self.food("Sea salt crackers")
        pantry.add_pantry_item(display_name="Blue box", food_id=self.cracker)
        self.favorite = ledger.save_food_favorite(food_id=self.apple, quantity=1, meal_category="breakfast")
        self.entry = ledger.add_food_entry(entry_date=self.day, meal_category="breakfast",
                                          food_id=self.apple, quantity=1, logging_source="manual")
        self.entries_before = ledger.list_food_entries(entry_date=self.day)
        self.sync_calls = []
        self.app = private_web.create_app(secret="a"*64, password_hash=generate_password_hash("test-password"),
            today=lambda: self.day, metrics=lambda day: {}, sync=self.sync_calls.append, secure=False)
        self.app.testing = True
        self.client = self.app.test_client()

    def food(self, name):
        return library.add_food_with_nutrition(canonical_name=name, serving_description="1 serving",
            serving_amount=1, serving_unit="serving", verification_status="verified",
            verification_source="user_entered", calories=100, protein_g=5)["food"]["food_id"]

    def token(self, data, name):
        return re.search(rb'name="' + name.encode() + rb'" value="([^"]+)"', data)[1].decode()

    def login(self):
        response = self.client.get("/login")
        self.client.post("/login", data={"csrf": self.token(response.data, "csrf"), "password":"test-password"})

    def favorite_url(self, meal="breakfast"):
        return f"/favorites?day={self.day}&meal={meal}"

    def edit_url(self, meal="breakfast", favorite=None):
        return f"/favorites/{(favorite or self.favorite)['food_favorite_id']}?day={self.day}&meal={meal}"

    def edit_form(self, response, operation):
        html = re.search(rb'<form[^>]+data-operation="' + operation.encode() + rb'"[^>]*>.*?</form>', response.data, re.S)[0]
        return {"csrf":self.token(html,"csrf"), "action":self.token(html,"action"), "operation":operation}

    def search(self, meal, query):
        response = self.client.get(self.favorite_url(meal))
        return self.client.post(self.favorite_url(meal), data={"csrf":self.token(response.data,"csrf"), "query":query})

    def add_form(self, response, food_id):
        html = re.search(rb'<form[^>]+data-food="' + str(food_id).encode() + rb'"[^>]*>.*?</form>', response.data, re.S)[0]
        return {"csrf":self.token(html,"csrf"), "action":self.token(html,"action"), "food_id":food_id, "quantity":"0.5"}

    def assert_no_logging(self):
        self.assertEqual(ledger.list_food_entries(entry_date=self.day),self.entries_before)
        self.assertEqual(self.sync_calls,[])

    def test_entry_point_and_auth(self):
        self.assertEqual(self.client.get(self.favorite_url()).status_code,302)
        self.login()
        self.assertIn(b"Manage Favorites",self.client.get(f"/add?day={self.day}&meal=breakfast").data)
        response=self.client.get(self.favorite_url())
        self.assertIn(b"Apple",response.data)
        self.assertIn(b"Nothing will be logged",response.data)
        self.assert_no_logging()

    def test_add_from_pantry_alias_and_show_on_quick_log(self):
        self.login()
        response=self.search("lunch","Blue box")
        self.assertIn(b"Sea salt crackers",response.data)
        data=self.add_form(response,self.cracker)
        self.assertEqual(self.client.post(self.favorite_url("lunch"),data=data).status_code,303)
        self.assertEqual(self.client.post(self.favorite_url("lunch"),data=data).status_code,409)
        response=self.client.get(f"/add?day={self.day}&meal=lunch")
        self.assertIn(b"Sea salt crackers",response.data)
        self.assertIn(b'value="0.5"',response.data)
        self.assert_no_logging()

    def test_duplicate_prevents_add_from_stale_search(self):
        self.login()
        response=self.search("lunch","Apple")
        data=self.add_form(response,self.apple)
        ledger.save_food_favorite(food_id=self.apple,quantity=2,meal_category="lunch")
        self.assertEqual(self.client.post(self.favorite_url("lunch"),data=data).status_code,409)
        self.assertEqual(len(ledger.list_food_favorites()),2)
        self.assert_no_logging()

    def test_change_move_copy_remove(self):
        self.login()
        path=self.edit_url()
        response=self.client.get(path)
        data=self.edit_form(response,"amount")
        data["quantity"]="1.5"
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assertEqual(ledger.list_food_favorites()[0]["quantity"],1.5)
        data=self.edit_form(self.client.get(path),"copy")
        data["destination"]="lunch"
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        self.assertEqual({f["meal_category"] for f in ledger.list_food_favorites()},{"breakfast","lunch"})
        data=self.edit_form(self.client.get(path),"move")
        data["destination"]="dinner"
        self.assertEqual(self.client.post(path,data=data).status_code,303)
        meals={f["meal_category"] for f in ledger.list_food_favorites()}
        self.assertEqual(meals,{"dinner","lunch"})
        dinner=self.edit_url("dinner")
        data=self.edit_form(self.client.get(dinner),"remove")
        self.assertEqual(self.client.post(dinner,data=data).status_code,400)
        data["confirm"]="yes"
        self.assertEqual(self.client.post(dinner,data=data).status_code,303)
        self.assertEqual({f["meal_category"] for f in ledger.list_food_favorites()},{"lunch"})
        self.assert_no_logging()

    def test_stale_edit_csrf_and_wrong_meal(self):
        self.login()
        path=self.edit_url()
        data=self.edit_form(self.client.get(path),"amount")
        data["quantity"]="2"
        ledger.manage_food_favorite(self.favorite["food_favorite_id"],action="amount",quantity=3)
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assertEqual(self.client.get(self.edit_url("lunch")).status_code,404)
        data=self.edit_form(self.client.get(path),"amount")
        data.update(quantity="nan")
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        data.update(quantity="2",csrf="fake")
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        self.assert_no_logging()

    def test_snack_groups_and_duplicate_destination(self):
        self.login()
        snack=ledger.save_food_favorite(food_id=self.cracker,quantity=2,meal_category="school snack")
        response=self.client.get(self.favorite_url("afternoon snack"))
        self.assertIn(b"Sea salt crackers",response.data)
        path=self.edit_url("afternoon snack",snack)
        data=self.edit_form(self.client.get(path),"move")
        data["destination"]="afternoon snack"
        self.assertEqual(self.client.post(path,data=data).status_code,400)
        ledger.save_food_favorite(food_id=self.cracker,quantity=2,meal_category="lunch")
        data=self.edit_form(self.client.get(path),"copy")
        data["destination"]="lunch"
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assert_no_logging()

    def test_token_is_bound_to_operation_and_food(self):
        self.login()
        path=self.edit_url()
        data=self.edit_form(self.client.get(path),"amount")
        data.update(operation="remove",confirm="yes")
        self.assertEqual(self.client.post(path,data=data).status_code,409)
        self.assertEqual(len(ledger.list_food_favorites()),1)
        data=self.add_form(self.search("lunch","Apple"),self.apple)
        data["food_id"]=self.cracker
        self.assertEqual(self.client.post(self.favorite_url("lunch"),data=data).status_code,409)
        self.assert_no_logging()

    def test_archived_food_cannot_be_added_but_shortcut_can_be_removed(self):
        self.login()
        data=self.add_form(self.search("lunch","Apple"),self.apple)
        library.archive_user_saved_food(self.apple)
        self.assertEqual(self.client.post(self.favorite_url("lunch"),data=data).status_code,409)
        path=self.edit_url()
        response=self.client.get(path)
        self.assertIn(b"no longer has usable nutrition",response.data)
        self.assertNotIn(b'data-operation="move"',response.data)
        removal=self.edit_form(response,"remove")
        removal["confirm"]="yes"
        self.assertEqual(self.client.post(path,data=removal).status_code,303)
        self.assertEqual(ledger.list_food_favorites(),[])
        self.assert_no_logging()
