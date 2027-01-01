from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from werkzeug.security import generate_password_hash

from food import database, finder, ledger, library, pantry, goals
from private_web import create_app


class HealthCalorieBalanceTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        path = Path(stack.enter_context(TemporaryDirectory())) / "food.db"
        for module in (database, finder, ledger, library, pantry, goals):
            stack.enter_context(patch.object(module, "DATABASE_PATH", path))
        database.initialize_database(path)
        self.day = date(2027, 1, 1)
        self.yesterday = self.day - timedelta(days=1)
        self.readings = {
            self.day: {"total_cals": 2400, "active_cals": 600, "dietary_cals": 9999, "weight": 240},
            self.yesterday: {"total_cals": 2100, "active_cals": 450, "dietary_cals": 8888},
        }
        self.receipts = {self.yesterday: {"total_calories"}}
        def metrics(day):
            value = self.readings.get(day)
            if isinstance(value, Exception):
                raise value
            return value or {}
        self.app = create_app(secret="a"*64, password_hash=generate_password_hash("test-password"),
            today=lambda: self.day, metrics=metrics, record_health=lambda *_: self.fail("unexpected write"),
            secure=False, sync_status=lambda: "Last Apple Health sync: today at 3:00 PM Pacific",
            yesterday_sync_status=lambda: "Previous-day activity: Dec 31, 2026 · total received",
            activity_receipts=lambda day: self.receipts.get(day, set()))
        self.app.testing = True
        self.client = self.app.test_client()
        self.assertEqual(self.client.get("/health").status_code, 302)
        form = self.client.get("/login")
        csrf = re.search(rb'name="csrf" value="([^"]+)"', form.data)[1].decode()
        self.client.post("/login", data={"csrf": csrf, "password": "test-password"})

    def food(self, day, meal, kcal):
        ledger.add_quick_calorie_entry(entry_date=day, meal_category=meal, name="Test food", calories=kcal)

    def get(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])
        return response.data

    def panel(self, page, key, end):
        self.assertIn(key, page)
        return page.split(key, 1)[1].split(end, 1)[0]

    def test_same_date_total_not_active_or_sheet_dietary_including_snacks(self):
        self.food(self.day, "breakfast", 1000)
        self.food(self.day, "afternoon snack", 600)
        self.food(self.yesterday, "dinner", 2300)
        before = ledger.list_food_entries(entry_date=self.day)
        page = self.get()
        today = self.panel(page, b'id="calorie-balance-today"', b'</section>')
        yesterday = self.panel(page, b'id="calorie-balance-yesterday"', b'</details>')
        self.assertIn(b"1,600 kcal", today)
        self.assertIn(b"2,400 kcal", today)
        self.assertIn(b"800 kcal", today)
        self.assertIn(b"Estimated deficit", today)
        self.assertIn(b"Provisional", today)
        self.assertIn(b"3:00 PM Pacific", page)
        self.assertIn(b"2,300 kcal", yesterday)
        self.assertIn(b"2,100 kcal", yesterday)
        self.assertIn(b"200 kcal", yesterday)
        self.assertIn(b"Estimated surplus", yesterday)
        self.assertIn(b"Previous-day total burn received", yesterday)
        self.assertNotIn(b"9,999", page)
        self.assertEqual(before, ledger.list_food_entries(entry_date=self.day))

    def test_empty_food_or_missing_burn_does_not_imply_deficit(self):
        self.food(self.yesterday, "lunch", 500)
        self.readings[self.yesterday]["total_cals"] = 0
        page = self.get()
        today = self.panel(page, b'id="calorie-balance-today"', b'</section>')
        yesterday = self.panel(page, b'id="calorie-balance-yesterday"', b'</details>')
        self.assertIn(b"No food logged", today)
        self.assertIn(b"Balance unavailable", today)
        self.assertIn(b"Balance unavailable", yesterday)
        self.assertIn(b"Not recorded", yesterday)
        for part in (today, yesterday):
            self.assertNotIn(b"Estimated deficit", part)
            self.assertNotIn(b"Estimated surplus", part)

    def test_partial_food_and_unconfirmed_yesterday(self):
        self.food(self.yesterday, "breakfast", 1200)
        self.receipts.clear()
        with patch.object(ledger, "list_food_entries", side_effect=lambda *, entry_date:
                [{"calories": 900}, {"calories": None}] if entry_date == self.day else [{"calories": 1200}]):
            page = self.get()
        today = self.panel(page, b'id="calorie-balance-today"', b'</section>')
        yesterday = self.panel(page, b'id="calorie-balance-yesterday"', b'</details>')
        self.assertIn(b"900 kcal", today)
        self.assertIn(b"Known values only", today)
        self.assertIn(b"Balance unavailable", today)
        self.assertIn(b"900 kcal", yesterday)
        self.assertIn(b"Previous-day total burn not confirmed", yesterday)

    def test_equal_intake_and_burn_and_yesterday_reader_failure(self):
        self.food(self.day, "lunch", 2400)
        self.readings[self.yesterday] = RuntimeError("private error")
        page = self.get()
        today = self.panel(page, b'id="calorie-balance-today"', b'</section>')
        yesterday = self.panel(page, b'id="calorie-balance-yesterday"', b'</details>')
        self.assertIn(b"Estimated balance", today)
        self.assertIn(b"0 kcal", today)
        self.assertIn(b"Balance unavailable", yesterday)
        self.assertNotIn(b"private error", page)
