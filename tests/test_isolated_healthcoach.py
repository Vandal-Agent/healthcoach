from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from threading import RLock
from types import SimpleNamespace
from werkzeug.security import generate_password_hash
import json
import os
import subprocess
import sys

import private_web_runtime


def fixture(root, *, port="5081"):
    key = root / "key.json"
    key.write_text(json.dumps({"client_email":"instance@example.iam.gserviceaccount.com"}))
    key.chmod(0o600)
    return {
        "HEALTH_INSTANCE_MODE":"isolated", "HEALTH_INSTANCE_ROOT":str(root),
        "HEALTH_GOOGLE_JSON_PATH":str(key), "HEALTH_GOOGLE_SERVICE_ACCOUNT_EMAIL":"instance@example.iam.gserviceaccount.com",
        "HEALTH_GOOGLE_SHEET_ID": "test-sheet-id-" + "a"*30,
        "HEALTH_PRIVATE_WEB_ENABLED":"1","HEALTH_PRIVATE_WEB_HOST":"trish.example.com",
        "HEALTH_PRIVATE_WEB_PORT":port, "HEALTH_PRIVATE_WEB_SECRET":"s"*64,
        "HEALTH_PRIVATE_WEB_PASSWORD_HASH":generate_password_hash("test-password"),
        "HEALTH_SYNC_TOKEN":"t"*64, "HEALTH_TELEGRAM_ENABLED":"0",
        "HEALTH_DAILY_PROTEIN_GOAL_G":"90"
    }


