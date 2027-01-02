from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
import re
from werkzeug.security import generate_password_hash

from food import database, finder, ledger, library, pantry, goals
with patch("logging.basicConfig"):
    import app as bot_app
import private_web
from private_web_reports import make_reports_reader, read_food_days


class WebReportTests(TestCase):
    reference = date(2026,12,24)

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        db = Path(stack.enter_context(TemporaryDirectory()))/"food.db"
        for module in (database,finder,ledger,library,pantry,goals):
            stack.enter_context(patch.object(module,"DATABASE_PATH",db))
        database.initialize_database(db)
        self.day=self.reference
        self.rows=[
            self.row("11/23/2026 05:00 AM",weight="260",steps="12000"),
            self.row("12/01/2026 06:00 AM",weight="250",steps="8000"),
            self.row("12/20/2026 06:00 AM",weight="244",sleep="7",steps="4000",rhr="65",hrv="30"),
            self.row("12/22/2026 06:00 AM",sleep="0:00",steps="0",rhr="0",hrv="0"),
            self.row("12/23/2026 06:00 AM",weight="241",sleep="6",steps="1000",rhr="63"),
            self.row("12/23/2026 06:00 PM",weight="240",sleep="0:00",steps="0",rhr="63"),
            self.row("12/24/2026 06:00 AM",weight="239",sleep="8",steps="20000",rhr="60",hrv="24"),
        ]
        # Deliberately bogus Apple Health calorie/protein values are ignored.
        self.sheet=Mock(side_effect=self.read_sheet)
        self.active_goals=Mock(return_value=[{"type":"steps_daily","target":3000},
                                             {"type":"protein_early","target":60}])
        self.bot=SimpleNamespace(get_recent_rows_read_only=self.sheet,
            build_completed_day_report_data=bot_app.build_completed_day_report_data,
            build_health_history_data=bot_app.build_health_history_data,
            get_active_goals=self.active_goals,
            MORNING_FOOD_REVIEW_THRESHOLD=1500)
        self.make_entry("Complete food",date(2026,12,23),1800,135,"lunch")
        self.make_entry("Partial day",date(2026,12,22),100,8)
        self.make_entry("Missing protein",date(2026,12,20),2000,None)
        self.make_entry("Today food",date(2026,12,24),3000,200)
        self.app=private_web.create_app(secret="x"*64,password_hash=generate_password_hash("test-password"),
            metrics=lambda d:{},today=lambda:self.day,secure=False,
            report_reader=make_reports_reader(self.bot),sync=Mock())
        self.client=self.app.test_client()

    @staticmethod
    def row(stamp,*,weight="",sleep="",steps="",rhr="",hrv=""):
        return [stamp,steps,"","",""+sleep,rhr,weight,hrv,"99999","99999"]+[""]*10

    def read_sheet(self,reference_date,days_back=10):
        # Fake read deliberately allows out-of-window rows through to ensure
        # the production builders themselves enforce reporting dates.
        return list(self.rows)

    def make_entry(self,name,day,calories,protein,meal="dinner"):
        food_id=library.add_food_with_nutrition(canonical_name=name,serving_description="1 serving",
            serving_amount=1,serving_unit="serving",verification_status="verified",
            verification_source="user_entered",calories=calories,protein_g=protein)["food"]["food_id"]
        ledger.add_food_entry(entry_date=day,meal_category=meal,food_id=food_id,quantity=1,
                              logging_source="manual")

    def login(self):
        response=self.client.get("/login")
        csrf=re.search(rb'name="csrf" value="([^"]+)"',response.data)[1].decode()
        self.client.post("/login",data={"csrf":csrf,"password":"test-password"})

    def metric_card(self,response,key):
        return re.search(rb'<section[^>]+data-metric="'+key.encode()+rb'"[^>]*>.*?</section>',response.data,re.S)[0]

    def test_auth_invalid_and_single_batch(self):
        self.assertEqual(self.client.get("/reports").status_code,302)
        self.sheet.assert_not_called()
        self.login()
        self.assertEqual(self.client.get("/reports?view=bad").status_code,400)
        self.assertEqual(self.client.get("/reports?view=averages&days=999").status_code,400)
        self.sheet.assert_not_called()
        response=self.client.get("/reports")
        self.assertEqual(response.status_code,200)
        self.sheet.assert_called_once_with(reference_date=date(2026,12,23),days_back=6)
        self.assertIn("no-store",response.headers["Cache-Control"])

    def test_completed_day_averages_ignore_sheet_food_and_partial_food(self):
        self.login()
        response=self.client.get("/reports?view=averages&days=7")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"1,900",self.metric_card(response,"dietary_cals"))
        self.assertIn(b"2 of 7",self.metric_card(response,"dietary_cals"))
        self.assertIn(b"135",self.metric_card(response,"protein"))
        self.assertIn(b"1 of 7",self.metric_card(response,"protein"))
        self.assertIn(b"1,333",self.metric_card(response,"steps"))
        self.assertIn(b"3 of 7",self.metric_card(response,"steps"))
        self.assertIn(b"6h 30m",self.metric_card(response,"sleep_hours"))
        self.assertIn(b"2 of 7",self.metric_card(response,"sleep_hours"))
        self.assertNotIn(b"99,999",response.data)
        self.assertIn(b"Today is excluded",response.data)

    def test_weekly_daily_rows_goal_hits_and_missing(self):
        self.login();response=self.client.get("/reports?view=weekly")
        self.assertEqual(response.status_code,200)
        self.assertIn(b'2026-12-22',response.data)
        self.assertIn(b'100 kcal',response.data)
        self.assertIn(b'Food log may be incomplete',response.data)
        self.assertIn(b'No food logged',response.data)
        self.assertIn(b'Protein incomplete',response.data)
        self.assertIn(b'1 / 3 recorded days',response.data)
        self.assertIn(b'1 / 1 eligible days',response.data)
        self.assertNotIn(b'data-day="2026-12-24"',response.data)

    def test_30_days_and_weight_one_reading_per_day_chart(self):
        self.login()
        response=self.client.get("/reports?view=averages&days=30")
        self.assertIn(b"4 of 30",self.metric_card(response,"steps"))
        self.sheet.assert_called_once_with(reference_date=date(2026,12,23),days_back=29)
        self.sheet.reset_mock()
        response=self.client.get("/reports?view=weight")
        self.sheet.assert_called_once_with(reference_date=date(2026,12,24),days_back=29)
        self.assertIn(b"4 of 30",response.data)
        self.assertRegex(response.data,rb'<svg[^>]+role="img"')
        self.assertIn(b"240 lb",response.data)
        self.assertNotIn(b"241 lb",response.data)
        self.assertIn(b"239 lb",response.data)
        self.assertNotIn(b"260 lb",response.data)
        self.assertEqual(response.data.count(b'data-weight-day="2026-12-23"'),1)
        self.assertEqual(response.data.count(b'data-weight-day="2026-12-24"'),1)
        self.assertIn(b"Includes today",response.data)
        self.assertRegex(response.data,rb'data-weight-day="2026-12-24"[^>]*>.*?Today.*?239 lb')
        self.assertLess(response.data.index(b'data-weight-day="2026-12-24"'),response.data.index(b'data-weight-day="2026-12-23"'))

    def test_weight_history_latest_today_and_30_day_boundary(self):
        self.rows.extend([self.row("11/24/2026 05:00 AM",weight="255"),
                          self.row("11/25/2026 05:00 AM",weight="254"),
                          self.row("12/24/2026 07:00 AM",weight="238.5"),
                          self.row("12/24/2026 08:00 AM",weight="invalid")])
        self.login()
        response=self.client.get("/reports?view=weight")
        self.assertIn(b"Nov 25, 2026",response.data)
        self.assertNotIn(b'data-weight-day="2026-11-24"',response.data)
        self.assertIn(b'data-weight-day="2026-11-25"',response.data)
        self.assertEqual(response.data.count(b'data-weight-day="2026-12-24"'),1)
        self.assertRegex(response.data,rb'data-weight-day="2026-12-24"[^>]*>.*?Today.*?238.5 lb')

    def test_weight_history_explicit_today_missing_without_zero(self):
        self.rows=[r for r in self.rows if not r[0].startswith("12/24/2026")]
        self.login()
        response=self.client.get("/reports?view=weight")
        self.assertIn(b"Today's weight has not been recorded",response.data)
        self.assertNotIn(b'data-weight-day="2026-12-24"',response.data)

    def test_heart_history_missing_and_including_today(self):
        self.login();response=self.client.get("/reports?view=heart&days=14")
        self.assertEqual(response.status_code,200)
        self.sheet.assert_called_once_with(reference_date=date(2026,12,24),days_back=13)
        self.assertIn(b"3 of 14",self.metric_card(response,"resting_heart_rate"))
        self.assertIn(b"2 of 14",self.metric_card(response,"hrv"))
        self.assertIn(b"Not recorded",self.metric_card(response,"blood_pressure"))
        self.assertIn(b"Includes today",response.data)
        self.assertIn(b"does not diagnose",response.data)

    def test_goals_latest_weight_and_saved_calorie_target_no_recalculation(self):
        self.login()
        goal=goals.create_weight_goal(start_date=date(2026,12,1),start_weight=250,target_weight=200,
                                     target_date=date(2027,12,1))
        calculation=goals.calculate_weight_goal(current_date=date(2026,12,20),current_weight=244,
            target_weight=200,target_date=date(2027,12,1),average_daily_burn=2400,burn_days=6)
        goals.save_weight_goal_calculation(weight_goal_id=goal["weight_goal_id"],calculation=calculation)
        saved=goals.get_latest_weight_goal_calculation(goal["weight_goal_id"])
        response=self.client.get("/reports?view=goals")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"239 lb",response.data)
        self.assertIn(b"39 lb",response.data)
        self.assertIn(b"11 lb",response.data)
        self.assertIn(b"2026-12-20",response.data)
        self.assertIn(b"Saved calorie target",response.data)
        self.assertEqual(goals.get_latest_weight_goal_calculation(goal["weight_goal_id"]),saved)
        self.assertEqual(goals.get_active_weight_goal(),goal)

    def test_sheet_failure_still_renders_food_and_no_raw_details(self):
        self.login();self.sheet.side_effect=RuntimeError("private source error")
        response=self.client.get("/reports?view=averages&days=7")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"Health Tracker is unavailable",response.data)
        self.assertIn(b"1,900",self.metric_card(response,"dietary_cals"))
        self.assertIn(b"Not recorded",self.metric_card(response,"weight"))
        self.assertNotIn(b"private source error",response.data)

    def test_no_reader_works_with_ledger_only(self):
        self.app=private_web.create_app(secret="z"*64,password_hash=generate_password_hash("test-password"),
            today=lambda:self.day,metrics=lambda d:{},secure=False)
        self.client=self.app.test_client();self.login()
        response=self.client.get("/reports")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"Health Tracker is unavailable",response.data)
        self.assertIn(b"1,900",self.metric_card(response,"dietary_cals"))
        response=self.client.get("/reports?view=heart")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"Not recorded",self.metric_card(response,"resting_heart_rate"))

    def test_balance_uses_only_days_eligible_for_calorie_average(self):
        self.login()
        # 12/23 has known calories and burn; 12/22 has low logged calories,
        # even though it also has a valid burn. Only 12/23 qualifies.
        self.rows[-2][2]="2400"
        self.rows[-4][2]="2600"
        response=self.client.get("/reports?view=weekly")
        self.assertEqual(response.status_code,200)
        card=self.metric_card(response,"calorie_balance")
        self.assertIn(b"600 kcal",card)
        self.assertIn(b"1 of 7",card)

    def test_heart_blood_pressure_requires_pair_and_source_date(self):
        self.login()
        self.rows[-1][13:16]=["120","80","2026-12-24T06:00:00-08:00"]
        self.rows[-2][13:16]=["122","82","2026-12-23T18:00:00-08:00"]
        self.rows[-4][13:16]=["155","95","2026-12-05T06:00:00-08:00"]
        response=self.client.get("/reports?view=heart&days=7")
        card=self.metric_card(response,"blood_pressure")
        self.assertIn(b"121/81 mmHg",card)
        self.assertIn(b"2 of 7",card)
        self.assertIn(b"120/80 mmHg",card)
        self.assertNotIn(b"155/95",card)

    def test_progress_periods_single_read_and_exact_completed_dates(self):
        self.login()
        self.bot.build_completed_day_report_data=Mock(wraps=bot_app.build_completed_day_report_data)
        for days,start in [(7,"2026-12-17"),(30,"2026-11-24"),(90,"2026-09-25")]:
            self.sheet.reset_mock()
            self.bot.build_completed_day_report_data.reset_mock()
            with patch("private_web_reports.read_food_days",wraps=read_food_days) as food_read:
                response=self.client.get(f"/reports?view=progress&days={days}")
            food_read.assert_called_once_with(date.fromisoformat(start),date(2026,12,23))
            self.assertEqual(response.status_code,200)
            self.sheet.assert_called_once_with(reference_date=date(2026,12,23),days_back=days-1)
            builders=self.bot.build_completed_day_report_data.call_args_list
            self.assertEqual([call.kwargs["days"] for call in builders], [30,30,30] if days==90 else [days])
            self.assertIn(f'data-day="{start}"'.encode(),response.data)
            self.assertIn(b'data-day="2026-12-23"',response.data)
            self.assertNotIn(b'data-day="2026-12-24"',response.data)
            self.assertEqual(response.data.count(b'data-day="'),days)
            self.assertEqual(len(re.findall(rb'<svg[^>]+role="img"',response.data)),5)
            self.assertIn(b"Today is excluded",response.data)
            self.assertEqual(b"260 lb" in response.data, days==90)
        self.assertEqual(self.client.get("/reports?view=progress&days=91").status_code,400)
        self.assertIn(b"Progress charts",self.client.get("/reports").data)

    def test_progress_exact_points_gaps_partial_zero_and_food_snapshot(self):
        self.login()
        self.rows.extend([
            self.row("12/18/2026 06:00 AM",weight="245"),
            self.row("12/19/2026 06:00 AM",weight="246"),
            self.row("12/19/2026 07:00 AM",weight="inf"),
            self.row("12/21/2026 06:00 AM",weight="999"),
        ])
        self.make_entry("Unknown calories",date(2026,12,23),None,5)
        self.make_entry("True zero",date(2026,12,19),0,0)
        response=self.client.get("/reports?view=progress&days=7")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"1800 kcal",response.data.replace(b",",b""))
        self.assertIn(b"140 g",response.data)
        self.assertNotIn(b"99,999",response.data)
        self.assertIn(b"Calories incomplete",response.data)
        self.assertIn(b"Protein incomplete",response.data)
        self.assertIn(b"Food log may be incomplete",response.data)
        self.assertIn(b"No food logged",response.data)
        self.assertIn(b'data-weight-trend-day="2026-12-20"',response.data)
        self.assertNotIn(b'data-weight-trend-day="2026-12-21"',response.data)
        self.assertNotIn(b'data-weight-trend-day="2026-12-22"',response.data)
        self.assertIn(b'data-weight-trend-day="2026-12-23"',response.data)
        self.assertIn(b"245 lb",response.data)
        self.assertNotIn(b"999 lb",response.data)
        self.assertNotIn(b"241 lb",response.data)
        self.assertNotIn(b"239 lb",response.data)
        self.assertIn(b"0 kcal",response.data)
        self.assertIn(b"0 g",response.data)
        self.assertIn(b"Not recorded",response.data)
        day22=re.search(rb'<tr data-day="2026-12-22">.*?</tr>',response.data,re.S)[0]
        self.assertIn(b'<td>0</td><td>Not recorded</td>',day22)
        self.assertIn(b'7-day mean 245 lb',response.data)
        self.assertIn(b'7-day mean 243.8 lb',response.data)
        # No trend segment connects the gap in the measurement dates.
        self.assertNotIn(b'<polyline',response.data)

    def test_progress_empty_unavailable_sources_and_finite_coordinates(self):
        self.login()
        self.sheet.side_effect=RuntimeError("sensitive read failure")
        with patch("private_web_reports.read_food_days",side_effect=RuntimeError("private database error")):
            response=self.client.get("/reports?view=progress&days=90")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"Food Ledger unavailable",response.data)
        self.assertIn(b"Health Tracker is unavailable",response.data)
        self.assertIn(b"No recorded values",response.data)
        self.assertNotRegex(response.data,rb'<svg[^>]+role="img"')
        self.assertNotIn(b"sensitive read failure",response.data)
        self.assertNotIn(b"private database error",response.data)
        self.sheet.side_effect=lambda **kw:[self.row("12/20/2026 06:00 AM",steps="1e308")]
        response=self.client.get("/reports?view=progress&days=7")
        self.assertEqual(response.status_code,200)
        self.assertNotRegex(response.data,rb'(?:x|y|cx|cy|width|height)="(?:nan|inf|-inf)"')

    def test_progress_weight_trend_line_only_adjacent_observed_days(self):
        self.login()
        self.rows.extend([
            self.row("12/18/2026 06:00 AM",weight="245"),
            self.row("12/19/2026 06:00 AM",weight="246"),
            self.row("12/21/2026 06:00 AM",weight="243"),
        ])
        response=self.client.get("/reports?view=progress&days=7")
        self.assertEqual(response.status_code,200)
        # A line from Dec 20 to Dec 21, but no line across missing Dec 22.
        segments=re.findall(rb'<polyline points="([^"]+)"',response.data)
        self.assertEqual(len(segments),1)
        self.assertEqual(len(segments[0].split()),2)
        self.assertIn(b'data-weight-trend-day="2026-12-21"',response.data)
        self.assertNotIn(b'data-weight-trend-day="2026-12-22"',response.data)
        self.assertIn(b'7-day mean 244.5 lb',response.data)

    def test_weekly_coaching_view_consistent_coverage(self):
        self.login()
        with patch.object(goals,"get_latest_weight_goal_calculation",
                          return_value={"calorie_target_low":1800,"calorie_target_high":1950}):
            response=self.client.get("/reports?view=coaching")
        self.assertEqual(response.status_code,200)
        self.sheet.assert_called_once_with(reference_date=date(2026,12,23),days_back=6)
        self.assertIn(b"Weekly coaching review",response.data)
        self.assertIn(b"Calories: 1 of 2 eligible days",response.data)
        self.assertIn(b"Protein: 1 of 1 eligible days",response.data)
        self.assertIn(b"3 of 7 days have food logged",response.data)
        self.assertIn(b"6h 30m",response.data)
        self.assertIn(b"Next-week focus",response.data)
        self.assertNotIn(b"99,999",response.data)

    def test_weekly_coaching_preserves_ledger_when_health_source_fails(self):
        self.login()
        self.sheet.side_effect=RuntimeError("unavailable")
        response=self.client.get("/reports?view=coaching")
        self.assertEqual(response.status_code,200)
        self.assertIn(b"Health Tracker is unavailable",response.data)
        self.assertIn(b"Protein: 1 of 1 eligible days",response.data)
        self.assertIn(b"Weight: not recorded",response.data)
