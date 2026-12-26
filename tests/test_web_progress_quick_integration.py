import test_private_web
from unittest import TestCase
from food import ledger, finder


class QuickProgressIntegrationTests(TestCase):
    token = test_private_web.PrivateWebTests.token
    login = test_private_web.PrivateWebTests.login

    def setUp(self):
        test_private_web.PrivateWebTests.setUp(self)
        self.login()
        self.old = "2026-12-23"

    def test_quick_entry_navigation_and_history_progress(self):
        page=self.client.get(f"/add/batch?day={self.old}&meal=lunch")
        self.assertEqual(page.status_code,200)
        self.assertIn(b"/quick-calorie?day=2026-12-23",page.data)
        page=self.client.get(f"/quick-calorie?day={self.old}&meal=lunch")
        self.assertEqual(page.status_code,200)
        data={"csrf":self.token(page,"csrf"),"action":self.token(page,"action"),
              "day":self.old,"meal":"lunch","name":"Estimated roadside lunch",
              "calories":"125","protein":""}
        review=self.client.post("/quick-calorie",data=data)
        self.assertEqual(review.status_code,200)
        data.update(csrf=self.token(review,"csrf"),action=self.token(review,"action"))
        done=self.client.post("/quick-calorie/confirm",data=data,follow_redirects=True)
        self.assertEqual(done.status_code,200)
        self.assertIn(b"Estimated roadside lunch",done.data)
        self.assertIn(b"Estimated calories",done.data)
        self.assertEqual(ledger.get_daily_totals(self.day)["calories"],95)
        self.assertEqual(ledger.get_daily_totals(self.old)["calories"],315)
        self.assertFalse(finder.search_food_locations("Estimated roadside lunch"))
        nutrients=self.client.get(f"/nutrition?day={self.old}")
        self.assertIn(b"Estimated roadside lunch",nutrients.data)
        self.assertIn(b"315 kcal",nutrients.data)
        self.assertIn(b"Partial total",nutrients.data)
        chart=self.client.get("/reports?view=progress&days=7")
        self.assertEqual(chart.status_code,200)
        self.assertIn(b"315",chart.data)
        self.assertIn(b"2026-12-23",chart.data)
        self.assertNotIn(b"2026-12-24",chart.data)