class IsolationTests(TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.env = fixture(self.root)

    def test_config_fails_closed(self):
        from instance_settings import validate_isolated
        cfg=validate_isolated(self.env)
        self.assertEqual(cfg.root,self.root)
        self.assertEqual(cfg.port,5081)
        self.assertFalse(cfg.telegram)
        for key in self.env:
            with self.subTest(key=key):
                broken=dict(self.env)
                broken.pop(key)
                with self.assertRaises(ValueError):
                    validate_isolated(broken)
        for key,value in (("HEALTH_PRIVATE_WEB_PORT","5080"),("HEALTH_PRIVATE_WEB_HOST","healthcoach.tcpbotlab.com"),("HEALTH_PRIVATE_WEB_PORT","5000"),
                          ("HEALTH_INSTANCE_ROOT","/home/vandal/bots/healthcoach"),
                          ("HEALTH_GOOGLE_SERVICE_ACCOUNT_EMAIL","wrong@example.com"),
                          ("HEALTH_SYNC_TOKEN","short"),("HEALTH_TELEGRAM_ENABLED","1"),
                          ("HEALTH_TELEGRAM_TOKEN","accidental"),("HEALTH_DAILY_PROTEIN_GOAL_G","0")):
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                validate_isolated(dict(self.env,**{key:value}))
        (self.root/"data").symlink_to("/tmp",target_is_directory=True)
        with self.assertRaises(ValueError):
            validate_isolated(self.env)

    def test_secure_webhook_boundary(self):
        bot=SimpleNamespace(TELEGRAM_UPDATE_LOCK=RLock(),HEALTH_ROW_LOCK=RLock(),
            get_recent_rows_read_only=Mock(return_value=[]),row_to_metrics=Mock(),
            format_last_apple_health_sync=lambda:None,sync_food_ledger_totals_to_sheet=Mock(),
            webhook=Mock(return_value=({"status":"ok"},200)))
        web=private_web_runtime.make_live_app(bot,self.env)
        c=web.test_client()
        https="https://trish.example.com"; auth={"Authorization":"Bearer "+self.env["HEALTH_SYNC_TOKEN"]}
        for headers,base in (({},https),({"Authorization":"Bearer wrong"},https),
                             (auth,"http://trish.example.com"),(auth,"https://wrong.example.com")):
            response=c.post("/webhook",json={"steps":10},base_url=base,headers=headers)
            self.assertIn(response.status_code,(400,401,403))
        self.assertEqual(c.post("/webhook",json=[1],headers=auth,base_url=https).status_code,400)
        self.assertEqual(c.post("/webhook",data="x"*17000,content_type="application/json",headers=auth,base_url=https).status_code,413)
        bot.webhook.assert_not_called()
        self.assertEqual(c.post("/webhook",json={"steps":10},headers=auth,base_url=https).status_code,200)
        bot.webhook.assert_called_once()
        self.assertEqual(c.get("/",headers=auth,base_url=https).status_code,302)
        # A session or a bearer token on an unrelated route never grants access.
        self.assertEqual(c.post("/health/sleep",headers=auth,base_url=https).status_code,302)
        legacy=private_web_runtime.make_live_app(bot,{k:v for k,v in self.env.items() if k not in ("HEALTH_INSTANCE_MODE","HEALTH_SYNC_TOKEN")})
        self.assertEqual(legacy.test_client().post("/webhook",base_url=https,json={"steps":1},headers=auth).status_code,404)

    def test_separate_process_paths_and_sheet_routing(self):
        code = r"""
import json, pathlib
from unittest.mock import patch, MagicMock
from isolated_healthcoach import prepare
with patch("logging.basicConfig"):
    bot, config, web = prepare()
from food import database, ledger, library
from memory import database as memory_db
import conversation_engine
from food.daily_coaching import DAILY_PROTEIN_GOAL_G
from food.score_targets import DEFAULT_TARGETS
from food.web_goal_planning import suggested_targets
root=config.root
assert database.DATABASE_PATH == root/'data'/'healthcoach_food.db'
assert memory_db.DATABASE_PATH == root/'data'/'healthcoach_memory.db'
assert conversation_engine.CONVERSATION_FILE == root/'data'/'conversations.json'
for value in (bot.STATE_FILE,bot.LOG_FILE,bot.GOALS_FILE,bot.APPLE_HEALTH_SYNC_FILE):
    assert pathlib.Path(value).is_relative_to(root)
assert DAILY_PROTEIN_GOAL_G == 90
assert DEFAULT_TARGETS['protein'] == 90
assert sum(x['protein'] for x in suggested_targets({'calorie_target_low':1500,'calorie_target_high':1600}).values())==90
client=MagicMock()
spreadsheet=client.open_by_key.return_value
spreadsheet.worksheet.return_value.get_all_values.return_value=[bot.HEADERS]
with patch.object(bot,'get_gspread_client',return_value=client):
    from datetime import date
    bot.get_recent_rows_read_only(date(2026,12,27),0)
    bot.get_sheet_for_date(date(2026,12,27))
assert client.open_by_key.call_count == 2
client.open.assert_not_called()
# Real phone route reuses the actual app webhook but cannot overwrite nutrition.
sheet=MagicMock()
sheet.get_all_values.return_value=[bot.HEADERS]
with patch.object(bot,"get_current_sheet",return_value=sheet):
    phone=web.test_client()
    response=phone.post("/webhook",base_url="https://trish.example.com",
        headers={"Authorization":"Bearer "+__import__("os").environ["HEALTH_SYNC_TOKEN"]},
        json={"steps":2400,"dietary_calories":700,"protein":51})
    assert response.status_code==200
    record=sheet.append_row.call_args.args[0]
    assert record[1]==2400 and record[8:10]==["",""]
    assert pathlib.Path(bot.APPLE_HEALTH_SYNC_FILE).is_file()
assert database.DATABASE_PATH.is_file() and memory_db.DATABASE_PATH.is_file()
assert web.test_client().get('/login',base_url='https://trish.example.com').status_code==200
"""
        result=subprocess.run([sys.executable,"-c",code],env={**os.environ,**self.env},capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_two_accounts_have_separate_diaries_favorites_exports_and_sessions(self):
        code=r"""
import json, os, re, sys
from datetime import datetime
from zoneinfo import ZoneInfo
from unittest.mock import patch, Mock
from isolated_healthcoach import prepare
with patch("logging.basicConfig"):
    bot, config, web=prepare()
from food import library, ledger, database, goals
from scripts.backup_databases import run_backup
from pathlib import Path
marker,other,cookie=sys.argv[1:]
day=datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
base="https://"+os.environ["HEALTH_PRIVATE_WEB_HOST"]
client=web.test_client()
# Today UI and report readers use only fake, empty tracker data.
with patch.object(bot,"get_recent_rows_read_only",return_value=[]),patch.object(bot,"get_sheet_for_date",return_value=Mock(get_all_values=Mock(return_value=[bot.HEADERS]))):
    if cookie:
        client.set_cookie("healthcoach_private",cookie,domain=os.environ["HEALTH_PRIVATE_WEB_HOST"],secure=True)
        assert client.get("/",base_url=base).status_code==302
    def token(body,name):
        return re.search(rb'name="'+name.encode()+rb'" value="([^"]+)"',body)[1].decode()
    login=client.get("/login",base_url=base)
    assert client.post("/login",base_url=base,data={"csrf":token(login.data,"csrf"),"password":"test-password"}).status_code in (302,303)
    assert not ledger.list_food_entries(entry_date=day)
    assert not ledger.list_food_favorites()
    assert goals.get_active_weight_goal() is None
    fid=library.add_food_with_nutrition(canonical_name=marker,serving_description="1 item",serving_amount=1,serving_unit="item",verification_status="verified",verification_source="user_label",calories=105,protein_g=9)["food"]["food_id"]
    ledger.save_food_favorite(food_id=fid,quantity=1,meal_category="breakfast")
    page=client.get(f"/add?day={day}&meal=breakfast",base_url=base)
    assert marker.encode() in page.data and other.encode() not in page.data
    response=client.post("/add",base_url=base,data={"csrf":token(page.data,"csrf"),"action":token(page.data,"action"),"day":day,"meal":"breakfast","food_id":str(fid),"quantity":"1"})
    assert response.status_code==303, response.status_code
    home=client.get("/",base_url=base)
    assert home.status_code==200 and b'105 kcal logged' in home.data
    assert marker.encode() not in home.data and other.encode() not in home.data
    food=client.get("/food",base_url=base)
    assert food.status_code==200 and marker.encode() in food.data and other.encode() not in food.data
    report=client.get("/reports/export",base_url=base)
    csv=client.post("/reports/export",base_url=base,data={"csrf":token(report.data,"csrf"),"start":day,"end":day,"format":"food"})
    assert csv.status_code==200 and marker.encode() in csv.data and other.encode() not in csv.data
    assert ledger.get_daily_totals(day)["calories"]==105
    from memory.database import DATABASE_PATH as memory_path
    backups=run_backup(databases=(database.DATABASE_PATH,memory_path),backup_dir=config.root/"backups")
    assert len(backups)==2 and all(x.is_relative_to(config.root) for x in backups)
print(json.dumps({"cookie":client.get_cookie("healthcoach_private",domain=os.environ["HEALTH_PRIVATE_WEB_HOST"]).value}))
"""
        # Each subprocess imports the same source with a different private root.
        first=dict(self.env)
        first["HEALTH_PRIVATE_WEB_HOST"]="first.example.com"
        second_temp=TemporaryDirectory()
        self.addCleanup(second_temp.cleanup)
        second=fixture(Path(second_temp.name),port="5082")
        second["HEALTH_PRIVATE_WEB_HOST"]="second.example.com"
        second["HEALTH_PRIVATE_WEB_SECRET"]="z"*64
        second["HEALTH_SYNC_TOKEN"]="q"*64
        second["HEALTH_GOOGLE_SHEET_ID"]="second-"+ "b"*30
        def run(env,name,other,cookie=""):
            result=subprocess.run([sys.executable,"-c",code,name,other,cookie],
                env={**os.environ,**env},capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            return json.loads(result.stdout.strip().splitlines()[-1])
        first_payload=run(first,"FirstPrivateFood","SecondPrivateFood")
        run(second,"SecondPrivateFood","FirstPrivateFood",first_payload["cookie"])
        # Second-account writes never changed the first account's database.
        import sqlite3
        with sqlite3.connect(self.root/"data"/"healthcoach_food.db") as conn:
            names=[r[0] for r in conn.execute("select canonical_name from foods")]
            self.assertIn("FirstPrivateFood",names)
            self.assertNotIn("SecondPrivateFood",names)
