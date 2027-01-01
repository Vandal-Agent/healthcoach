from tests import test_private_web_together as fixture
from tests.test_private_web_together import BASE, INTERNAL, TOKEN, WEEK, NOW
from unittest import TestCase
from food.competition import sharing, set_sharing, load_settings, get_checkoffs
from datetime import timedelta
import re
from unittest.mock import patch

class CompetitionTests(TestCase):
    def setUp(self):
        fixture.TogetherTests.setUp(self)
    # Reuse the authenticated fixture, test both routes with real Flask sessions.
    def get_form(self, url, action):
        page=self.client.get(url,base_url=BASE)
        self.assertEqual(page.status_code,200,page.data)
        f=re.search(rb'<form[^>]*action="'+action.encode()+rb'"[^>]*>.*?</form>',page.data,re.S)[0]
        return {k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action|day|key|checked|week)" value="([^"]+)"',f)}
    def test_competition_session_and_new_consent(self):
        self.assertEqual(self.app.test_client().get("/competition",base_url=BASE).status_code,302)
        self.assertIn(b"/competition",self.client.get("/",base_url=BASE).data)
        self.assertIn(b"Competition",self.client.get("/competition",base_url=BASE).data)
        self.assertTrue(self.client.get("/together",base_url=BASE).location.endswith("/competition"))
        self.assertFalse(sharing()["scores"])
        url="/internal/competition?week="+WEEK
        c=self.app.test_client(); headers={"Authorization":"Bearer "+TOKEN}
        self.assertEqual(c.get(url,base_url=INTERNAL).status_code,401)
        self.assertEqual(c.get(url,base_url=INTERNAL,headers=headers).status_code,403)
        set_sharing(True,False)
        self.assertEqual(c.get(url,base_url=BASE,headers=headers).status_code,403)
        res=c.get(url,base_url=INTERNAL,headers=headers)
        self.assertEqual(res.status_code,200,res.data)
        self.assertIsNone(res.json["weight"])
        self.assertIsNone(res.json["burn"])
        self.assertNotIn(b"234",res.data)
    def test_competition_reads_real_completed_day_report(self):
        """Competition must use a period supported by the actual report builder."""
        from datetime import date
        from types import SimpleNamespace
        from private_web_reports import make_reports_reader
        from food.competition import save_settings
        with patch("logging.basicConfig"):
            import app as bot_app
        self.current=date(2026,12,30)
        save_settings(self.current,[],{"protein":130,"steps":12000,"sleep":7},1,1.5)
        rows=[]
        for d,weight in ((21,235),(22,235),(23,235),(28,234),(29,234),(30,234)):
            # Today's sleep is deliberately absent; past readings remain present.
            rows.append([f"12/{d}/2026 05:00 PM","12000","2400","500","" if d==30 else "7:00",
                         "",str(weight),"","",""]+[""]*10)
        def sheet(reference_date,days_back):
            return [row for row in rows if reference_date-timedelta(days=days_back)
                    <=bot_app.parse_row_date(row)<=reference_date]
        bot=SimpleNamespace(get_recent_rows_read_only=sheet,
                            build_completed_day_report_data=bot_app.build_completed_day_report_data)
        self.reader.side_effect=make_reports_reader(bot)
        set_sharing(True,True)
        response=self.app.test_client().get("/internal/competition?week="+WEEK,base_url=INTERNAL,
                                             headers={"Authorization":"Bearer "+TOKEN})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json["days"][2]["parts"][2:4],[12.5,None])
        self.assertEqual(response.json["days"][1]["parts"][2:4],[12.5,12.5])
        self.assertEqual(response.json["weight"]["loss"],1)
        with patch("private_web_competition.fetch_peer",return_value=None):
            page=self.client.get("/competition",base_url=BASE)
            self.assertEqual(page.status_code,200)
            self.assertRegex(page.data,rb'Steps <small>/ 12.5</small></th><td>12.5</td>')
            self.assertRegex(page.data,rb'Sleep <small>/ 12.5</small></th><td>Pending</td>')

    def test_sharing_settings_are_accessible_without_cluttering_scoreboard(self):
        page=self.client.get("/competition",base_url=BASE)
        self.assertEqual(page.status_code,200)
        self.assertLess(page.data.index(b'/settings/competition?section=sharing#sharing'),page.data.index(b'id="weekly-scores"'))
        self.assertNotIn(b'action="/competition/sharing"',page.data)
        preferences=self.client.get("/settings/competition?section=sharing",base_url=BASE)
        self.assertEqual(preferences.status_code,200)
        self.assertIn(b'action="/competition/sharing"',preferences.data)
        self.assertRegex(preferences.data,rb'id="sharing"\s+open')

    def test_own_checkoffs_with_csrf(self):
        f=self.get_form("/exercise","/competition/check")
        self.assertEqual(self.client.post("/competition/check",base_url=BASE,data={**f,"csrf":"wrong"}).status_code,400)
        self.assertEqual(self.client.post("/competition/check",base_url=BASE,data=f).status_code,303)
        self.assertTrue(get_checkoffs(NOW,NOW).get(NOW))
        self.assertEqual(self.client.post("/competition/check",base_url=BASE,data=f).status_code,409)
    def test_settings_and_manual_goal(self):
        f=self.get_form("/settings/competition","/competition/settings")
        res=self.client.post("/competition/settings",base_url=BASE,data={**f,"name-0":"Liquid IV","days-0":"4","source-0":"manual","protein":"100","steps":"8000","sleep":"7","pizza_loss":"1","higher_loss":"1.5"})
        self.assertEqual(res.status_code,303,res.data)
        self.assertEqual(load_settings(NOW-timedelta(days=NOW.weekday()))["goals"][0]["name"],"Liquid IV")
        self.assertIn(b"Liquid IV",self.client.get("/competition",base_url=BASE).data)

    def test_separate_account_and_peer_payload(self):
        import json
        from food import database, finder, ledger, library, pantry, goals
        from food.competition import save_settings, set_checkoff, build_week, week_start
        from private_web_competition import fetch_peer
        from private_web_together import TogetherConfig
        from contextlib import ExitStack
        from werkzeug.security import generate_password_hash
        from private_web import create_app
        from threading import RLock
        from unittest.mock import Mock
        second=self.path.with_name("trish.db")
        database.initialize_database(second)
        save_settings(NOW,[{"id":"mine","name":"My private goal","days":4,"source":"manual"}],{"protein":130,"steps":12000,"sleep":7},1,1.5)
        set_checkoff(NOW,NOW,"goal:mine",True)
        with ExitStack() as stack:
            for m in (database,finder,ledger,library,pantry,goals):
                stack.enter_context(patch.object(m,"DATABASE_PATH",second))
            self.assertFalse(sharing()["scores"])
            save_settings(NOW,[{"id":"hers","name":"Her own goal","days":7,"source":"manual"}],{"protein":90,"steps":6000,"sleep":7},1,1.5)
            set_sharing(True,True)
            set_checkoff(NOW,NOW,"goal:hers",True)
            app=create_app(secret="y"*64,password_hash=generate_password_hash("other"),today=lambda:NOW,
               metrics=lambda d:{},sync=Mock(),mutation_lock=RLock(),
               report_reader=lambda *a:{"sheet_available":True,"completed":{"records_by_date":{str(NOW):{"steps":6000,"sleep_hours":7,"weight":124}}}},
               together_config=TogetherConfig("Trish","Tracy","healthcoach.tcpbotlab.com",5080,TOKEN))
            c=app.test_client()
            self.assertEqual(c.get("/internal/competition?week="+WEEK,base_url="http://healthcoach-trish.tcpbotlab.com",headers={"Authorization":"Bearer "+'x'*48}).status_code,401)
            peer=c.get("/internal/competition?week="+WEEK,base_url="http://healthcoach-trish.tcpbotlab.com",headers={"Authorization":"Bearer "+TOKEN})
            self.assertEqual(peer.status_code,200)
            self.assertEqual(peer.json["goals"][0]["name"],"Her own goal")
            self.assertEqual(peer.json["weight"]["average"],124)
            self.assertIsNone(peer.json["burn"])
            self.assertNotIn(b"My private goal",peer.data)
        self.assertEqual(get_checkoffs(NOW,NOW)[NOW],{"goal:mine"})
        self.assertFalse(sharing()["scores"])
        set_sharing(True,True)
        with patch("private_web_competition.fetch_peer",return_value=peer.json):
            p=self.client.get("/competition",base_url=BASE)
            self.assertEqual(p.status_code,200)
            self.assertIn(b"Her own goal",p.data)
            self.assertIn(b"124",p.data)
            self.assertNotIn(b'value="goal:hers"',p.data)
        # A peer response with unapproved private data or oversized data is rejected.
        with patch("private_web_competition.requests.Session") as session:
            res=session.return_value.__enter__.return_value.get.return_value.__enter__.return_value
            res.status_code=200
            res.raw.read.return_value=json.dumps({**peer.json,"food_diary":[123]}).encode()
            self.assertIsNone(fetch_peer(self.config,week_start(NOW),NOW))
            res.raw.read.return_value=b"x"*24577
            self.assertIsNone(fetch_peer(self.config,week_start(NOW),NOW))
            res.raw.read.return_value=peer.data
            self.assertEqual(fetch_peer(self.config,week_start(NOW),NOW),peer.json)
            self.assertFalse(session.return_value.__enter__.return_value.trust_env)

    def test_home_navigation_reuses_own_competition_score_and_links(self):
        from food.competition import set_checkoff
        set_checkoff(self.current,self.current,"home_cardio",True)
        with patch("private_web_competition.fetch_peer") as fetch:
            page=self.client.get("/",base_url=BASE)
            self.assertEqual(page.status_code,200)
            self.assertIn(b'Today 75 / 100',page.data)
            self.assertIn(b'Workout recorded today',page.data)
            self.assertNotIn(b'Trish',page.data)
            exercise=self.client.get("/exercise",base_url=BASE)
            self.assertEqual(exercise.status_code,200)
            self.assertIn(b'/exercise?section=stretching#stretching',exercise.data)
            self.assertNotIn(b'#workout-tally',exercise.data)
            self.assertIn(b'id="workout"',exercise.data)
            settings=self.client.get("/settings",base_url=BASE)
            self.assertIn(b'/settings/competition?section=settings#settings',settings.data)
            self.assertIn(b'/settings/competition?section=sharing#sharing',settings.data)
            fetch.assert_not_called()
            for section in ("stretching","settings","sharing"):
                response=self.client.get("/competition?section="+section,base_url=BASE,follow_redirects=True)
                self.assertRegex(response.data,rb'id="'+section.encode()+rb'"\s+open')
