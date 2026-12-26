from datetime import timedelta
import test_private_web
from unittest import TestCase
from food import ledger, library


class NutritionHistoryIntegrationTests(TestCase):
    token = test_private_web.PrivateWebTests.token
    login = test_private_web.PrivateWebTests.login

    def setUp(self):
        test_private_web.PrivateWebTests.setUp(self)
        self.login()
        self.past = self.day - timedelta(days=12)
        self.past_food = library.add_food_with_nutrition(
            canonical_name="Historical beans", serving_description="1 cup",
            serving_amount=1, serving_unit="serving",
            verification_status="verified", verification_source="user_label",
            calories=200, protein_g=12, carbohydrates_g=32, fat_g=1,
            fiber_g=10, sugar_g=0, sodium_mg=240,
        )["food"]["food_id"]
        self.past_entry = ledger.add_food_entry(entry_date=self.past, meal_category="dinner",
            food_id=self.past_food, quantity=1, logging_source="manual")["food_entry_id"]

    def test_historical_dashboard_links_to_exact_date_nutrition(self):
        page = self.client.get(f"/?day={self.past}")
        self.assertEqual(page.status_code,200)
        self.assertIn(f"/nutrition?day={self.past}".encode(),page.data)
        self.assertIn(b"Historical beans",page.data)
        self.assertNotIn(b"Test apple",page.data)
        self.assertIn(b"/history",page.data)
        report = self.client.get(f"/nutrition?day={self.past}&nutrient=calories")
        self.assertEqual(report.status_code,200)
        self.assertIn(b"Historical beans",report.data)
        self.assertNotIn(b"Test apple",report.data)
        self.assertIn(f"/?day={self.past}".encode(),report.data)
        self.assertIn(b"200",report.data)

    def test_historical_edit_reflected_in_nutrition_only_on_selected_date(self):
        path = f"/entry/{self.past_entry}?day={self.past}"
        form = self.client.get(path)
        result = self.client.post(path, data={"csrf":self.token(form,"csrf"),
             "action":self.token(form,"action"), "operation":"edit",
             "meal":"lunch","quantity":"2"})
        self.assertEqual(result.status_code,303)
        self.assertIn(f"day={self.past}",result.location)
        report = self.client.get(f"/nutrition?day={self.past}&nutrient=calories")
        self.assertEqual(report.status_code,200)
        self.assertIn(b"400",report.data)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(ledger.get_daily_totals(self.past)["calories"],400)
        self.assertEqual(self.synced,[self.past])

    def test_reports_navigation_and_future_rejected(self):
        reports = self.client.get("/reports")
        self.assertEqual(reports.status_code,200)
        self.assertIn(b"/nutrition",reports.data)
        self.assertIn(b"/history",reports.data)
        future = self.day+timedelta(days=1)
        self.assertEqual(self.client.get(f"/nutrition?day={future}").status_code,400)
        self.assertEqual(self.client.get(f"/?day={future}").status_code,400)
