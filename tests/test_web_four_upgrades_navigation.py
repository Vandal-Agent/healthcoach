"""Navigation for the four independent enhancements, without altering logging."""
from unittest import TestCase
from food import ledger
import test_private_web

class FourUpgradeNavigationTests(TestCase):
    setUp=test_private_web.PrivateWebTests.setUp
    token=test_private_web.PrivateWebTests.token
    login=test_private_web.PrivateWebTests.login

    def test_home_reports_and_meal_paths(self):
        self.login()
        before=ledger.list_food_entries(entry_date=self.day)
        home=self.client.get("/food")
        self.assertIn(b"/health/sync",home.data)
        self.assertIn(b"/scan-barcode",home.data)
        reports=self.client.get("/reports")
        self.assertIn(b"/reports/weight-check-in",reports.data)
        self.assertIn(b"/health/sync",reports.data)
        add=self.client.get("/add?day=2026-12-23&meal=lunch")
        self.assertIn(b"/scan-barcode?day=2026-12-23&amp;meal=lunch",add.data)
        results=self.client.post("/add",data={"csrf":self.token(add,"csrf"),"day":"2026-12-23",
                                               "meal":"lunch","query":"Test apple"})
        self.assertIn(b"/food-alias/",results.data)
        self.assertEqual(ledger.list_food_entries(entry_date=self.day),before)
        self.assertEqual(self.synced,[])
