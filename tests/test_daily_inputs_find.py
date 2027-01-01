from unittest import TestCase
from datetime import timedelta
from unittest.mock import patch, Mock
from threading import RLock
from werkzeug.security import generate_password_hash
from private_web import create_app
import re
from food.competition import save_settings, get_checkoffs
from tests import test_private_web_together as fixture
from tests.test_private_web_together import BASE, NOW

class NavigationTests(TestCase):
    def setUp(self):
        fixture.TogetherTests.setUp(self)
        self.readings={"steps":12000,"sleep_hours":7,"weight":220}
        def record(day,kind,value):
            self.readings["weight" if kind=="weight" else "sleep_hours"]=float(value) if kind=="weight" else 7.5
            return True,"Saved."
        self.record=Mock(side_effect=record)
        self.app=create_app(secret="x"*64,password_hash=generate_password_hash("test-pw"),today=lambda:self.current,
            metrics=lambda d:dict(self.readings),sync=Mock(),mutation_lock=RLock(),
            record_health=self.record,health_lock=RLock(),report_reader=self.reader,together_config=self.config,
            body_composition_reader=lambda:{})
        self.client=self.app.test_client()
        csrf=re.search(rb'name="csrf" value="([^"]+)"',self.client.get("/login",base_url=BASE).data)[1].decode()
        self.client.post("/login",base_url=BASE,data={"csrf":csrf,"password":"test-pw"})
        save_settings(NOW,[{"id":"iv","name":"Liquid IV","days":4,"source":"manual"}],{"steps":12000,"protein":130,"sleep":7},1,1.5)

    def test_daily_inputs_own_checkoff_and_return(self):
        with patch("private_web_competition.fetch_peer") as peer:
            page=self.client.get("/inputs",base_url=BASE)
            self.assertEqual(page.status_code,200)
            self.assertIn(b"Liquid IV",page.data)
            self.assertLess(page.data.index(b"Personal goals"),page.data.index(b"Record workout"))
            form=re.search(rb'<form[^>]*action="/competition/check"[^>]*>.*?</form>',page.data,re.S)[0]
            values={k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day|key|checked|return_to)" value="([^"]+)"',form)}
            self.assertEqual(values["key"],"goal:iv")
            bad=self.client.post("/competition/check",base_url=BASE,data={**values,"csrf":"bad"})
            self.assertEqual(bad.status_code,400)
            saved=self.client.post("/competition/check",base_url=BASE,data=values)
            self.assertEqual(saved.status_code,303)
            self.assertTrue(saved.location.endswith("/inputs#personal-goals"))
            self.assertIn("goal:iv",get_checkoffs(NOW,NOW)[NOW])
            self.assertEqual(self.client.post("/competition/check",base_url=BASE,data=values).status_code,409)
            self.assertIn(b'aria-pressed="true"',self.client.get("/inputs",base_url=BASE).data)
            self.assertIn(b'1 of 1',self.client.get("/",base_url=BASE).data)
            peer.assert_not_called()

    def test_home_hub_and_log_destinations(self):
        page=self.client.get("/",base_url=BASE)
        self.assertIn(b'data-home-section="inputs" href="/inputs"',page.data)
        self.assertIn(b'data-home-section="food" href="/log-food"',page.data)
        self.assertIn(b'href="/food/tools"',page.data)
        for path in ("/inputs","/log-food","/food/tools","/find"):
            self.assertEqual(self.app.test_client().get(path,base_url=BASE).status_code,302)
        log=self.client.get("/log-food",base_url=BASE)
        self.assertIn(b"Breakfast",log.data);self.assertIn(b"/add/batch",log.data)
        self.assertNotIn(b"Meals logged",log.data)
        hub=self.client.get("/food/tools",base_url=BASE)
        for name in (b"Create recipe",b"Saved Recipes",b"Pantry",b"Food Library",b"Manage favorites",b"Today's diary",b"Restaurant Coach"):
            self.assertIn(name,hub.data)
        self.assertIn(b'id="log-food"',self.client.get("/food",base_url=BASE).data)

    def test_find_matches_parts_aliases_and_local_goal(self):
        page=self.client.get("/find?q=BoDy",base_url=BASE)
        self.assertEqual(page.status_code,200)
        for word in (b"Lean body mass",b"Body fat",b"Body composition",b"Bodyweight"):
            self.assertIn(word,page.data)
        self.assertNotIn(b"Liquid IV",page.data)
        self.assertIn(b'Liquid IV',self.client.get("/find?q=quid",base_url=BASE).data)
        self.assertNotIn(b"Trish",self.client.get("/find?q=quid",base_url=BASE).data)
        self.assertIn(b"No matching tools",self.client.get("/find?q=zzzz-no-match",base_url=BASE).data)

    def test_manual_health_reuses_validate_and_returns_to_inputs(self):
        page=self.client.get("/inputs",base_url=BASE)
        self.assertEqual(page.status_code,200)
        form=re.search(rb'<form[^>]*action="/health/weight"[^>]*>.*?</form>',page.data,re.S)[0]
        fields={k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day|return_to)" value="([^"]+)"',form)}
        self.assertEqual(self.client.post("/health/weight",base_url=BASE,data={**fields,"value":"0"}).status_code,400)
        self.record.assert_not_called()
        result=self.client.post("/health/weight",base_url=BASE,data={**fields,"value":"219.5"})
        self.assertEqual(result.status_code,303)
        self.assertTrue(result.location.endswith("/inputs#weight-entry"))
        self.record.assert_called_once_with(NOW,"weight",219.5)
        self.assertEqual(self.client.post("/health/weight",base_url=BASE,data={**fields,"value":"219.5"}).status_code,409)


    def workout_forms(self, page):
        forms=re.findall(rb'<form[^>]*action="/competition/check"[^>]*>.*?</form>',page.data,re.S)
        return [{k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day|key|checked|return_to)" value="([^"]+)"',form)} for form in forms]

    def test_home_and_inputs_link_to_one_workout_screen(self):
        home=self.client.get("/",base_url=BASE)
        inputs=self.client.get("/inputs",base_url=BASE)
        self.assertIn(b'data-home-section="exercise" href="/exercise"',home.data)
        self.assertRegex(inputs.data,rb'href="/exercise"[^>]*>Record workout')
        self.assertEqual([f["key"] for f in self.workout_forms(inputs)],["goal:iv"])
        legacy=self.client.get("/inputs?section=workout",base_url=BASE)
        self.assertEqual(legacy.status_code,302)
        self.assertTrue(legacy.location.endswith("/exercise#workout"))
        find=self.client.get("/find?q=record+workout",base_url=BASE)
        self.assertIn(b'href="/exercise#workout"',find.data)
        self.assertNotIn(b'/inputs?section=workout',find.data)

    def test_current_workouts_use_existing_account_checkoffs(self):
        with patch("private_web_competition.fetch_peer") as peer:
            page=self.client.get("/exercise",base_url=BASE)
            self.assertEqual(page.status_code,200)
            self.assertLess(page.data.index(b"Record today's workout"),page.data.index(b"Workout plans"))
            forms=self.workout_forms(page)
            self.assertEqual({f["key"] for f in forms},{"home_cardio","home_flexibility","kroc_cardio","kroc_strength","kroc_flexibility"})
            self.assertIn(b'/strength?day=',page.data)
            self.assertNotIn(b'value="home_strength"',page.data)
            self.assertTrue(all(f["return_to"]=="exercise" for f in forms))
            form=next(f for f in forms if f["key"]=="home_cardio")
            self.assertEqual(self.client.post("/competition/check",base_url=BASE,data={**form,"csrf":"bad"}).status_code,400)
            self.assertEqual(self.client.post("/competition/check",base_url=BASE,data={**form,"key":"home_strength"}).status_code,409)
            # A failed action binding may consume the token, so reload before the valid save.
            page=self.client.get("/exercise",base_url=BASE)
            form=next(f for f in self.workout_forms(page) if f["key"]=="home_cardio")
            saved=self.client.post("/competition/check",base_url=BASE,data=form)
            self.assertEqual(saved.status_code,303)
            self.assertTrue(saved.location.endswith("/exercise#workout"))
            self.assertIn("home_cardio",get_checkoffs(NOW,NOW)[NOW])
            self.assertEqual(self.client.post("/competition/check",base_url=BASE,data=form).status_code,409)
            inputs=self.client.get("/inputs",base_url=BASE)
            self.assertIn(b"Recorded today",inputs.data)
            exercise=self.client.get("/exercise",base_url=BASE)
            self.assertEqual(next(f for f in self.workout_forms(exercise) if f["key"]=="home_cardio")["checked"],"no")
            first=self.client.get("/",base_url=BASE)
            self.assertIn(b"Workout recorded today",first.data)
            extra=next(f for f in self.workout_forms(exercise) if f["key"]=="kroc_flexibility")
            self.assertEqual(self.client.post("/competition/check",base_url=BASE,data=extra).status_code,303)
            self.assertEqual(get_checkoffs(NOW,NOW)[NOW],{"home_cardio","kroc_flexibility"})
            score=rb'Today [^<]+ / 100'
            self.assertEqual(re.search(score,first.data)[0],re.search(score,self.client.get("/",base_url=BASE).data)[0])
            peer.assert_not_called()

    def test_competition_today_links_to_exercise_and_past_correction_stays(self):
        page=self.client.get("/competition",base_url=BASE)
        self.assertIn(b'href="/exercise"',page.data)
        forms=self.workout_forms(page)
        self.assertFalse(any(f["day"]==str(NOW) and not f["key"].startswith("goal:") for f in forms))
        past=NOW-timedelta(days=1)
        form=next(f for f in forms if f["day"]==str(past) and f["key"]=="kroc_cardio")
        result=self.client.post("/competition/check",base_url=BASE,data=form)
        self.assertEqual(result.status_code,303)
        self.assertTrue(result.location.endswith("#day-"+str(past)))
        self.assertIn("kroc_cardio",get_checkoffs(past,past)[past])
        prior=self.client.get("/exercise?day="+str(past),base_url=BASE)
        self.assertEqual(prior.status_code,200)
        self.assertEqual(self.workout_forms(prior),[])


    def test_tower_completion_on_exercise_and_read_only_access(self):
        page=self.client.get("/strength?day="+str(NOW),base_url=BASE)
        form=re.search(rb'<form[^>]*action="/strength"[^>]*>.*?</form>',page.data,re.S)[0]
        fields={k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day)" value="([^"]+)"',form)}
        result=self.client.post("/strength",base_url=BASE,data={**fields,"kind":"finish","resistance-chest-press":"Gray","rep-chest-press-1":"10"})
        self.assertEqual(result.status_code,303)
        exercise=self.client.get("/exercise",base_url=BASE)
        self.assertIn("☑ Strength ›".encode(),exercise.data)
        self.assertIn(b"Recorded today",self.client.get("/inputs",base_url=BASE).data)
        self.assertNotIn("home_strength",get_checkoffs(NOW,NOW).get(NOW,set()))
        read_only=create_app(secret="y"*64,password_hash=generate_password_hash("other"),today=lambda:NOW,metrics=lambda d:{},secure=False,together_config=self.config)
        c=read_only.test_client()
        csrf=re.search(rb'name="csrf" value="([^"]+)"',c.get("/login").data)[1].decode()
        c.post("/login",data={"csrf":csrf,"password":"other"})
        readonly_page=c.get("/exercise")
        self.assertEqual(readonly_page.status_code,200)
        self.assertEqual(self.workout_forms(readonly_page),[])
        csrf=re.search(rb'name="csrf" value="([^"]+)"',readonly_page.data)[1].decode()
        self.assertEqual(c.post("/competition/check",data={"csrf":csrf}).status_code,403)

    def test_find_browse_and_read_only_capabilities(self):
        browse=self.client.get("/find",base_url=BASE)
        self.assertEqual(browse.status_code,200)
        for group in (b"Daily Inputs",b"Food",b"Health",b"Exercise",b"Competition",b"Reports",b"Settings"):
            self.assertIn(group,browse.data)
        readonly=create_app(secret="y"*64,password_hash=generate_password_hash("other"),today=lambda:NOW,
                            metrics=lambda d:{},secure=False)
        c=readonly.test_client()
        csrf=re.search(rb'name="csrf" value="([^"]+)"',c.get("/login").data)[1].decode()
        c.post("/login",data={"csrf":csrf,"password":"other"})
        page=c.get("/find")
        self.assertEqual(page.status_code,200)
        self.assertNotIn(b"Create recipe",page.data)
        self.assertNotIn(b"Record weight",page.data)
        self.assertNotIn(b"Log from photo",page.data)
        self.assertNotIn(b"Liquid IV",page.data)
        self.assertEqual(c.get("/inputs").status_code,200)
        self.assertEqual(c.get("/food/tools").status_code,200)
