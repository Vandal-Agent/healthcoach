from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from food import database
from private_web_notifications import PushConfig, _save, _remove
from test_private_web_notifications import raw_key, subscription, BASE
import test_private_web_notifications as notification_tests

PACIFIC = ZoneInfo("America/Los_Angeles")
NOW = datetime(2027, 1, 6, 14, 0, tzinfo=PACIFIC)
DAY = NOW.date()

def schedule(**enabled):
    return {rule: (rule in enabled, enabled.get(rule, time))
            for rule, time in (("checkin","09:00"),("meals","13:00"),
                               ("steps","14:00"),("goals","16:00"))}

class ReminderTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"own.db"
        self.peer = Path(temp.name)/"peer.db"
        for path in (self.path,self.peer):
            database.initialize_database(path)
        self.cfg = PushConfig(raw_key(),BASE,self.path)
        self.other = PushConfig(raw_key(),"https://peer.example",self.peer)
        self.sub = subscription()
        _save(self.cfg,"device",self.sub)

    def test_default_and_account_local_schedule(self):
        from private_web_reminders import load_schedule, save_schedule
        self.assertEqual(load_schedule(self.cfg),schedule())
        save_schedule(self.cfg,schedule(steps="14:15"))
        self.assertEqual(load_schedule(self.cfg),schedule(steps="14:15"))
        self.assertEqual(load_schedule(self.other),schedule())
        for bad in ("25:00","2:00","14:99",None):
            with self.assertRaises(ValueError):
                save_schedule(self.cfg,schedule(steps=bad))
        self.assertEqual(load_schedule(self.cfg),schedule(steps="14:15"))

    def test_one_notification_at_due_time_including_restart(self):
        from private_web_reminders import run_due, save_schedule
        evaluate=Mock(return_value="steps-low")
        deliver=Mock(return_value=201)
        run_due(self.cfg,NOW,evaluate,deliver)
        evaluate.assert_not_called()
        save_schedule(self.cfg,schedule(steps="14:00"))
        run_due(self.cfg,NOW-timedelta(minutes=1),evaluate,deliver)
        evaluate.assert_not_called()
        run_due(self.cfg,NOW,evaluate,deliver)
        deliver.assert_called_once_with(self.cfg,self.sub,"steps-low")
        run_due(PushConfig(self.cfg.private_key,BASE,self.path),NOW+timedelta(minutes=1),evaluate,deliver)
        self.assertEqual(deliver.call_count,1)
        self.assertEqual(evaluate.call_count,1)
        run_due(self.cfg,NOW+timedelta(days=1, minutes=10),evaluate,deliver)
        self.assertEqual(deliver.call_count,1)
        run_due(self.cfg,NOW+timedelta(days=2),evaluate,deliver)
        self.assertEqual(deliver.call_count,2)

    def test_satisfied_and_unregistered_stay_silent(self):
        from private_web_reminders import run_due, save_schedule
        save_schedule(self.cfg,schedule(steps="14:00"))
        deliver=Mock()
        evaluate=Mock(return_value=None)
        run_due(self.cfg,NOW,evaluate,deliver)
        evaluate.return_value="steps-low"
        run_due(self.cfg,NOW+timedelta(minutes=1),evaluate,deliver)
        deliver.assert_not_called()
        _remove(self.cfg,"device")
        run_due(self.cfg,NOW+timedelta(days=1),evaluate,deliver)
        self.assertEqual(evaluate.call_count,1)

    def test_expired_removed_and_other_account_untouched(self):
        from private_web_reminders import run_due, save_schedule
        _save(self.other,"device",subscription("https://web.push.apple.com/peer"))
        save_schedule(self.cfg,schedule(steps="14:00"))
        run_due(self.cfg,NOW,lambda *_:"steps-low",Mock(return_value=410))
        with self.cfg.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM web_push_devices").fetchone()[0],0)
        with self.other.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM web_push_devices").fetchone()[0],1)

    def test_disable_during_evaluation_does_not_send(self):
        from private_web_reminders import run_due, save_schedule
        save_schedule(self.cfg,schedule(steps="14:00"))
        def evaluate(*_):
            save_schedule(self.cfg,schedule())
            return "steps-low"
        deliver=Mock()
        run_due(self.cfg,NOW,evaluate,deliver)
        deliver.assert_not_called()

    def test_fixed_message_validates_category_and_transport(self):
        from private_web_notifications import deliver_reminder
        from requests import Response
        result=Response(); result.status_code=201
        with patch("requests.Session.request",return_value=result) as transport:
            self.assertEqual(deliver_reminder(self.cfg,self.sub,"steps-low"),201)
            self.assertNotIn(b"steps-low",transport.call_args.kwargs["data"])
            with self.assertRaises(ValueError):
                deliver_reminder(self.cfg,self.sub,"arbitrary private message")
            self.assertEqual(transport.call_count,1)

    def test_checkin_and_meal_rules(self):
        from private_web_reminders import checkin_message, meal_message, step_message
        self.assertEqual(checkin_message({}),"checkin-both")
        self.assertEqual(checkin_message({"weight":220,"sleep_hours":0}),"checkin-sleep")
        self.assertEqual(checkin_message({"weight":0,"sleep_hours":7}),"checkin-weight")
        self.assertIsNone(checkin_message({"weight":220,"sleep_hours":7}))
        self.assertIsNone(checkin_message(None))
        self.assertEqual(meal_message([]),"meals-both")
        self.assertEqual(meal_message([{"meal_category":"breakfast"}]),"meals-lunch")
        self.assertEqual(meal_message([{"meal_category":"lunch"}]),"meals-breakfast")
        self.assertIsNone(meal_message([{"meal_category":"breakfast"},{"meal_category":"lunch"}]))
        self.assertIsNone(meal_message(None))
        self.assertEqual(step_message(4999,10000,NOW-timedelta(minutes=90),NOW),"steps-low")
        self.assertEqual(step_message(0,10000,NOW,NOW),"steps-low")
        self.assertIsNone(step_message(5000,10000,NOW,NOW))
        self.assertIsNone(step_message(2000,10000,NOW-timedelta(minutes=91),NOW))
        self.assertIsNone(step_message(2000,10000,NOW+timedelta(minutes=1),NOW))
        self.assertIsNone(step_message(None,10000,NOW,NOW))
        self.assertIsNone(step_message(2000,10000,None,NOW))

    def test_real_rule_evaluation_uses_own_diary_and_competition(self):
        from contextlib import ExitStack
        from food import ledger, library, pantry, finder, goals
        from food.competition import save_settings, set_checkoff
        from food.strength_training import plan_for_day, save_session
        from private_web_reminders import evaluate_rule
        with ExitStack() as stack:
            for module in (database, ledger, library, pantry, finder, goals):
                stack.enter_context(patch.object(module,"DATABASE_PATH",self.path))
            readings={"steps":4000,"weight":220,"sleep_hours":7}
            metrics=lambda _:dict(readings)
            report=lambda *args:{"sheet_available":True,"completed":{"records_by_date":{DAY:dict(readings)}}}
            received=lambda:NOW
            def evaluate(rule):
                return evaluate_rule(rule,NOW,metrics,report,received,True)
            save_settings(DAY,[{"id":"iv","name":"Liquid IV","days":1,"source":"manual"}],
                          {"protein":130,"steps":10000,"sleep":7},1,1.5)
            self.assertIsNone(evaluate("checkin"))
            self.assertEqual(evaluate("steps"),"steps-low")
            readings["steps"]=5000
            self.assertIsNone(evaluate("steps"))
            self.assertEqual(evaluate("meals"),"meals-both")
            for meal in ("breakfast","lunch"):
                ledger.add_quick_calorie_entry(entry_date=DAY,meal_category=meal,name="Test meal",calories=100)
            self.assertIsNone(evaluate("meals"))
            self.assertEqual(evaluate("goals"),"goals-both")
            set_checkoff(DAY-timedelta(days=1),DAY,"goal:iv",True)
            self.assertEqual(evaluate("goals"),"goals-workout")
            plan=plan_for_day(DAY)
            save_session(DAY,{e["id"]:{"resistance":"light","reps":[10]} for e in plan["exercises"]},True)
            self.assertIsNone(evaluate("goals"))

    def test_checkin_uses_latest_valid_report_when_last_row_blank(self):
        from private_web_reminders import evaluate_rule
        metrics=lambda _:{"weight":None,"sleep_hours":None}
        report=lambda *a:{"sheet_available":True,"completed":{"records_by_date":{DAY:{"weight":220,"sleep_hours":7}}}}
        self.assertIsNone(evaluate_rule("checkin",NOW,metrics,report,lambda:None,True))
        self.assertIsNone(evaluate_rule("checkin",NOW,metrics,lambda *a:{"sheet_available":False},lambda:None,True))

    def test_goal_snapshot_respects_today_weekly_caps_and_unknown_metrics(self):
        from private_web_reminders import goal_message
        def goal(name,days,checked,source="manual"):
            return {"id":name,"name":name,"days":days,"source":source,"checked":checked}
        def snapshot(goals,parts):
            return {"goals":goals,"days":[None,None,{"parts":parts},None,None,None,None]}
        done=[str(DAY-timedelta(days=1))]
        self.assertIsNone(goal_message(snapshot([goal("secret",1,done)], [0,0,0,0,50]), DAY,True))
        self.assertIsNone(goal_message(snapshot([goal("secret",7,[str(DAY)])],[0,0,0,0,50]),DAY,True))
        self.assertEqual(goal_message(snapshot([goal("secret",7,done)],[0,0,0,0,0]),DAY,True),"goals-both")
        self.assertEqual(goal_message(snapshot([goal("secret",7,done)],[0,0,0,0,50]),DAY,True),"goals-personal")
        self.assertEqual(goal_message(snapshot([],[0,0,0,0,0]),DAY,True),"goals-workout")
        self.assertIsNone(goal_message(snapshot([goal("auto",7,[],"steps")],[0,0,None,0,50]),DAY,False))
        self.assertIsNone(goal_message(snapshot([goal("auto",7,[],"steps")],[0,0,2,0,50]),DAY,False))
        self.assertEqual(goal_message(snapshot([goal("auto",7,[],"steps")],[0,0,2,0,50]),DAY,True),"goals-personal")
        self.assertIsNone(goal_message(snapshot([goal("secret",7,[])],[0,0,0,0,None]),DAY,True))

