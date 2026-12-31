from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import re
from werkzeug.security import generate_password_hash
from food import database, finder, ledger, library, pantry, goals
from private_web import create_app


class GameWebTests(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        db=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",db))
        database.initialize_database(db)
        self.day=date(2026,12,29)
        self.metrics=Mock(return_value={"steps":6000,"sleep_hours":7,"weight":239,"active_cals":300})
        self.reader=Mock(return_value={"sheet_available":True,"completed":{"records_by_date":{
            "2026-12-28":{"steps":9000,"active_calories":500,"total_burn":2400,"exercise_minutes":25,"sleep_hours":7},
            "2026-12-29":{"steps":99999,"total_burn":9000}
        }}})
        self.app=create_app(secret="x"*64,password_hash=generate_password_hash("test-pw"),
            today=lambda:self.day,metrics=self.metrics,sync=Mock(),secure=False,report_reader=self.reader)
        self.client=self.app.test_client()
        form=self.client.get("/login")
        token=re.search(rb'name="csrf" value="([^"]+)"',form.data)[1].decode()
        self.client.post("/login",data={"csrf":token,"password":"test-pw"})

    def fields(self, html):
        form=re.search(rb'<form[^>]+action="/workout/complete"[^>]*>.*?</form>',html,re.S)[0]
        return {k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day)" value="([^"]+)"',form)}

    def test_home_game_and_primary_logging(self):
        page=self.client.get("/food")
        self.assertEqual(page.status_code,200)
        self.assertIn(b"Workout of the day",page.data)
        self.assertIn(b"Leaderboard",page.data)
        self.assertLess(page.data.index(b'id="log-food"'),page.data.index(b'id="daily-game"'))
        self.assertIn(b'id="food-tools"',page.data)
        self.metrics.assert_called_once_with(self.day)

    def test_complete_recovery_undo_and_replay(self):
        page=self.client.get("/exercise")
        fields=self.fields(page.data)
        res=self.client.post("/workout/complete",data={**fields,"kind":"recovery"},follow_redirects=True)
        self.assertEqual(res.status_code,200)
        self.assertIn(b"Recovery completed",res.data)
        self.assertEqual(self.client.post("/workout/complete",data={**fields,"kind":"recovery"}).status_code,409)
        undo=self.client.post("/workout/complete",data={**self.fields(res.data),"kind":"undo"},follow_redirects=True)
        self.assertIn(b"Not checked off",undo.data)
        self.assertNotIn(b"Recovery completed",undo.data)

    def test_invalid_day_and_csrf(self):
        fields=self.fields(self.client.get("/exercise").data)
        self.assertEqual(self.client.post("/workout/complete",data={**fields,"day":"2026-12-30","kind":"workout"}).status_code,400)
        self.assertEqual(self.client.post("/workout/complete",data={**fields,"csrf":"bad","kind":"workout"}).status_code,400)
        self.assertEqual(self.client.post("/workout/complete",data={**fields,"kind":"bogus"}).status_code,400)

    def test_leaderboard_excludes_today_and_single_read(self):
        page=self.client.get("/leaderboard")
        self.assertEqual(page.status_code,200)
        self.assertIn(b"Personal leaderboard",page.data)
        self.assertIn(b"9,000",page.data)
        self.assertNotIn(b"99,999",page.data)
        self.assertIn(b"Not enough completed scores",page.data)
        self.reader.assert_called_once_with(self.day,"progress",90)

    def test_private_and_past_cannot_mutate(self):
        self.assertEqual(self.app.test_client().get("/leaderboard").status_code,302)
        self.assertEqual(self.client.post("/workout/complete",data={"day":"2026-12-28","kind":"workout"}).status_code,400)
        previous=self.client.get("/?day=2026-12-28")
        self.assertNotIn(b'action="/workout/complete"',previous.data)

    def test_rank_only_known_completed_days_and_keep_original_food(self):
        day=self.day-timedelta(days=1)
        item=library.add_food_with_nutrition(canonical_name="Sample food",serving_description="1 serving",
            serving_amount=1,serving_unit="serving",verification_status="verified",
            verification_source="user_entered",calories=400,protein_g=50)["food"]["food_id"]
        for meal in ("breakfast","lunch","dinner"):
            ledger.add_food_entry(entry_date=day,meal_category=meal,food_id=item,quantity=1,logging_source="manual")
        from food.daily_workouts import set_workout_completion
        set_workout_completion(day,"workout")
        r=self.client.get("/leaderboard")
        self.assertEqual(r.status_code,200)
        self.assertIn(b"95 / 100",r.data)  # 25 food + 20 protein + 15 steps + 20 workout + 15 sleep
        self.assertIn(b"1 of 7 scores eligible",r.data)
        self.assertEqual(len(ledger.list_food_entries(entry_date=day)),3)

    def test_read_only_mode_never_awards_workout(self):
        app=create_app(secret="x"*64,password_hash=generate_password_hash("test-pw"),
            today=lambda:self.day,metrics=self.metrics,secure=False,report_reader=self.reader)
        client=app.test_client()
        form=client.get("/login")
        token=re.search(rb'name="csrf" value="([^"]+)"',form.data)[1].decode()
        client.post("/login",data={"csrf":token,"password":"test-pw"})
        home=client.get("/exercise")
        self.assertNotIn(b'action="/workout/complete"',home.data)
        token=re.search(rb'name="csrf" value="([^"]+)"',home.data)[1].decode()
        self.assertEqual(client.post("/workout/complete",data={"csrf":token,"day":str(self.day),"kind":"workout"}).status_code,403)

    def test_food_tools_tab_opens_tools_for_selected_day(self):
        r=self.client.get("/?day=2026-12-28")
        self.assertIn(b'id="food-tools"',r.data)
        # Legacy links from older bookmarks still open the same dated tools.
        tools=self.client.get("/?day=2026-12-28&tools=1#food-tools")
        self.assertIn(b'id="food-tools" open',tools.data)
        self.assertIn(b'day=2026-12-28',tools.data)

    def test_leaderboard_shows_step_reference_streak_and_logging_days(self):
        self.reader.return_value={"sheet_available":True,"completed":{"records_by_date":{
            "2026-12-28":{"steps":12000},"2026-12-27":{"steps":13000},
            "2026-12-25":{"steps":15000},"2026-12-24":{"steps":12000}
        }}}
        r=self.client.get("/leaderboard")
        self.assertIn(b"Longest step-goal streak",r.data)
        self.assertIn(b"2 days",r.data)
        self.assertIn(b"0 food logging days",r.data)

    def test_unavailable_tracker_shows_record_coverage_not_zero(self):
        self.reader.return_value={"sheet_available":False}
        page=self.client.get("/leaderboard")
        self.assertIn(b"Step streak unavailable",page.data)
        self.assertIn(b"Some records are unavailable",page.data)
