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
        response=self.client.get("/")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"No food logged",self.card(response,"calories"))
        self.assertNotIn(b"remaining",self.card(response,"calories"))
        self.assertIn(b"No food logged",self.card(response,"protein"))
        self.assertNotIn(b"remaining",self.card(response,"protein"))
        self.metrics.assert_called_once_with(self.day)

    def test_complete_food_progress_and_destinations(self):
        self.add("Lunch",1200,100)
        response=self.client.get("/")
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
        response=self.client.get("/")
        self.assertIn(b"200",self.card(response,"calories"))
        self.assertIn(b"350",self.card(response,"calories"))
        self.assertIn(b"Protein unavailable",self.card(response,"protein"))
        self.assertNotIn(b"remaining",self.card(response,"protein"))
        self.add("Known protein",300,50)
        response=self.client.get("/")
        self.assertIn(b"Within target range",self.card(response,"calories"))
        self.assertIn(b"50",self.card(response,"protein"))
        self.assertIn(b"Known values only",self.card(response,"protein"))
        self.assertNotIn(b"remaining",self.card(response,"protein"))

    def test_above_target_and_yesterday_exact(self):
        self.add("Big meal",2200,150)
        self.add("Yesterday breakfast",300,20,date(2026,12,23))
        response=self.client.get("/")
        self.assertIn(b"250 kcal above",self.card(response,"calories"))
        self.assertIn(b"Goal met",self.card(response,"protein"))
        response=self.client.get("/?day=2026-12-23")
        self.assertIn(b"Yesterday breakfast",response.data)
        self.assertNotIn(b"Big meal",response.data)
        self.assertNotIn(b"Enter health",response.data)
        self.assertIn(b"2026-12-23",response.data)

    def test_unknown_calories_do_not_block_known_protein_progress(self):
        self.add("Unknown calories",None,65)
        response=self.client.get("/")
        self.assertIn(b"Calories unavailable",self.card(response,"calories"))
        self.assertNotIn(b"remaining",self.card(response,"calories"))
        self.assertIn(b"65 g remaining",self.card(response,"protein"))
        self.add("Known calories",500,30)
        response=self.client.get("/")
        self.assertIn(b"500",self.card(response,"calories"))
        self.assertIn(b"Known values only",self.card(response,"calories"))
        self.assertNotIn(b"remaining",self.card(response,"calories"))
        self.assertIn(b"35 g remaining",self.card(response,"protein"))

    def test_missing_metrics_show_no_fake_weight_or_steps(self):
        self.metrics.return_value={}
        response=self.client.get("/")
        self.assertIn(b"Not recorded",self.card(response,"steps"))
        self.assertIn(b"Not recorded",self.card(response,"weight"))
        self.assertIn(b"Weight history",self.card(response,"weight"))
