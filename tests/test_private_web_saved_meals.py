"""Saved combinations use real temporary database and authenticated web routes."""
from datetime import timedelta
from unittest import TestCase
from food import database, ledger, library
import test_private_web


class SavedMealWebTests(TestCase):
    setUp = test_private_web.PrivateWebTests.setUp
    token = test_private_web.PrivateWebTests.token
    login = test_private_web.PrivateWebTests.login

    def prepare(self):
        self.login()
        self.cracker = library.add_food_with_nutrition(
            canonical_name="Test crackers", serving_description="1 package",
            serving_amount=1, serving_unit="serving", verification_status="verified",
            verification_source="user_label", calories=120,
        )["food"]["food_id"]
        self.source = self.day - timedelta(days=1)
        ledger.add_food_entry(entry_date=self.source, meal_category="lunch",
            food_id=self.cracker, quantity=1, logging_source="manual")
        ledger.add_food_entry(entry_date=self.source, meal_category="lunch",
            food_id=self.food, quantity=.5, logging_source="manual")
        self.versions={fid:library.get_food(fid)["active_nutrition_version_id"]
                       for fid in (self.food,self.cracker)}

    def selection(self, form, *, date=None, meal="lunch", operation="save", name="Usual lunch"):
        return {"csrf":self.token(form,"csrf"),"action":self.token(form,"action"),
                "day":str(date or self.source),"meal":meal,"operation":operation,"name":name,
                "item":[f"{fid}:{v}" for fid,v in self.versions.items()],
                f"qty_{self.food}":"2.5",f"qty_{self.cracker}":"1"}

    def create_group(self):
        form=self.client.get(f"/saved-meals/new?day={self.source}&meal=lunch&from_meal=1")
        self.assertEqual(form.status_code,200)
        self.assertIn(b"Test apple",form.data)
        self.assertIn(b'value="2.5"',form.data)
        data=self.selection(form)
        result=self.client.post("/saved-meals/new",data=data)
        self.assertEqual(result.status_code,303)
        self.assertEqual(self.client.post("/saved-meals/new",data=data).status_code,409)
        return 1

    def test_get_requires_auth_and_does_not_create_storage(self):
        self.assertEqual(self.client.get("/saved-meals").status_code,302)
        self.login()
        response=self.client.get("/saved-meals")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"No saved meals",response.data)
        with database.get_connection(database.DATABASE_PATH) as conn:
            self.assertEqual(conn.execute("SELECT name FROM sqlite_master WHERE name LIKE 'saved_meal_%'").fetchall(),[])

    def test_save_existing_meal_manage_and_log_exact_date_once(self):
        self.prepare()
        before=ledger.list_food_entries(entry_date=self.source)
        group=self.create_group()
        self.assertEqual(ledger.list_food_entries(entry_date=self.source),before)
        self.assertEqual(self.synced,[])
        listing=self.client.get(f"/saved-meals?day={self.day}&meal=dinner")
        self.assertIn(b"Usual lunch",listing.data)
        target=self.day-timedelta(days=5)
        form=self.client.get(f"/saved-meals/{group}/log?day={target}&meal=dinner")
        self.assertEqual(form.status_code,200)
        self.assertIn(b"Test crackers",form.data)
        self.assertIn(f'value="{target}"'.encode(),form.data)
        data=self.selection(form,date=target,meal="dinner",operation="review")
        data[f"qty_{self.food}"]="0.5"
        data["item"]=[f"{self.food}:{self.versions[self.food]}"]
        review=self.client.post(f"/saved-meals/{group}/log",data=data)
        self.assertEqual(review.status_code,200)
        self.assertIn(b"47.5",review.data)
        self.assertEqual(ledger.list_food_entries(entry_date=target),[])
        data.update(action=self.token(review,"action"),operation="confirm")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,303)
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,409)
        entries=ledger.list_food_entries(entry_date=target)
        self.assertEqual([(e["food_id"],e["meal_category"],e["quantity"]) for e in entries],[(self.food,"dinner",.5)])
        self.assertEqual(self.synced,[target])
        self.assertEqual(ledger.list_food_entries(entry_date=self.source),before)

    def test_stale_active_nutrition_cannot_log_and_changed_food_flagged(self):
        self.prepare(); group=self.create_group()
        form=self.client.get(f"/saved-meals/{group}/log?day={self.day}&meal=breakfast")
        data=self.selection(form,date=self.day,meal="breakfast",operation="review")
        review=self.client.post(f"/saved-meals/{group}/log",data=data)
        self.assertEqual(review.status_code,200)
        library.add_user_nutrition_version(food_id=self.cracker,calories=150,
            protein_g=None,carbohydrates_g=None,fat_g=None,fiber_g=None,sugar_g=None,sodium_mg=None)
        data.update(action=self.token(review,"action"),operation="confirm")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,409)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(self.synced,[])
        reopened=self.client.get(f"/saved-meals/{group}/log")
        self.assertIn(b"Nutrition changed",reopened.data)
        self.assertIn(b"150",reopened.data)

    def test_group_edit_and_delete_are_separate_from_food_diary(self):
        self.prepare(); group=self.create_group()
        form=self.client.get(f"/saved-meals/{group}/edit?day={self.source}&meal=lunch")
        self.assertEqual(form.status_code,200)
        data=self.selection(form,name="Afternoon combo")
        data["item"]=[f"{self.cracker}:{self.versions[self.cracker]}"]
        self.assertEqual(self.client.post(f"/saved-meals/{group}/edit",data=data).status_code,303)
        listing=self.client.get("/saved-meals")
        self.assertIn(b"Afternoon combo",listing.data)
        self.assertNotIn(b"Usual lunch",listing.data)
        form=self.client.get(f"/saved-meals/{group}/delete")
        self.assertEqual(form.status_code,200)
        self.assertEqual(self.client.post(f"/saved-meals/{group}/delete",data={
            "csrf":self.token(form,"csrf"),"action":self.token(form,"action"),
            "day":str(self.day),"meal":"breakfast","confirm":"yes"}).status_code,303)
        self.assertIn(b"No saved meals",self.client.get("/saved-meals").data)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(self.synced,[])

    def test_future_post_and_changed_review_binding_rejected(self):
        self.prepare(); group=self.create_group()
        self.assertEqual(self.client.get(f"/saved-meals/{group}/log?day=2026-12-25").status_code,400)
        form=self.client.get(f"/saved-meals/{group}/log?day={self.day}&meal=breakfast")
        data=self.selection(form,date=self.day,meal="breakfast",operation="review")
        review=self.client.post(f"/saved-meals/{group}/log",data=data)
        data.update(action=self.token(review,"action"),operation="confirm",meal="dinner")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,409)
        self.assertEqual(self.synced,[])

    def test_log_full_group_is_atomic_and_uses_current_food_versions(self):
        self.prepare(); group=self.create_group()
        before=ledger.list_food_entries(entry_date=self.day)
        form=self.client.get(f"/saved-meals/{group}/log?day={self.day}&meal=dinner")
        data=self.selection(form,date=self.day,meal="dinner",operation="review")
        review=self.client.post(f"/saved-meals/{group}/log",data=data)
        self.assertEqual(review.status_code,200)
        data.update(action=self.token(review,"action"),operation="confirm")
        with database.get_connection(database.DATABASE_PATH) as conn:
            conn.execute(f"""CREATE TRIGGER fail_second_food BEFORE INSERT ON food_entries
                WHEN NEW.food_id={self.cracker} BEGIN SELECT RAISE(ABORT,'test rollback'); END;""")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,503)
        self.assertEqual(ledger.list_food_entries(entry_date=self.day),before)
        self.assertEqual(self.synced,[])
        with database.get_connection(database.DATABASE_PATH) as conn:
            conn.execute("DROP TRIGGER fail_second_food")
        form=self.client.get(f"/saved-meals/{group}/log?day={self.day}&meal=dinner")
        data=self.selection(form,date=self.day,meal="dinner",operation="review")
        review=self.client.post(f"/saved-meals/{group}/log",data=data)
        data.update(action=self.token(review,"action"),operation="confirm")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,303)
        entries=ledger.list_food_entries(entry_date=self.day,meal_category="dinner")
        self.assertEqual(len(entries),2)
        self.assertEqual(sum(e["calories"] for e in entries),357.5)
        self.assertEqual(self.synced,[self.day])

    def test_archive_requires_explicit_available_selection_and_prior_records_unchanged(self):
        self.prepare(); group=self.create_group()
        before=ledger.list_food_entries(entry_date=self.source)
        with database.get_connection(database.DATABASE_PATH) as conn:
            conn.execute("UPDATE foods SET verification_source='archived_user_food' WHERE food_id=?",(self.cracker,))
        form=self.client.get(f"/saved-meals/{group}/log?day={self.day}&meal=dinner")
        self.assertIn(b"No longer available",form.data)
        self.assertNotIn(f'value="{self.cracker}:{self.versions[self.cracker]}"'.encode(),form.data)
        data=self.selection(form,date=self.day,meal="dinner",operation="review")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=self.source),before)
        self.assertEqual(self.synced,[])

    def test_duplicate_name_and_stale_edit_are_rejected(self):
        self.prepare(); group=self.create_group()
        form=self.client.get(f"/saved-meals/new?day={self.source}&meal=lunch")
        data=self.selection(form,name=" usual  LUNCH ")
        self.assertEqual(self.client.post("/saved-meals/new",data=data).status_code,409)
        first=self.client.get(f"/saved-meals/{group}/edit?day={self.source}&meal=lunch")
        second=self.client.get(f"/saved-meals/{group}/edit?day={self.source}&meal=lunch")
        data=self.selection(first,name="Renamed")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/edit",data=data).status_code,303)
        data=self.selection(second,name="Stale rename")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/edit",data=data).status_code,409)
        self.assertIn(b"Renamed",self.client.get("/saved-meals").data)

    def test_csrf_and_read_only_protect_mutations(self):
        import private_web
        from werkzeug.security import generate_password_hash
        self.prepare(); group=self.create_group()
        form=self.client.get(f"/saved-meals/{group}/log")
        data=self.selection(form,date=self.day,meal="breakfast",operation="review")
        data.pop("csrf")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,400)
        self.app=private_web.create_app(secret="z"*64,password_hash=generate_password_hash("test-password"),
            today=lambda:self.day,metrics=lambda d:{},sync=None,secure=False)
        self.client=self.app.test_client();self.login()
        listing=self.client.get("/saved-meals")
        self.assertEqual(listing.status_code,200)
        self.assertIn(b"Usual lunch",listing.data)
        self.assertNotIn(b"Log meal</a>",listing.data)
        self.assertEqual(self.client.get(f"/saved-meals/{group}/log").status_code,403)
        self.assertEqual(self.client.get("/saved-meals/new").status_code,403)

    def test_stale_group_after_review_never_logs_changed_shortcut(self):
        self.prepare(); group=self.create_group()
        form=self.client.get(f"/saved-meals/{group}/log?day={self.day}&meal=dinner")
        data=self.selection(form,date=self.day,meal="dinner",operation="review")
        review=self.client.post(f"/saved-meals/{group}/log",data=data)
        edit=self.client.get(f"/saved-meals/{group}/edit?day={self.source}&meal=lunch")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/edit",
            data=self.selection(edit,name="New name")).status_code,303)
        data.update(action=self.token(review,"action"),operation="confirm")
        self.assertEqual(self.client.post(f"/saved-meals/{group}/log",data=data).status_code,409)
        self.assertEqual(self.synced,[])
