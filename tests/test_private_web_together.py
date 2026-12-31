from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import ExitStack
from threading import RLock
from unittest import TestCase
from unittest.mock import patch, Mock
import re
from werkzeug.security import generate_password_hash

from food import database,finder,ledger,library,pantry,goals
from private_web import create_app
from private_web_together import TogetherConfig, configuration, fetch_peer
from food.together_score import sharing_enabled, set_sharing

TOKEN="Z"*48
NOW=date(2026,12,29)
WEEK="2026-12-28"
HOST="healthcoach.tcpbotlab.com"
OTHER="healthcoach-trish.tcpbotlab.com"
BASE="https://"+HOST
INTERNAL="http://"+HOST

class TogetherTests(TestCase):
    def setUp(self):
        stack=ExitStack()
        self.addCleanup(stack.close)
        self.path=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",self.path))
        database.initialize_database(self.path)
        self.current=NOW
        self.config=TogetherConfig("Tracy","Trish",OTHER,5081,TOKEN)
        self.reader=Mock(return_value={"sheet_available":True,"completed":{"records_by_date":{str(NOW):{"steps":12000,"sleep_hours":7,"weight":234}}}})
        self.app=create_app(secret="x"*64,password_hash=generate_password_hash("test-pw"),today=lambda:self.current,
            metrics=lambda d:{"steps":12000,"sleep_hours":7}, sync=Mock(),mutation_lock=RLock(),
            report_reader=self.reader,together_config=self.config)
        self.app.config["TRUSTED_HOSTS"]=[HOST]
        self.client=self.app.test_client()
        page=self.client.get("/login",base_url=BASE)
        csrf=re.findall(rb'name="csrf" value="([^"]+)"',page.data)[0].decode()
        self.client.post("/login",base_url=BASE,data={"csrf":csrf,"password":"test-pw"})

    def form(self):
        page=self.client.get("/together/history",base_url=BASE)
        f=re.search(rb'<form[^>]*action="/together/sharing"[^>]*>.*?</form>',page.data,re.S)[0]
        return {k.decode():v.decode() for k,v in re.findall(rb'name="(csrf|action)" value="([^"]+)"',f)}

    def test_private_page_and_default_off(self):
        self.assertEqual(self.app.test_client().get("/together/history",base_url=BASE).status_code,302)
        self.assertIn(b"/competition",self.client.get("/",base_url=BASE).data)
        with patch("private_web_together.fetch_peer") as peer:
            page=self.client.get("/together/history",base_url=BASE)
            self.assertIn(b"Sharing is off",page.data)
            peer.assert_not_called()
        self.assertFalse(sharing_enabled())

    def test_csrf_consent_and_opt_out(self):
        f=self.form()
        self.assertEqual(self.client.post("/together/sharing",base_url=BASE,data={**f,"csrf":"bad","choice":"enable"}).status_code,400)
        self.assertEqual(self.client.post("/together/sharing",base_url=BASE,data={**f,"choice":"enable"}).status_code,303)
        self.assertTrue(sharing_enabled())
        self.assertEqual(self.client.post("/together/sharing",base_url=BASE,data={**f,"choice":"enable"}).status_code,409)
        with patch("private_web_together.fetch_peer",return_value=None):
            f=self.form()
        self.assertEqual(self.client.post("/together/sharing",base_url=BASE,data={**f,"choice":"disable"}).status_code,303)
        self.assertFalse(sharing_enabled())

    def test_export_is_loopback_only_token_and_consent(self):
        url="/internal/together?week="+WEEK
        client=self.app.test_client()
        hdr={"Authorization":"Bearer "+TOKEN}
        self.assertEqual(client.get(url,base_url=INTERNAL).status_code,401)
        self.assertEqual(client.get(url,base_url=INTERNAL,headers=hdr).status_code,403)
        set_sharing(True)
        self.assertEqual(client.get(url,base_url=BASE,headers=hdr).status_code,403)
        self.assertEqual(client.get(url,base_url=INTERNAL,headers=hdr,environ_overrides={"REMOTE_ADDR":"10.0.0.1"}).status_code,403)
        reply=client.get(url,base_url=INTERNAL,headers=hdr)
        self.assertEqual(reply.status_code,200)
        self.assertEqual(reply.json[str(NOW)],[None,None,20,0,15])
        self.assertEqual(len(reply.json),7)
        self.assertNotIn(b"weight",reply.data)
        self.assertNotIn(b"234",reply.data)
        self.assertNotIn(b"12000",reply.data)
        set_sharing(False)
        self.assertEqual(client.get(url,base_url=INTERNAL,headers=hdr).status_code,403)

    def test_weekly_render_and_reset(self):
        set_sharing(True)
        peer={"2026-12-28":[25,20,20,20,15],"2026-12-29":[10,20,10,20,15],**{f"2026-12-{d}":None for d in range(30,32)},"2027-01-01":None,"2027-01-02":None,"2027-01-03":None}
        with patch("private_web_together.fetch_peer",return_value=peer):
            page=self.client.get("/together/history",base_url=BASE)
            self.assertEqual(page.status_code,200)
            for word in (b"Tracy",b"Trish",b"175 / 700",b"Food logging",b"Workout / recovery",b"Sunday",b"Pending"):
                self.assertIn(word,page.data)
            self.assertIn(b"open",page.data)
        self.current=date(2027,1,4)
        with patch("private_web_together.fetch_peer",return_value=None):
            page=self.client.get("/together/history",base_url=BASE)
            self.assertIn(b"Jan 4",page.data)
            self.assertIn(b"Previous week",page.data)
            self.assertNotIn(b"175 / 700",page.data)
        self.assertEqual(self.client.get("/together/history?week=2027-01-11",base_url=BASE).status_code,400)

    def test_fixed_config_and_no_redirect_or_proxy(self):
        env={"HEALTH_TOGETHER_TOKEN":TOKEN,"HEALTH_PRIVATE_WEB_HOST":HOST}
        config=configuration(env)
        self.assertEqual((config.peer_host,config.peer_port),(OTHER,5081))
        self.assertEqual(configuration({}),None)
        with self.assertRaises(ValueError): configuration({**env,"HEALTH_PRIVATE_WEB_HOST":"unknown.example.com"})
        with patch("private_web_together.requests.Session") as session:
            s=session.return_value.__enter__.return_value
            s.get.return_value.__enter__.return_value.status_code=302
            self.assertIsNone(fetch_peer(config,date.fromisoformat(WEEK),NOW))
            self.assertFalse(s.trust_env)
            self.assertFalse(s.get.call_args.kwargs["allow_redirects"])
            self.assertEqual(s.get.call_args.args[0],"http://127.0.0.1:5081/internal/together")

    def test_peer_json_no_extra_fields_and_timeout(self):
        import json
        rows={str(date.fromisoformat(WEEK)+__import__("datetime").timedelta(days=i)):None for i in range(7)}
        rows[str(NOW)]=[25,20,20,20,15]
        with patch("private_web_together.requests.Session") as session:
            s=session.return_value.__enter__.return_value
            response=s.get.return_value.__enter__.return_value
            response.status_code=200
            response.raw.read.return_value=json.dumps(rows).encode()
            self.assertEqual(fetch_peer(self.config,date.fromisoformat(WEEK),NOW),rows)
            response.raw.read.return_value=json.dumps({**rows,"weight":239}).encode()
            self.assertIsNone(fetch_peer(self.config,date.fromisoformat(WEEK),NOW))
            response.raw.read.return_value=b"x"*4097
            self.assertIsNone(fetch_peer(self.config,date.fromisoformat(WEEK),NOW))
            import requests
            s.get.side_effect=requests.Timeout()
            self.assertIsNone(fetch_peer(self.config,date.fromisoformat(WEEK),NOW))

    def test_two_accounts_separate_consent_and_records(self):
        from food.score_targets import DEFAULT_TARGETS,save_targets
        from datetime import timedelta
        self.assertFalse(sharing_enabled())
        # Tracy's private target differs from Trish's; she only shares points.
        other_path=self.path.with_name("trish.db")
        database.initialize_database(other_path)
        trish_config=TogetherConfig("Trish","Tracy",HOST,5080,TOKEN)
        with ExitStack() as stack:
            for module in (database,finder,ledger,library,pantry,goals):
                stack.enter_context(patch.object(module,"DATABASE_PATH",other_path))
            save_targets(effective_day=NOW,targets={"protein":90,"steps":6000,"sleep":7},
                         expected=DEFAULT_TARGETS,today=NOW-timedelta(days=1))
            self.assertFalse(sharing_enabled())
            set_sharing(True)
            trish=create_app(secret="y"*64,password_hash=generate_password_hash("other"),today=lambda:NOW,
                metrics=lambda d:{},sync=Mock(),mutation_lock=RLock(),
                report_reader=lambda *a:{"sheet_available":True,"completed":{"records_by_date":{str(NOW):{"steps":6000,"sleep_hours":7,"weight":125}}}},
                together_config=trish_config)
            peer=trish.test_client().get("/internal/together?week="+WEEK,base_url="http://"+OTHER,headers={"Authorization":"Bearer "+TOKEN})
            self.assertEqual(peer.status_code,200)
            self.assertEqual(peer.json[str(NOW)],[None,None,20,0,15])
        # Her opt-in did not enable Tracy's account or edit Tracy's score settings.
        self.assertFalse(sharing_enabled())
        with patch("private_web_together.fetch_peer",return_value=peer.json) as call:
            self.client.get("/together/history",base_url=BASE)
            call.assert_not_called()
            set_sharing(True)
            page=self.client.get("/together/history",base_url=BASE)
            self.assertIn(b"Trish",page.data)
            self.assertNotIn(b"125",page.data)
            call.assert_called_once()

    def test_peer_truncated_body_is_unavailable_not_error(self):
        from urllib3.exceptions import ProtocolError
        with patch("private_web_together.requests.Session") as session:
            resp=session.return_value.__enter__.return_value.get.return_value.__enter__.return_value
            resp.status_code=200
            resp.raw.read.side_effect=ProtocolError("incomplete body")
            self.assertIsNone(fetch_peer(self.config,date.fromisoformat(WEEK),NOW))
