import base64
import json
import re
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from werkzeug.security import generate_password_hash
from food import database
from private_web import create_app

BASE = "https://healthcoach.example"
PARTNER = "https://partner.example"

def b64(value):
    return base64.urlsafe_b64encode(value).decode().rstrip("=")

def raw_key():
    return b64(ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value.to_bytes(32, "big"))

def subscription(endpoint="https://web.push.apple.com/QTest"):
    return {"endpoint":endpoint,"keys":{"p256dh":b64(ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(Encoding.X962,PublicFormat.UncompressedPoint)),"auth":b64(b"a"*16)}}

class NotificationRoutesTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/"own.db"
        self.other = Path(tmp.name)/"partner.db"
        for path in (self.path,self.other):
            database.initialize_database(path)
        self.key = raw_key()
        self.sub = subscription()
        self.password = generate_password_hash("test")
    def app(self, path=None, key=None, host="healthcoach.example"):
        from private_web_notifications import PushConfig
        config = PushConfig(key or self.key, "https://"+host, path or self.path)
        app = create_app(secret="a"*64,password_hash=self.password,metrics=lambda _:None,notification_config=config)
        app.testing=True
        return app
    def login(self, app, base=BASE):
        c=app.test_client()
        csrf = re.search(rb'name="csrf" value="([^"]+)"',c.get("/login",base_url=base).data)[1].decode()
        self.assertEqual(c.post("/login",base_url=base,data={"csrf":csrf,"password":"test"}).status_code,303)
        html = c.get("/settings/notifications",base_url=base)
        self.assertEqual(html.status_code,200)
        with c.session_transaction(base_url=base) as sess: token=sess["csrf"]
        return c,token
    def post(self,c,token,action,data=None,base=BASE):
        return c.post("/settings/notifications/"+action,base_url=base,data={"csrf":token,"subscription":json.dumps(data if data is not None else self.sub)})
    def test_settings_and_no_config(self):
        app=create_app(secret="a"*64,password_hash=self.password,metrics=lambda _:None)
        c,csrf=self.login(app)
        self.assertIn(b"Notifications",c.get("/settings",base_url=BASE).data)
        self.assertIn(b"not configured",c.get("/settings/notifications",base_url=BASE).data)
        self.assertEqual(self.post(c,csrf,"enable").status_code,503)
        self.assertEqual(app.test_client().get("/settings/notifications",base_url=BASE).status_code,302)
    def test_worker_is_inert_public_script_https(self):
        app=self.app()
        c=app.test_client()
        js=c.get("/notification-worker.js",base_url=BASE)
        self.assertEqual(js.status_code,200)
        self.assertIn("javascript",js.content_type)
        self.assertIn(b"showNotification",js.data)
        self.assertNotIn(b"caches.",js.data)
        self.assertEqual(c.get("/notification-worker.js",base_url="http://healthcoach.example").status_code,400)
    def test_enrollment_test_disable_and_private_storage(self):
        app=self.app(); c,csrf=self.login(app)
        page=c.get("/settings/notifications",base_url=BASE).data
        self.assertIn(b"Enable notifications",page)
        self.assertIn(b"Send test notification",page)
        self.assertNotIn(self.key.encode(),page)
        self.assertIn(b"Notifications",c.get("/find?q=notification",base_url=BASE).data)
        self.assertEqual(self.post(c,"wrong","enable").status_code,400)
        self.assertEqual(self.post(c,csrf,"status").json,{"enabled":False})
        self.assertEqual(self.post(c,csrf,"enable").status_code,200)
        self.assertEqual(self.post(c,csrf,"enable").status_code,200)
        self.assertEqual(self.post(c,csrf,"status").json,{"enabled":True})
        self.assertNotIn(self.sub["endpoint"].encode(),self.path.read_bytes())
        with patch("private_web_notifications.deliver_test",return_value=201) as delivery:
            self.assertEqual(self.post(c,csrf,"test").status_code,200)
            self.assertEqual(delivery.call_count,1)
            self.assertEqual(delivery.call_args.args[1],self.sub)
            self.assertEqual(self.post(c,csrf,"test").status_code,429)
            self.assertEqual(delivery.call_count,1)
            self.assertEqual(self.post(c,csrf,"disable").status_code,200)
            self.assertEqual(self.post(c,csrf,"test").status_code,404)
            self.assertEqual(delivery.call_count,1)
        self.assertEqual(self.post(c,csrf,"status").json,{"enabled":False})
    def test_partner_and_unregistered_device_cannot_send_or_disable(self):
        a,ac=self.login(self.app())
        b,bc=self.login(self.app(self.other,raw_key(),"partner.example"),PARTNER)
        self.assertEqual(self.post(a,ac,"enable").status_code,200)
        other=subscription("https://web.push.apple.com/other")
        with patch("private_web_notifications.deliver_test") as delivery:
            self.assertEqual(self.post(b,bc,"test",base=PARTNER).status_code,404)
            self.assertEqual(self.post(a,ac,"test",other).status_code,404)
            self.assertEqual(self.post(b,bc,"disable",base=PARTNER).status_code,200)
            delivery.assert_not_called()
        self.assertEqual(self.post(a,ac,"status").json,{"enabled":True})
    def test_reject_bad_endpoint_or_keys(self):
        c,csrf=self.login(self.app())
        for endpoint in ("http://web.push.apple.com/a","https://127.0.0.1/a","https://web.push.apple.com.evil.com/x",
                         "https://web.push.apple.com:444/a","https://evil@web.push.apple.com/a","https://web.push.apple.com/a#b","https://web.push.apple.com/a?b=1"):
            with self.subTest(endpoint=endpoint):
                self.assertEqual(self.post(c,csrf,"enable",subscription(endpoint)).status_code,400)
        self.assertEqual(self.post(c,csrf,"enable",{"endpoint":self.sub["endpoint"],"keys":{"p256dh":"bad","auth":"bad"}}).status_code,400)
    def test_expired_and_delivery_failure(self):
        c,csrf=self.login(self.app())
        self.assertEqual(self.post(c,csrf,"enable").status_code,200)
        with patch("private_web_notifications.deliver_test",return_value=410):
            self.assertEqual(self.post(c,csrf,"test").status_code,410)
        self.assertEqual(self.post(c,csrf,"status").json,{"enabled":False})
        self.assertEqual(self.post(c,csrf,"enable").status_code,200)
        with patch("private_web_notifications.deliver_test",side_effect=RuntimeError("SECRET ENDPOINT")):
            r=self.post(c,csrf,"test")
            self.assertEqual(r.status_code,502)
            self.assertNotIn(b"SECRET",r.data)
        self.assertEqual(self.post(c,csrf,"status").json,{"enabled":True})

    def test_real_transport_encrypts_generic_message_never_follows_redirect(self):
        from private_web_notifications import PushConfig, deliver_test
        from requests import Response
        config=PushConfig(self.key,BASE,self.path)
        # FCM's normal endpoint token includes a colon.
        sub=subscription("https://fcm.googleapis.com/fcm/send/device:secret")
        response=Response()
        response.status_code=201
        response._content=b"accepted"
        with patch("requests.Session.request",return_value=response) as transport:
            self.assertEqual(deliver_test(config,sub),201)
            called=transport.call_args
            self.assertEqual(called.args,("POST",sub["endpoint"]))
            self.assertFalse(called.kwargs["allow_redirects"])
            self.assertEqual(called.kwargs["timeout"],8)
            headers={k.lower():v for k,v in called.kwargs["headers"].items()}
            self.assertEqual(headers["content-encoding"],"aes128gcm")
            self.assertIn("vapid",headers["authorization"].lower())
            self.assertNotIn(b"Test notification received",called.kwargs["data"])
            response.status_code=302
            self.assertEqual(deliver_test(config,sub),302)
            self.assertEqual(transport.call_count,2)

    def test_invalid_configuration_does_not_prevent_app_start(self):
        from private_web_notifications import configuration
        self.assertIsNone(configuration({}))
        self.assertIsNone(configuration({"HEALTH_WEB_PUSH_PRIVATE_KEY":"bad","HEALTH_PRIVATE_WEB_HOST":"example.com"}))
        with patch.object(database,"DATABASE_PATH",self.path):
            config=configuration({"HEALTH_WEB_PUSH_PRIVATE_KEY":self.key,"HEALTH_PRIVATE_WEB_HOST":"healthcoach.example"})
        self.assertEqual(config.path,self.path)
        self.assertEqual(config.subject,BASE)
        self.assertEqual(len(base64.urlsafe_b64decode(config.public_key+"=")),65)
