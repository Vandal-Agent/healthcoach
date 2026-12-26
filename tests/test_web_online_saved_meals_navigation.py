from unittest import TestCase
import test_private_web


class OnlineSavedMealsNavigationTests(TestCase):
    token = test_private_web.PrivateWebTests.token
    login = test_private_web.PrivateWebTests.login

    def setUp(self):
        test_private_web.PrivateWebTests.setUp(self)
        self.login()
        self.old = "2026-12-23"

    def test_log_picker_online_and_saved_meal_links_keep_exact_day_and_meal(self):
        for route in ("add", "add/batch"):
            response = self.client.get(f"/{route}?day={self.old}&meal=lunch")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"/online-food?day=2026-12-23&amp;meal=lunch", response.data)
            self.assertIn(b"/saved-meals?day=2026-12-23&amp;meal=lunch", response.data)

    def test_typed_search_and_diary_meal_save_links(self):
        response = self.client.get(f"/typed-food?day={self.old}&meal=lunch")
        self.assertIn(b"/online-food?day=2026-12-23&amp;meal=lunch", response.data)
        response = self.client.get(f"/?day={self.old}")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"/saved-meals?day=2026-12-23", response.data)
        self.assertIn(b"/saved-meals/new?day=2026-12-23", response.data)

    def test_both_tools_open_with_existing_authenticated_app(self):
        for route in ("online-food", "saved-meals"):
            self.assertEqual(self.client.get(f"/{route}?day={self.old}&meal=lunch").status_code,200)
