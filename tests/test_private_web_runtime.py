from datetime import date
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from werkzeug.security import generate_password_hash
import private_web_runtime

class RuntimeTests(TestCase):
    def test_no_flag_no_listener(self):
        self.assertIsNone(private_web_runtime.make_live_app(SimpleNamespace(), {}))

    def test_incomplete_config_fails_closed(self):
        with self.assertRaises(ValueError):
            private_web_runtime.make_live_app(SimpleNamespace(), {"HEALTH_PRIVATE_WEB_ENABLED":"1"})

    def test_secure_host_and_https_required(self):
        bot = SimpleNamespace(TELEGRAM_UPDATE_LOCK=RLock(), HEALTH_ROW_LOCK=RLock(),
            get_recent_rows_read_only=Mock(return_value=[]),row_to_metrics=Mock(),
            format_last_apple_health_sync=lambda:None,sync_food_ledger_totals_to_sheet=Mock())
        env={"HEALTH_PRIVATE_WEB_ENABLED":"1","HEALTH_PRIVATE_WEB_SECRET":"x"*64,
            "HEALTH_PRIVATE_WEB_PASSWORD_HASH":generate_password_hash("test-only"),
            "HEALTH_PRIVATE_WEB_HOST":"health.example.com"}
        web=private_web_runtime.make_live_app(bot, env)
        client=web.test_client()
        self.assertEqual(client.get("/login",base_url="http://health.example.com").status_code,400)
        self.assertEqual(client.get("/login",base_url="https://evil.example.com").status_code,400)
        response=client.get("/login",base_url="https://health.example.com")
        self.assertEqual(response.status_code,200)
        cookie=response.headers["Set-Cookie"]
        self.assertIn("Secure",cookie)
        self.assertIn("HttpOnly",cookie)
        self.assertIn("SameSite=Strict",cookie)
