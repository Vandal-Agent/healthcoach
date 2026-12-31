from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import re
from unittest import TestCase
from unittest.mock import Mock, patch
from werkzeug.security import generate_password_hash

from food import database, finder, ledger, library, pantry, goals
import private_web


class DashboardTests(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        db=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",db))
        database.initialize_database(db)
        self.day=date(2026,12,24)
        self.metrics=Mock(return_value={"steps":0,"sleep_hours":7.25,"weight":239})
        self.app=private_web.create_app(secret="x"*64,password_hash=generate_password_hash("test-password"),
            today=lambda:self.day,metrics=self.metrics,sync=Mock(),record_health=Mock(),secure=False)
        self.client=self.app.test_client()
        goal=goals.create_weight_goal(start_date=date(2026,12,1),start_weight=250,target_weight=200,
                                     target_date=date(2027,12,1))
        calculation=goals.calculate_weight_goal(current_date=date(2026,12,20),current_weight=244,
            target_weight=200,target_date=date(2027,12,1),average_daily_burn=2400,burn_days=6)
        calculation.update(calorie_target_low=1800,calorie_target_high=1950)
        goals.save_weight_goal_calculation(goal["weight_goal_id"],calculation)
        form=self.client.get("/login")
        token=re.search(rb'name="csrf" value="([^"]+)"',form.data)[1].decode()
        self.client.post("/login",data={"csrf":token,"password":"test-password"})

    def add(self,name,calories,protein,day=None):
        f=library.add_food_with_nutrition(canonical_name=name,serving_description="1 serving",
            serving_amount=1,serving_unit="serving",verification_status="verified",
            verification_source="user_entered",calories=calories,protein_g=protein)["food"]["food_id"]
        ledger.add_food_entry(entry_date=day or self.day,meal_category="breakfast",
            food_id=f,quantity=1,logging_source="manual")

    def card(self,response,key):
        return re.search(rb'<section[^>]+data-metric="'+key.encode()+rb'"[^>]*>.*?</section>',response.data,re.S)[0]

    def test_no_food_is_unknown_not_zero(self):
        response=self.client.get("/food")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"No food logged",self.card(response,"calories"))
        self.assertNotIn(b"remaining",self.card(response,"calories"))
        self.assertIn(b"No food logged",self.card(response,"protein"))
        self.assertNotIn(b"remaining",self.card(response,"protein"))
        self.metrics.assert_called_once_with(self.day)

    def test_complete_food_progress_and_destinations(self):
        self.add("Lunch",1200,100)
        response=self.client.get("/food")
        self.assertIn(b"1,200",self.card(response,"calories"))
        self.assertIn(b"600",self.card(response,"calories"))
        self.assertIn(b"750",self.card(response,"calories"))
        self.assertIn(b"30 g remaining",self.card(response,"protein"))
        self.assertIn(b"0 steps",response.data)
        self.assertIn(b"239 lbs",response.data)
        self.assertIn(b"Weight history",response.data)
        self.assertIn(b'id="log-food"',response.data)
        self.assertIn(b'id="food-tools"',response.data)
        self.assertIn(b"Food Library",response.data)
        self.assertIn(b"Restaurant Coach",response.data)
        self.assertIn(b"Enter health",response.data)
        self.assertEqual(response.data.count(b">Edit</a>"),1)

    def test_partial_nutrition_independent(self):
        self.add("Unknown protein",1600,None)
        response=self.client.get("/food")
        self.assertIn(b"200",self.card(response,"calories"))
        self.assertIn(b"350",self.card(response,"calories"))
        self.assertIn(b"Protein unavailable",self.card(response,"protein"))
        self.assertNotIn(b"remaining",self.card(response,"protein"))
        self.add("Known protein",300,50)
        response=self.client.get("/food")
        self.assertIn(b"Within target range",self.card(response,"calories"))
        self.assertIn(b"50",self.card(response,"protein"))
        self.assertIn(b"Known values only",self.card(response,"protein"))
        self.assertNotIn(b"remaining",self.card(response,"protein"))

    def test_above_target_and_yesterday_exact(self):
        self.add("Big meal",2200,150)
        self.add("Yesterday breakfast",300,20,date(2026,12,23))
        response=self.client.get("/food")
        self.assertIn(b"250 kcal above",self.card(response,"calories"))
        self.assertIn(b"Goal met",self.card(response,"protein"))
        response=self.client.get("/?day=2026-12-23")
        self.assertIn(b"Yesterday breakfast",response.data)
        self.assertNotIn(b"Big meal",response.data)
        self.assertNotIn(b"Enter health",response.data)
        self.assertIn(b"2026-12-23",response.data)

    def test_unknown_calories_do_not_block_known_protein_progress(self):
        self.add("Unknown calories",None,65)
        response=self.client.get("/food")
        self.assertIn(b"Calories unavailable",self.card(response,"calories"))
        self.assertNotIn(b"remaining",self.card(response,"calories"))
        self.assertIn(b"65 g remaining",self.card(response,"protein"))
        self.add("Known calories",500,30)
        response=self.client.get("/food")
        self.assertIn(b"500",self.card(response,"calories"))
        self.assertIn(b"Known values only",self.card(response,"calories"))
        self.assertNotIn(b"remaining",self.card(response,"calories"))
        self.assertIn(b"35 g remaining",self.card(response,"protein"))

    def test_missing_metrics_show_no_fake_weight_or_steps(self):
        self.metrics.return_value={}
        response=self.client.get("/food")
        self.assertIn(b"Not recorded",self.card(response,"steps"))
        self.assertIn(b"Not recorded",self.card(response,"weight"))
        self.assertIn(b"Weight history",self.card(response,"weight"))


    def test_startup_has_five_destinations_and_not_the_long_diary(self):
        self.add("Breakfast fixture", 1200, 100)
        response=self.client.get("/")
        self.assertEqual(response.status_code,200)
        for section in ("food","health","exercise","competition","reports"):
            self.assertIn(f'data-home-section="{section}"'.encode(),response.data)
        self.assertIn(b"600",response.data)
        self.assertIn(b"750",response.data)
        self.assertIn(b"100 / 130",response.data)
        self.assertIn(b"0 steps",response.data)
        self.assertNotIn(b"Breakfast fixture",response.data)
        self.assertNotIn(b'id="log-food"',response.data)
        self.assertIn(b'/settings',response.data)
        self.assertIn(b'aria-current="page"',response.data)

    def test_food_has_direct_recipe_and_logging_links(self):
        response=self.client.get("/food")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"Create recipe",response.data)
        self.assertIn(b"Saved Recipes",response.data)
        self.assertIn(b'id="log-food"',response.data)
        self.assertLess(response.data.index(b"Create recipe"),response.data.index(b"Meals logged"))

    def test_exercise_and_settings_have_existing_destinations(self):
        response=self.client.get("/exercise")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"Tower 200",response.data)
        self.assertIn(b"/strength",response.data)
        settings=self.client.get("/settings")
        self.assertEqual(settings.status_code,200)
        self.assertIn(b"/score-settings",settings.data)
        self.assertIn(b"/health/sync",settings.data)

    def test_startup_marks_missing_and_partial_data(self):
        self.metrics.return_value={}
        self.add("Partial",None,35)
        self.add("Known",500,None)
        response=self.client.get("/")
        self.assertIn(b"Known calories",response.data)
        self.assertIn(b"Known protein",response.data)
        self.assertIn(b"Health readings pending",response.data)
        self.assertNotIn(b"remaining",response.data)

    def test_new_destinations_are_private(self):
        anonymous=self.app.test_client()
        for path in ("/","/food","/exercise","/settings"):
            self.assertEqual(anonymous.get(path).status_code,302)

    def test_landing_uses_account_specific_protein_target(self):
        self.add("Sample",500,45)
        with patch("private_web.DAILY_PROTEIN_GOAL_G",90):
            page=self.client.get("/")
        self.assertIn(b"Protein 45 / 90 g",page.data)
        self.assertNotIn(b"45 / 130",page.data)

    def test_read_only_landing_links_resolve_without_write_controls(self):
        app=private_web.create_app(secret="x"*64,password_hash=generate_password_hash("test-pw"),
            today=lambda:self.day,metrics=lambda day:{},secure=False)
        client=app.test_client()
        token=re.search(rb'name="csrf" value="([^"]+)"',client.get("/login").data)[1].decode()
        client.post("/login",data={"csrf":token,"password":"test-pw"})
        response=client.get("/")
        self.assertIn(b'data-home-section="health" href="/reports?view=heart"',response.data)
        self.assertIn(b'data-home-section="competition" href="/leaderboard"',response.data)
        for path in ("/food","/exercise","/settings"):
            self.assertEqual(client.get(path).status_code,200)
        self.assertNotIn(b"Create recipe",client.get("/food").data)
