from datetime import date
from threading import RLock
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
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

    def test_manual_health_routes_to_shared_setters(self):
        import re
        from contextlib import ExitStack
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from food import database, finder, ledger, library, pantry, goals
        stack=ExitStack()
        self.addCleanup(stack.close)
        path=Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",path))
        database.initialize_database(path)
        from datetime import datetime
        from zoneinfo import ZoneInfo
        bot = SimpleNamespace(TELEGRAM_UPDATE_LOCK=RLock(), HEALTH_ROW_LOCK=RLock(),
            get_recent_rows_read_only=Mock(return_value=[]),row_to_metrics=Mock(),
            format_last_apple_health_sync=lambda:None,sync_food_ledger_totals_to_sheet=Mock(),
            set_today_sleep=Mock(return_value=(True,"Recorded sleep.")),
            set_today_weight=Mock(return_value=(True,"Recorded weight.")))
        env={"HEALTH_PRIVATE_WEB_ENABLED":"1","HEALTH_PRIVATE_WEB_SECRET":"x"*64,
            "HEALTH_PRIVATE_WEB_PASSWORD_HASH":generate_password_hash("test-only"),
            "HEALTH_PRIVATE_WEB_HOST":"health.example.com"}
        client=private_web_runtime.make_live_app(bot,env).test_client()
        base="https://health.example.com"
        def token(body,name):
            return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',body)[1].decode()
        login=client.get("/login",base_url=base)
        client.post("/login",base_url=base,data={"csrf":token(login.data,"csrf"),"password":"test-only"})
        for kind,value,expected in (("sleep","7:15","7:15"),("weight","239.8",239.8)):
            page=client.get("/inputs",base_url=base)
            form=page.data.split(('action="/health/'+kind+'"').encode())[1].split(b"</form>")[0]
            day=token(form,"day")
            response=client.post("/health/"+kind,base_url=base,data={"csrf":token(form,"csrf"),
                "action":token(form,"action"),"day":day,"value":value})
            self.assertEqual(response.status_code,303)
            setter=bot.set_today_sleep if kind=="sleep" else bot.set_today_weight
            setter.assert_called_once_with(expected,expected_date=date.fromisoformat(day))

    def test_game_metrics_reuse_deduplicated_health_readings(self):
        from datetime import timedelta
        day=date(2026,12,27)
        rows=[["earlier"],["later"]]
        bot=SimpleNamespace(get_recent_rows_read_only=Mock(return_value=rows),
            row_to_metrics=Mock(return_value={"steps":None,"sleep_hours":None,"weight":239}),
            build_completed_day_report_data=Mock(return_value={"records_by_date":{
                day:{"steps":9000,"sleep_hours":7,"total_burn":2300}}}))
        result=private_web_runtime.read_private_metrics(bot,day)
        self.assertIsNone(result["steps"])  # preserve existing manual health semantics
        self.assertEqual(result["_game_readings"],{"steps":9000,"sleep_hours":7})
        bot.get_recent_rows_read_only.assert_called_once_with(reference_date=day,days_back=0)
        bot.build_completed_day_report_data.assert_called_once_with(reference_date=day+timedelta(days=1),days=7,rows=rows)
