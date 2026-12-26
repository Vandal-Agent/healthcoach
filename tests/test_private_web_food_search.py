from unittest import TestCase
from food import database, finder, ledger, library, pantry
import test_private_web_repeat

DAY=test_private_web_repeat.DAY
YESTERDAY=test_private_web_repeat.YESTERDAY


class SearchTests(TestCase):
    setUp=test_private_web_repeat.WebRepeatTests.setUp
    saved=test_private_web_repeat.WebRepeatTests.saved
    token=test_private_web_repeat.WebRepeatTests.token
    login=test_private_web_repeat.WebRepeatTests.login
    typed=test_private_web_repeat.WebRepeatTests.typed
    typed_review=test_private_web_repeat.WebRepeatTests.typed_review
    typed_confirm=test_private_web_repeat.WebRepeatTests.typed_confirm

    def alias_form(self,fid=None,alias="usual turkey"):
        r=self.client.get(f"/food-alias/{fid or self.food}",query_string={"day":DAY,"meal":"lunch","alias":alias})
        self.assertEqual(r.status_code,200)
        return r

    def data(self,form,alias="usual turkey"):
        return dict(csrf=self.token(form,"csrf"),action=self.token(form,"action"),day=str(DAY),meal="lunch",alias=alias)

    def test_recent_choices_and_exact_alias_search_ranking(self):
        self.login()
        page=self.client.get("/typed-food?meal=lunch")
        self.assertIn(b"Recently logged",page.data)
        self.assertIn(b"Turkey sandwich",page.data)
        exact=self.saved("Completely different food",100,6)
        database.save_food_alias(food_id=exact,alias_text="usual turkey")
        more=self.saved("Usual turkey deluxe",200,5)
        for _ in range(3):
            ledger.add_food_entry(entry_date=YESTERDAY,meal_category="lunch",food_id=more,quantity=1,logging_source="manual")
        self.assertEqual(finder.search_food_locations("usual turkey")[0]["food_id"],exact)
        page=self.typed("usual turkey")
        self.assertIn(b"Exact shorthand",page.data)
        self.assertLess(page.data.index(b"Completely different food"),page.data.index(b"Usual turkey deluxe"))
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_save_shorthand_review_then_log_not_auto(self):
        self.login()
        before=ledger.list_food_entries(entry_date=YESTERDAY)
        form=self.alias_form()
        data=self.data(form)
        self.assertEqual(self.client.post(f"/food-alias/{self.food}",data=data).status_code,303)
        self.assertEqual(self.client.post(f"/food-alias/{self.food}",data=data).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=YESTERDAY),before)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.synced,[])
        self.assertEqual(finder.search_food_locations("usual turkey")[0]["food_id"],self.food)
        page=self.typed("usual turkey")
        self.assertIn(b"Turkey sandwich",page.data)
        review,data=self.typed_review(page,self.food,"1")
        self.assertEqual(review.status_code,200)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.typed_confirm(review,data).status_code,303)
        self.assertEqual(self.synced,[DAY])

    def test_conflicts_canonical_alias_and_pantry(self):
        self.login()
        database.save_food_alias(food_id=self.snack,alias_text="crunchy favorite")
        for alias in ("Salted pretzels","crunchy favorites","My snack pretzels","Unknown crackers"):
            r=self.alias_form(alias=alias)
            result=self.client.post(f"/food-alias/{self.food}",data=self.data(r,alias))
            self.assertEqual(result.status_code,409)
            self.assertIn(b"already",result.data)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_existing_ambiguous_alias_requires_choice(self):
        self.login()
        database.save_food_alias(food_id=self.food,alias_text="usual")
        database.save_food_alias(food_id=self.snack,alias_text="usual")
        page=self.typed("usual")
        self.assertIn(b"Multiple exact matches",page.data)
        self.assertIn(b"Turkey sandwich",page.data)
        self.assertIn(b"Salted pretzels",page.data)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])

    def test_stale_food_csrf_auth_and_bad_alias(self):
        self.assertEqual(self.client.get(f"/food-alias/{self.food}").status_code,302)
        self.login()
        form=self.alias_form()
        data=self.data(form);data.pop("csrf")
        self.assertEqual(self.client.post(f"/food-alias/{self.food}",data=data).status_code,400)
        form=self.alias_form()
        self.assertEqual(self.client.post(f"/food-alias/{self.food}",data=self.data(form,"|")).status_code,400)
        form=self.alias_form()
        library.add_user_nutrition_version(food_id=self.food,calories=350,
            verification_status="verified",verification_source="user_package_label",
            protein_g=20,carbohydrates_g=None,fat_g=None,fiber_g=None,sugar_g=None,sodium_mg=None)
        self.assertEqual(self.client.post(f"/food-alias/{self.food}",data=self.data(form)).status_code,409)
        self.assertFalse(finder.search_food_locations("usual turkey") and "usual turkey" in
                         (finder.get_food_location(self.food)["aliases"] or ""))

    def test_recency_tie_breaks_only_equal_literal_matches(self):
        self.login()
        first=self.saved("Apple crisp",120,2)
        recent=self.saved("Apple slices",120,2)
        ledger.add_food_entry(entry_date=YESTERDAY,meal_category="lunch",food_id=recent,quantity=1,logging_source="manual")
        ids=[x["food_id"] for x in finder.search_food_locations("apple")]
        self.assertLess(ids.index(recent),ids.index(first))
        page=self.typed("apple")
        self.assertLess(page.data.index(b"Apple slices"),page.data.index(b"Apple crisp"))

    def test_alias_conflict_after_form_open_and_cross_food_token(self):
        self.login()
        form=self.alias_form()
        database.save_food_alias(food_id=self.snack,alias_text="usual turkey")
        self.assertEqual(self.client.post(f"/food-alias/{self.food}",data=self.data(form)).status_code,409)
        form=self.alias_form(alias="another shorthand")
        self.assertEqual(self.client.post(f"/food-alias/{self.snack}",
            data=self.data(form,"another shorthand")).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=DAY),[])
        self.assertEqual(self.synced,[])

    def test_exact_canonical_and_alias_are_both_visible_despite_usage(self):
        self.login()
        exact=self.saved("Usual lunch",100,5)
        database.save_food_alias(food_id=self.food,alias_text="usual lunch")
        partial=self.saved("Usual lunch deluxe",100,5)
        for _ in range(4):
            ledger.add_food_entry(entry_date=DAY,meal_category="lunch",food_id=partial,quantity=1,logging_source="manual")
        self.assertEqual({f["food_id"] for f in finder.search_food_locations("usual lunch")[:2]},{self.food,exact})
        page=self.typed("usual lunch")
        self.assertIn(b"Multiple exact matches",page.data)
        self.assertLess(page.data.index(b"Turkey sandwich"),page.data.index(b"Usual lunch deluxe"))
        self.assertEqual(len(ledger.list_food_entries(entry_date=DAY)),4)
