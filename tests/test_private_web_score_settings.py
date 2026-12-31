from datetime import date, timedelta
import re
from unittest import TestCase
import test_private_web_game as game_tests

class ScoreSettingsTests(TestCase):
    setUp = game_tests.GameWebTests.setUp
    def fields(self, html):
        form=re.search(rb'<form[^>]+action="/score-settings"[^>]*>.*?</form>',html,re.S)[0]
        return {k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day)" value="([^"]+)"',form)}

    def test_settings_link_on_home(self):
        r=self.client.get("/settings")
        self.assertIn(b"/score-settings",r.data)

    def test_versioned_targets_and_replay(self):
        page=self.client.get("/score-settings")
        self.assertEqual(page.status_code,200)
        self.assertIn(b"2026-12-30",page.data)
        fields=self.fields(page.data)
        payload={**fields,"protein":"100","steps":"6000","sleep":"8"}
        r=self.client.post("/score-settings",data=payload,follow_redirects=True)
        self.assertEqual(r.status_code,200)
        self.assertIn(b"2026-12-30",r.data)
        self.assertEqual(self.client.post("/score-settings",data=payload).status_code,409)
        from food.score_targets import load_targets_for_day
        self.assertEqual(load_targets_for_day(self.day)["steps"],12000)
        self.assertEqual(load_targets_for_day(self.day+timedelta(days=1))["steps"],6000)
        self.day+=timedelta(days=1)
        page=self.client.get("/exercise")
        self.assertIn(b"6,000 steps scoring reference",page.data)
        previous=self.client.get("/?day=2026-12-29")
        self.assertIn(b"12,000 steps scoring reference",previous.data)

    def test_settings_missing_csrf_future_and_invalid(self):
        f=self.fields(self.client.get("/score-settings").data)
        valid={**f,"protein":"130","steps":"12000","sleep":"7"}
        self.assertEqual(self.client.post("/score-settings",data={**valid,"csrf":"bad"}).status_code,400)
        self.assertEqual(self.client.post("/score-settings",data={**valid,"day":"2026-12-28"}).status_code,400)
        self.assertEqual(self.client.post("/score-settings",data={**valid,"steps":"50000"}).status_code,400)
        self.assertEqual(self.app.test_client().get("/score-settings").status_code,302)

    def test_identical_leaderboard_and_telegram_score_with_historical_targets(self):
        from unittest.mock import patch
        from food import database, ledger, library
        from food.score_targets import DEFAULT_TARGETS, save_targets
        from food.daily_workouts import set_workout_completion
        with patch("logging.basicConfig"):
            import app
        day=self.day-timedelta(days=1)
        save_targets(effective_day=day,targets={"protein":100,"steps":6000,"sleep":7},
                     expected=DEFAULT_TARGETS,today=day-timedelta(days=1))
        food=library.add_food_with_nutrition(canonical_name="Sample protein",serving_description="1 serving",
            serving_amount=1,serving_unit="serving",verification_status="verified",verification_source="user_entered",
            calories=300,protein_g=40)["food"]["food_id"]
        for meal in ("breakfast","lunch","dinner"):
            ledger.add_food_entry(entry_date=day,meal_category=meal,food_id=food,quantity=1,logging_source="manual")
        set_workout_completion(day,"workout")
        with patch("private_web_reports.make_reports_reader",return_value=self.reader):
            recap=app.build_morning_game_recap(self.day)
        self.assertIn("Yesterday: 100/100 points",recap)
        self.assertIn(b"100 / 100",self.client.get("/leaderboard").data)
        self.assertEqual(len(ledger.list_food_entries(entry_date=day)),3)

    def test_stale_settings_form_cannot_replace_other_save(self):
        first=self.fields(self.client.get("/score-settings").data)
        second=self.fields(self.client.get("/score-settings").data)
        self.assertEqual(self.client.post("/score-settings",data={**first,"protein":"130","steps":"7000","sleep":"7"}).status_code,303)
        self.assertEqual(self.client.post("/score-settings",data={**second,"protein":"130","steps":"8000","sleep":"7"}).status_code,409)

    def test_unavailable_targets_do_not_rank_using_defaults(self):
        from unittest.mock import patch
        with patch("food.game_history.load_targets_for_range",side_effect=OSError("offline")):
            page=self.client.get("/leaderboard")
        self.assertIn(b"Some records are unavailable",page.data)
        self.assertIn(b"Not enough completed scores",page.data)
        with patch("private_web_game.load_targets_for_day",side_effect=OSError("offline")):
            home=self.client.get("/exercise")
        self.assertIn(b"Pending: scoring references unavailable",home.data)
