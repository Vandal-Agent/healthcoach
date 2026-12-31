"""Optional meal targets use the authenticated dashboard and temporary DB."""
from unittest import TestCase
import re
from food import database, ledger, library
import test_private_web


class MealTargetTests(TestCase):
    setUp = test_private_web.PrivateWebTests.setUp
    token = test_private_web.PrivateWebTests.token
    login = test_private_web.PrivateWebTests.login

    def settings(self, response, **fields):
        self.assertEqual(response.status_code,200)
        data={"csrf": self.token(response,"csrf"), "action":self.token(response,"action")}
        for category in ("breakfast","lunch","dinner","snack"):
            for nutrient in ("calories","protein"):
                data[f"{category}_{nutrient}"]=""
        data.update(fields)
        return data

    def target_card(self, response, category):
        return re.search(rb'<div[^>]*data-meal-target="' + category.encode()+rb'"[^>]*>.*?</div>',response.data,re.S)[0]

    def test_default_optional_and_no_schema_on_get(self):
        self.assertEqual(self.client.get("/meal-targets").status_code,302)
        self.login()
        home=self.client.get("/food")
        self.assertIn(b"Meal targets",home.data)
        self.assertNotIn(b"data-meal-target=",home.data)
        self.assertEqual(self.client.get("/meal-targets").status_code,200)
        with database.get_connection(database.DATABASE_PATH) as conn:
            self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='meal_targets'").fetchone())

    def test_save_display_clear_and_no_food_or_daily_goal_changes(self):
        self.login()
        before=ledger.list_food_entries(entry_date=self.day)
        form=self.client.get("/meal-targets")
        data=self.settings(form,breakfast_calories="500",breakfast_protein="35",lunch_protein="45")
        self.assertEqual(self.client.post("/meal-targets",data=data).status_code,303)
        self.assertEqual(self.client.post("/meal-targets",data=data).status_code,409)
        self.assertEqual(ledger.list_food_entries(entry_date=self.day),before)
        self.assertEqual(self.synced,[])
        home=self.client.get("/food")
        target=self.target_card(home,"breakfast")
        self.assertIn(b"95",target);self.assertIn(b"500",target)
        self.assertIn(b"0.5",target);self.assertIn(b"35",target)
        self.assertIn(b"Daily goal 130 g",home.data)
        lunch=self.target_card(home,"lunch")
        self.assertIn(b"No food logged",lunch)
        self.assertNotIn(b"data-meal-target=\"dinner\"",home.data)
        settings=self.client.get("/meal-targets")
        self.assertIn(b'value="500"',settings.data)
        self.assertEqual(self.client.post("/meal-targets",data=self.settings(settings)).status_code,303)
        self.assertNotIn(b"data-meal-target=",self.client.get("/food").data)

    def test_snack_aggregate_partial_and_historical_reference(self):
        self.login()
        unknown=library.add_food_with_nutrition(canonical_name="Cracker",serving_description="1 pack",
            serving_amount=1,serving_unit="serving",verification_status="verified",
            verification_source="user_label",calories=120)["food"]["food_id"]
        for meal,food in [("before breakfast",self.food),("school snack",self.food),
                          ("afternoon snack",unknown),("dessert",self.food)]:
            ledger.add_food_entry(entry_date=self.day,meal_category=meal,food_id=food,
                quantity=1,logging_source="manual")
        form=self.client.get("/meal-targets")
        data=self.settings(form,snack_calories="600",snack_protein="20",lunch_calories="500")
        self.assertEqual(self.client.post("/meal-targets",data=data).status_code,303)
        home=self.client.get("/food")
        snack=self.target_card(home,"snack")
        self.assertIn(b"405",snack);self.assertIn(b"1.5",snack)
        self.assertIn(b"Known values only",snack)
        self.assertEqual(home.data.count(b'data-meal-target="snack"'),1)
        self.assertNotIn(b"data-meal-target=\"school snack\"",home.data)
        previous=self.client.get("/?day=2026-12-23")
        self.assertIn(b"Current saved targets are shown for reference",previous.data)
        self.assertIn(b"190",self.target_card(previous,"lunch"))
        self.assertNotIn(b"remaining",self.target_card(previous,"lunch"))

    def test_invalid_missing_stale_and_csrf_forms(self):
        self.login()
        for value in ("nan","inf","0","-5","10001","not a number"):
            form=self.client.get("/meal-targets")
            self.assertEqual(self.client.post("/meal-targets",
                data=self.settings(form,breakfast_calories=value)).status_code,400)
        form=self.client.get("/meal-targets")
        data=self.settings(form)
        del data["lunch_calories"]
        self.assertEqual(self.client.post("/meal-targets",data=data).status_code,400)
        form=self.client.get("/meal-targets")
        data=self.settings(form)
        del data["csrf"]
        self.assertEqual(self.client.post("/meal-targets",data=data).status_code,400)
        first=self.client.get("/meal-targets");second=self.client.get("/meal-targets")
        self.assertEqual(self.client.post("/meal-targets",data=self.settings(first,lunch_calories="400")).status_code,303)
        self.assertEqual(self.client.post("/meal-targets",data=self.settings(second,dinner_calories="800")).status_code,409)

    def test_read_only_view_no_mutation(self):
        import private_web
        from werkzeug.security import generate_password_hash
        self.login()
        form=self.client.get("/meal-targets")
        self.assertEqual(self.client.post("/meal-targets",data=self.settings(form,breakfast_protein="20")).status_code,303)
        self.app=private_web.create_app(secret="z"*64,password_hash=generate_password_hash("test-password"),
            today=lambda:self.day,metrics=lambda d:{},sync=None,secure=False)
        self.client=self.app.test_client();self.login()
        r=self.client.get("/meal-targets")
        self.assertEqual(r.status_code,200)
        self.assertIn(b"20",r.data)
        self.assertNotIn(b"Save targets",r.data)
        self.assertEqual(self.client.post("/meal-targets",data={"csrf":self.token(r,"csrf")}).status_code,403)

    def test_configured_sums_are_optional_reference_and_goals_not_adjusted(self):
        from unittest.mock import patch
        from food import goals
        self.login()
        with patch.object(goals,"get_latest_weight_goal_calculation",
                          return_value={"calorie_target_low":1800,"calorie_target_high":1950}) as goal:
            form=self.client.get("/meal-targets")
            self.assertIn(b"1,800",form.data)
            self.assertIn(b"Not set",form.data)
            data=self.settings(form,breakfast_calories="500",lunch_calories="650",dinner_protein="60")
            self.assertEqual(self.client.post("/meal-targets",data=data).status_code,303)
            form=self.client.get("/meal-targets")
            self.assertIn(b"1,150 kcal",form.data)
            self.assertIn(b"2 of 4 categories",form.data)
            self.assertIn(b"60 g",form.data)
            self.assertIn(b"1 of 4 categories",form.data)
            self.assertIn(b"different amount",form.data)
            self.assertIn(b"daily goal remains 130 g",form.data)
            self.assertEqual(goal.return_value,{"calorie_target_low":1800,"calorie_target_high":1950})

    def test_explicit_zero_and_missing_nutrition_not_confused(self):
        self.login()
        zero=library.add_food_with_nutrition(canonical_name="Zero food",serving_description="1 serving",
            serving_amount=1,serving_unit="serving",verification_status="verified",
            verification_source="user_label",calories=0,protein_g=0)["food"]["food_id"]
        unknown=library.add_food_with_nutrition(canonical_name="Incomplete food",serving_description="1 serving",
            serving_amount=1,serving_unit="serving",verification_status="verified",
            verification_source="user_label",calories=120)["food"]["food_id"]
        ledger.add_food_entry(entry_date=self.day,meal_category="lunch",food_id=zero,quantity=1,logging_source="manual")
        ledger.add_food_entry(entry_date=self.day,meal_category="dinner",food_id=unknown,quantity=1,logging_source="manual")
        form=self.client.get("/meal-targets")
        self.assertEqual(self.client.post("/meal-targets",data=self.settings(form,
            lunch_calories="600",lunch_protein="30",dinner_protein="40")).status_code,303)
        home=self.client.get("/food")
        lunch=self.target_card(home,"lunch")
        self.assertIn(b"0 / 600 kcal",lunch)
        self.assertIn(b"0 / 30 g",lunch)
        dinner=self.target_card(home,"dinner")
        self.assertIn(b"Nutrition unavailable",dinner)
        self.assertNotIn(b"<progress",dinner)
