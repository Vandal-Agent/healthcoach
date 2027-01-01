from datetime import date, timedelta
import re
from unittest import TestCase
from unittest.mock import patch, Mock
from threading import RLock
from werkzeug.security import generate_password_hash
from tests import test_private_web_together as fixture
from tests.test_private_web_together import BASE, NOW
from private_web import create_app
from food.competition import save_settings, set_checkoff, get_checkoffs, set_sharing, sharing, build_week, week_start

class ScoreboardLayoutTests(TestCase):
    def setUp(self):
        fixture.TogetherTests.setUp(self)
        save_settings(NOW,[{"id":"iv","name":"Liquid IV","days":4,"source":"manual"}],
                      {"steps":12000,"protein":130,"sleep":7},1,1.5)
    def form(self,page,action,key=None,day=None):
        for f in re.findall(rb'<form[^>]*action="'+action.encode()+rb'"[^>]*>.*?</form>',page.data,re.S):
            fields={k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day|key|checked)" value="([^"]+)"',f)}
            if (key is None or fields.get("key")==key) and (day is None or fields.get("day")==str(day)):
                return fields
        self.fail("Expected form not found")
    def test_scoreboard_today_first_and_weekly_details_collapsed(self):
        set_checkoff(NOW,NOW,"home_cardio",True)
        page=self.client.get("/competition",base_url=BASE)
        self.assertEqual(page.status_code,200)
        data=page.data
        self.assertLess(data.index(b'id="today-score"'),data.index(b'id="weekly-scores"'))
        self.assertLess(data.index(b'id="weekly-scores"'),data.index(b'id="weekly-rewards"'))
        today=data.split(b'id="today-score"',1)[1].split(b'</section>',1)[0]
        for label in (b"Meals",b"Protein",b"Steps",b"Sleep",b"Exercise",b"Tracy",b"Trish"):
            self.assertIn(label,today)
        self.assertIn(b"Sharing is off",data)
        self.assertNotIn(b'action="/competition/settings"',data)
        self.assertNotIn(b'action="/competition/sharing"',data)
        self.assertNotIn(b'id="stretching"',data)
        for key in (b"weekly-days",b"weekly-personal-goals",b"workout-tally",b"weekly-progress"):
            self.assertRegex(data,rb'<details[^>]*id="'+key+rb'"[^>]*>')
            tag=re.search(rb'<details[^>]*id="'+key+rb'"[^>]*>',data)[0]
            self.assertNotRegex(tag,rb'\sopen(?:\s|>)')
        self.assertIn(b"Combined",data);self.assertIn(b"Weight",data)
        self.assertIn(b"Pending",data)
        self.assertNotIn(b'action="/competition/check"',today)
    def test_past_corrections_reopen_selected_day_and_current_goals_not_duplicated(self):
        prior=NOW-timedelta(days=1)
        page=self.client.get("/competition?section=days&day="+str(prior),base_url=BASE)
        self.assertRegex(page.data,rb'id="weekly-days"\s+open')
        self.assertRegex(page.data,rb'id="day-'+str(prior).encode()+rb'"\s+open')
        f=self.form(page,"/competition/check","goal:iv",prior)
        result=self.client.post("/competition/check",base_url=BASE,data=f)
        self.assertEqual(result.status_code,303)
        self.assertIn("section=days",result.location)
        self.assertIn("day="+str(prior),result.location)
        self.assertTrue(result.location.endswith("#day-"+str(prior)))
        self.assertIn("goal:iv",get_checkoffs(prior,prior)[prior])
        self.assertEqual(self.client.post("/competition/check",base_url=BASE,data=f).status_code,409)
        self.assertNotIn(('name="day" value="'+str(NOW)+'"><input type="hidden" name="key" value="goal:iv"').encode(),page.data)
    def test_monday_review_and_closed_week_remain_date_scoped(self):
        self.current=date(2027,1,4)
        prior=date(2027,1,3)
        page=self.client.get("/competition?week=2026-12-28&section=days&day="+str(prior),base_url=BASE)
        self.assertEqual(page.status_code,200)
        self.assertNotIn(b'id="today-score"',page.data)
        form=self.form(page,"/competition/check","home_cardio",prior)
        self.assertEqual(self.client.post("/competition/check",base_url=BASE,data=form).status_code,303)
        self.assertIn("home_cardio",get_checkoffs(prior,prior)[prior])
        self.current=date(2027,1,5)
        self.assertEqual(self.client.post("/competition/check",base_url=BASE,data=form).status_code,400)
        closed=self.client.get("/competition?week=2026-12-28",base_url=BASE)
        self.assertIn(b"Closed",closed.data)
        self.assertNotIn(b'action="/competition/check"',closed.data)

    def test_shared_scoreboard_uses_only_consented_scores_not_weight(self):
        own=build_week(week_start(NOW),NOW,self.reader)
        peer={**own,"weight":{"average":124,"count":3,"prior_average":125,"prior_count":3,"loss":1},"burn":None}
        set_sharing(True,False)
        with patch("private_web_competition.fetch_peer",return_value=peer) as fetch:
            p=self.client.get("/competition",base_url=BASE)
            self.assertEqual(p.status_code,200)
            self.assertIn(b"Trish",p.data);self.assertNotIn(b"124 lb",p.data)
            self.assertIn(b"Combined",p.data)
            self.assertIn(b"Tied so far",p.data)
            self.assertNotIn(b">Earned<",p.data)
            fetch.assert_called_once()
        set_sharing(True,True)
        with patch("private_web_competition.fetch_peer",return_value=peer):
            p=self.client.get("/competition",base_url=BASE)
            self.assertIn(b"124 lb",p.data)
    def test_settings_are_separate_authenticated_and_local_only(self):
        self.assertEqual(self.app.test_client().get("/settings/competition",base_url=BASE).status_code,302)
        set_sharing(True,False)
        with patch("private_web_competition.fetch_peer") as peer:
            page=self.client.get("/settings/competition?section=sharing",base_url=BASE)
            self.assertEqual(page.status_code,200)
            self.assertIn(b'action="/competition/settings"',page.data)
            self.assertIn(b'action="/competition/sharing"',page.data)
            self.assertNotIn(b'id="today-score"',page.data)
            peer.assert_not_called()
            f=self.form(page,"/competition/sharing")
            result=self.client.post("/competition/sharing",base_url=BASE,data={**f,"choice":"off"})
            self.assertEqual(result.status_code,303)
            self.assertIn("/settings/competition",result.location)
            self.assertFalse(sharing()["scores"])
        for section in ("sharing","settings"):
            response=self.client.get("/competition?section="+section,base_url=BASE)
            self.assertEqual(response.status_code,302)
            self.assertIn("/settings/competition",response.location)
    def test_canonical_exercise_and_find_links(self):
        exercise=self.client.get("/exercise?section=stretching",base_url=BASE)
        self.assertRegex(exercise.data,rb'id="stretching"\s+open')
        self.assertNotIn(b'#workout-tally',exercise.data)
        legacy=self.client.get("/competition?section=stretching",base_url=BASE)
        self.assertEqual(legacy.status_code,302)
        self.assertIn("/exercise?section=stretching#stretching",legacy.location)
        self.assertIn(b'/exercise?section=stretching#stretching',self.client.get("/find?q=stretching",base_url=BASE).data)
        self.assertIn(b'/competition?section=workouts#workout-tally',self.client.get("/find?q=weekly+workout+tally",base_url=BASE).data)
    def test_health_only_displays_weight_and_sleep_inputs_live_in_one_place(self):
        app=create_app(secret="x"*64,password_hash=generate_password_hash("test-pw"),today=lambda:NOW,
            metrics=lambda d:{"weight":220,"sleep_hours":7},sync=Mock(),mutation_lock=RLock(),
            record_health=Mock(),health_lock=RLock(),report_reader=self.reader,together_config=self.config)
        c=app.test_client()
        csrf=re.search(rb'name="csrf" value="([^"]+)"',c.get("/login",base_url=BASE).data)[1].decode()
        c.post("/login",base_url=BASE,data={"csrf":csrf,"password":"test-pw"})
        health=c.get("/health",base_url=BASE)
        self.assertIn(b"220",health.data)
        self.assertNotIn(b'action="/health/weight"',health.data)
        self.assertNotIn(b'Record sleep or weight',health.data)
        inputs=c.get("/inputs",base_url=BASE)
        self.assertIn(b'action="/health/weight"',inputs.data)
        self.assertIn(b'action="/health/sleep"',inputs.data)