class ReminderRouteTests(TestCase):
    def setUp(self):
        helper=notification_tests.NotificationRoutesTests("test_settings_and_no_config")
        helper.setUp()
        self.addCleanup(helper.doCleanups)
        self.helper=helper
    def test_form_is_private_validated_and_own_account_only(self):
        from private_web_reminders import load_schedule
        helper=self.helper
        app=helper.app(); c,csrf=helper.login(app)
        page=c.get("/settings/notifications",base_url=BASE)
        self.assertIn(b"Reminder Schedule",page.data)
        self.assertIn(b'value="09:00"',page.data)
        form={"csrf":csrf,"checkin-time":"09:00","meals-time":"13:00","steps-time":"14:15","goals-time":"16:00","steps-enabled":"yes"}
        route="/settings/notifications/schedule"
        self.assertEqual(c.post(route,base_url=BASE,data={**form,"csrf":"bad"}).status_code,400)
        self.assertEqual(c.post(route,base_url=BASE,data={**form,"steps-time":"24:00"}).status_code,400)
        self.assertEqual(c.post(route,base_url=BASE,data=form).status_code,303)
        cfg=PushConfig(helper.key,BASE,helper.path)
        self.assertEqual(load_schedule(cfg),schedule(steps="14:15"))
        self.assertIn(b'value="14:15"',c.get("/settings/notifications",base_url=BASE).data)
        self.assertEqual(app.test_client().post(route,base_url=BASE,data=form).status_code,302)

    def test_live_entry_points_start_the_scheduler_for_each_instance(self):
        from types import SimpleNamespace
        from private_web_runtime import start_private_listener, start_reminder_scheduler
        import isolated_healthcoach
        web=SimpleNamespace(extensions={})
        self.assertIsNone(start_reminder_scheduler(web))
        server=Mock()
        with patch("private_web_runtime.make_live_app",return_value=web), \
             patch("private_web_runtime.make_private_server",return_value=server), \
             patch("private_web_runtime.start_reminder_scheduler") as start, \
             patch("private_web_runtime.start_competition_closer"), \
             patch("private_web_runtime.threading.Thread"):
            self.assertIs(start_private_listener(Mock(),{"HEALTH_PRIVATE_WEB_ENABLED":"1"}),server)
            start.assert_called_once_with(web)
            start.reset_mock()
            with patch.object(isolated_healthcoach,"prepare",return_value=(Mock(),SimpleNamespace(port=5081,telegram=False),web)):
                isolated_healthcoach.main()
            start.assert_called_once_with(web)
            server.run.assert_called_once()

    def test_runtime_reminder_hook_requires_live_configuration(self):
        from private_web_runtime import make_live_app
        from threading import RLock
        from types import SimpleNamespace
        from werkzeug.security import generate_password_hash
        bot=SimpleNamespace(TELEGRAM_UPDATE_LOCK=RLock(),HEALTH_ROW_LOCK=RLock(),
            get_recent_rows_read_only=Mock(return_value=[]),row_to_metrics=Mock(),
            format_last_apple_health_sync=lambda:None,sync_food_ledger_totals_to_sheet=Mock())
        env={"HEALTH_PRIVATE_WEB_ENABLED":"1","HEALTH_PRIVATE_WEB_SECRET":"x"*64,
             "HEALTH_PRIVATE_WEB_PASSWORD_HASH":generate_password_hash("test-only"),
             "HEALTH_PRIVATE_WEB_HOST":"health.example.com"}
        self.assertNotIn("reminders_due",make_live_app(bot,env).extensions)
        env["HEALTH_WEB_PUSH_PRIVATE_KEY"]=raw_key()
        with patch.object(database,"DATABASE_PATH",self.helper.path):
            web=make_live_app(bot,env)
        self.assertTrue(callable(web.extensions["reminders_due"]))
