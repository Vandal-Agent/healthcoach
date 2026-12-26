from datetime import timedelta
import re
import sqlite3

import test_private_web
from unittest import TestCase
from food import database, ledger, library


class BatchWebTests(TestCase):
    token = test_private_web.PrivateWebTests.token
    login = test_private_web.PrivateWebTests.login
    def setUp(self):
        test_private_web.PrivateWebTests.setUp(self)
        self.other = library.add_food_with_nutrition(
            canonical_name="Test crackers", serving_description="1 package",
            serving_amount=1, serving_unit="serving", verification_status="verified",
            verification_source="user_label", calories=120,
        )["food"]["food_id"]
        ledger.add_food_entry(entry_date=self.day-timedelta(days=2), meal_category="breakfast",
            food_id=self.other, quantity=1, logging_source="manual")
        self.versions = {fid: library.get_food(fid)["active_nutrition_version_id"] for fid in (self.food, self.other)}
        self.login()

    def selection(self, r, day=None, meal="breakfast"):
        return {"csrf":self.token(r,"csrf"), "action":self.token(r,"action"),
            "day":str(day or self.day), "meal":meal, "operation":"review",
            "item":[f"{fid}:{v}" for fid,v in self.versions.items()],
            f"qty_{self.food}":"0.5", f"qty_{self.other}":"2"}

    def test_batch_picker_recent_and_favorites(self):
        r = self.client.get(f"/add/batch?day={self.day}&meal=breakfast")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Test apple",r.data)
        self.assertIn(b"Recent foods",r.data)
        self.assertIn(b"Test crackers",r.data)
        self.assertEqual(r.data.count(f'value="{self.food}:{self.versions[self.food]}"'.encode()),1)

    def test_review_then_atomic_log_once(self):
        r=self.client.get(f"/add/batch?day={self.day}&meal=breakfast")
        data=self.selection(r)
        r=self.client.post("/add/batch", data=data)
        self.assertEqual(r.status_code,200)
        self.assertIn(b"287.5",r.data)
        self.assertIn(b"known protein",r.data.lower())
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(self.synced,[])
        data.update(action=self.token(r,"action"),operation="confirm")
        self.assertEqual(self.client.post("/add/batch",data=data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],382.5)
        self.assertEqual(self.synced,[self.day])
        self.assertEqual(self.client.post("/add/batch",data=data).status_code,409)

    def test_review_binding_rejects_changed_amount(self):
        r=self.client.get("/add/batch?meal=breakfast")
        data=self.selection(r)
        r=self.client.post("/add/batch",data=data)
        data.update(action=self.token(r,"action"),operation="confirm")
        data[f"qty_{self.food}"]="5"
        self.assertEqual(self.client.post("/add/batch",data=data).status_code,409)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)

    def test_failed_second_insert_rolls_back_everything(self):
        with database.get_connection(database.DATABASE_PATH) as conn:
            conn.execute(f"""CREATE TRIGGER reject_crackers BEFORE INSERT ON food_entries
                WHEN NEW.food_id = {self.other}
                BEGIN SELECT RAISE(ABORT,'test rollback'); END;""")
        before=library.get_food(self.food)["uses_since_verification"]
        with self.assertRaises(sqlite3.IntegrityError):
            ledger.add_food_batch(entry_date=self.day,meal_category="breakfast",
               items=[(self.food,self.versions[self.food],0.5),(self.other,self.versions[self.other],2)])
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(library.get_food(self.food)["uses_since_verification"],before)

    def test_batch_rejects_stale_and_duplicate_ids(self):
        for items in [[(self.food,self.versions[self.food]+10000,1)],
                      [(self.food,self.versions[self.food],1)]*2]:
            with self.assertRaises(ValueError):
                ledger.add_food_batch(entry_date=self.day,meal_category="breakfast",items=items)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)

    def test_stale_confirmation_cannot_log_partial_meal(self):
        r=self.client.get("/add/batch?meal=breakfast")
        data=self.selection(r)
        r=self.client.post("/add/batch",data=data)
        data.update(action=self.token(r,"action"),operation="confirm")
        library.add_user_nutrition_version(food_id=self.other,calories=200,
            protein_g=None,carbohydrates_g=None,fat_g=None,fiber_g=None,sugar_g=None,sodium_mg=None)
        self.assertEqual(self.client.post("/add/batch",data=data).status_code,409)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(self.synced,[])

    def test_yesterday_bound_to_review_and_current_day_unchanged(self):
        yesterday=self.day-timedelta(days=1)
        r=self.client.get(f"/add/batch?day={yesterday}&meal=lunch")
        data=self.selection(r,day=yesterday,meal="lunch")
        review=self.client.post("/add/batch",data=data)
        self.assertEqual(review.status_code,200)
        data.update(action=self.token(review,"action"),operation="confirm")
        self.assertEqual(self.client.post("/add/batch",data=data).status_code,303)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(ledger.get_daily_totals(yesterday)["calories"],477.5)
        self.assertEqual(self.synced,[yesterday])

    def test_all_unknown_protein_review_does_not_show_zero_as_observed(self):
        r=self.client.get("/add/batch?meal=breakfast")
        data=self.selection(r)
        data["item"]=[f"{self.other}:{self.versions[self.other]}"]
        review=self.client.post("/add/batch",data=data)
        self.assertEqual(review.status_code,200)
        self.assertIn(b"Protein not recorded for selected foods",review.data)

    def test_change_selection_preserves_reviewed_amount_and_selected_foods(self):
        r=self.client.get("/add/batch?meal=breakfast")
        data=self.selection(r)
        r=self.client.post("/add/batch",data=data)
        data.update(action=self.token(r,"action"),operation="edit")
        r=self.client.post("/add/batch",data=data)
        self.assertEqual(r.status_code,200)
        self.assertIn(f'value="{self.food}:{self.versions[self.food]}" checked'.encode(),r.data)
        self.assertIn(f'name="qty_{self.food}" type="number" min="0.01" max="100" step="any" value="0.5"'.encode(),r.data)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(self.synced,[])
