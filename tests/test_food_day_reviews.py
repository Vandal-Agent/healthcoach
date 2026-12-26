from datetime import date,timedelta
from unittest import TestCase
from food import database,ledger
from food.day_reviews import read_reviewed_food_days, confirm_food_day, review_fingerprint
import test_private_web

class FoodDayReviewTests(TestCase):
    setUp=test_private_web.PrivateWebTests.setUp
    token=test_private_web.PrivateWebTests.token
    login=test_private_web.PrivateWebTests.login

    def test_confirmation_read_only_and_invalid_after_edit(self):
        day=self.day-timedelta(days=1)
        rows,_=read_reviewed_food_days(day,day)
        with database.get_connection(database.DATABASE_PATH) as con:
            self.assertIsNone(con.execute("SELECT name FROM sqlite_master WHERE name='food_day_reviews'").fetchone())
        stamp=review_fingerprint(rows[day])
        confirm_food_day(day,expected_fingerprint=stamp)
        rows,confirmed=read_reviewed_food_days(day,day)
        self.assertIn(day,confirmed)
        self.assertTrue(rows[day][0]["review_confirmed"])
        ledger.update_food_entry(self.yesterday,quantity=1)
        rows,confirmed=read_reviewed_food_days(day,day)
        self.assertNotIn(day,confirmed)
        with self.assertRaises(ValueError):
            confirm_food_day(day,expected_fingerprint=stamp)

    def test_authenticated_web_confirmation_and_patterns_exact_previous_days(self):
        day=self.day-timedelta(days=1)
        self.assertEqual(self.client.get("/patterns").status_code,302)
        self.login()
        page=self.client.get(f"/?day={day}")
        self.assertIn(b"Nothing missing",page.data)
        form=page.data.split(b'action="/food-review/confirm"')[1].split(b"</form>")[0]
        data={key:self.token(type("Response",(),{"data":form})(),key) for key in ("csrf","action","day","fingerprint")}
        ok=self.client.post("/food-review/confirm",data=data)
        self.assertEqual(ok.status_code,303)
        self.assertEqual(self.client.post("/food-review/confirm",data=data).status_code,409)
        self.assertEqual(self.synced,[])
        patterns=self.client.get("/patterns")
        self.assertEqual(patterns.status_code,200)
        self.assertIn(b"Food &amp; habit patterns",patterns.data)
        self.assertIn(b"1 of 28",patterns.data)
        self.assertNotIn(b'data-day="2026-12-24"',patterns.data)
        weekly=self.client.get("/reports?view=weekly")
        self.assertIn(b"Food log reviewed",weekly.data)
        self.assertEqual(ledger.get_daily_totals(day)["calories"],190)

    def test_stale_web_review_after_quantity_change_is_rejected(self):
        day=self.day-timedelta(days=1)
        self.login()
        page=self.client.get(f"/?day={day}")
        form=page.data.split(b'action="/food-review/confirm"')[1].split(b"</form>")[0]
        data={key:self.token(type("Response",(),{"data":form})(),key) for key in ("csrf","action","day","fingerprint")}
        ledger.update_food_entry(self.yesterday,quantity=3)
        self.assertEqual(self.client.post("/food-review/confirm",data=data).status_code,409)
        self.assertNotIn(day,read_reviewed_food_days(day,day)[1])
        self.assertEqual(self.synced,[])

    def test_review_of_low_day_never_enables_deficit_calculation(self):
        from private_web_reports import summarize_day_food,calorie_balance
        day=self.day-timedelta(days=1)
        confirm_food_day(day)
        grouped,_=read_reviewed_food_days(day,day)
        result=summarize_day_food(grouped[day],1500)
        self.assertTrue(result["cal_eligible"])
        self.assertFalse(result["balance_eligible"])
        self.assertEqual(calorie_balance([{**result,"total_burn":2500}])["count"],0)
