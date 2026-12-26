from datetime import date, timedelta
from unittest import TestCase
from food.adaptive_coaching import build_check_in

TODAY = date(2026, 12, 25)

def report(weights=(240, 239), burn=2400):
    dates = {}
    for i in range(1, 15):
        d = TODAY-timedelta(days=i)
        dates[d] = {"weight": weights[1] if i <= 7 else weights[0], "total_burn":burn}
    dates[TODAY] = {"weight":50, "total_burn":100000}
    dates[TODAY-timedelta(days=15)] = {"weight":700, "total_burn":100000}
    return {"sheet_available": True, "completed":{"records_by_date": dates}}

def state(target_weight=220, target_date="2027-05-01"):
    return {"goal":{"target_weight":target_weight,"target_date":target_date},
            "calculation":{"calculation_date":"2026-12-01","average_daily_burn":2400,"burn_days":7,
                "calorie_target_low":1800,"calorie_target_high":1950,"required_weekly_loss":1.0,
                "safely_reachable":1}}

class AdaptiveCoachingTests(TestCase):
    def test_exact_windows_and_estimate(self):
        result=build_check_in(report(),state(),TODAY)
        self.assertEqual(result["latest"]["weight_count"],7)
        self.assertEqual(result["earlier"]["weight_count"],7)
        self.assertEqual(result["latest"]["weight_avg"],239)
        self.assertEqual(result["earlier"]["weight_avg"],240)
        self.assertEqual(result["weekly_loss"],1)
        self.assertEqual(result["latest"]["burn_avg"],2400)
        self.assertEqual(result["latest"]["burn_count"],7)
        self.assertTrue(result["adequate"])
        self.assertEqual(result["status"],"steady")
        self.assertEqual(result["saved_range"],(1800,1950))

    def test_insufficient_weight_or_burn_gates_adaptive_suggestions(self):
        for remove_weight,remove_burn in ((5,0),(0,3)):
            data=report()
            for i in range(1,remove_weight+1):
                data["completed"]["records_by_date"][TODAY-timedelta(days=i)]["weight"]=None
            for i in range(1,remove_burn+1):
                data["completed"]["records_by_date"][TODAY-timedelta(days=i)]["total_burn"]=0
            result=build_check_in(data,state(),TODAY)
            self.assertFalse(result["adequate"])
            self.assertEqual(result["status"],"insufficient")
            self.assertNotIn("eat less",result["advice"].lower())

    def test_distinct_dates_invalid_and_duplicate_conflicts(self):
        data=report()
        records=data["completed"]["records_by_date"]
        d=TODAY-timedelta(days=1)
        records[d.isoformat()]={"weight":700,"total_burn":850}
        records[TODAY-timedelta(days=2)]["weight"]=float("nan")
        records[TODAY-timedelta(days=3)]["total_burn"]=10001
        result=build_check_in(data,state(),TODAY)
        self.assertEqual(result["latest"]["weight_count"],5)
        self.assertEqual(result["latest"]["burn_count"],5)
        self.assertEqual(result["latest"]["weight_avg"],239)

    def test_rapid_slow_burn_and_expired_goal_suggestions(self):
        self.assertEqual(build_check_in(report((240,237)),state(),TODAY)["status"],"rapid")
        self.assertEqual(build_check_in(report((240,240)),state(),TODAY)["status"],"slower")
        self.assertEqual(build_check_in(report(burn=2650),state(),TODAY)["status"],"burn_changed")
        self.assertEqual(build_check_in(report(),state(target_date="2026-12-24"),TODAY)["status"],"date_review")
        self.assertEqual(build_check_in(report(),state(target_weight=239),TODAY)["status"],"goal_reached")

    def test_unavailable_goal_or_tracker_has_no_suggestion(self):
        self.assertEqual(build_check_in({},state(),TODAY)["status"],"tracker_unavailable")
        self.assertEqual(build_check_in(report(),None,TODAY)["status"],"goal_unavailable")
        self.assertEqual(build_check_in(report(),{"goal":None,"calculation":None},TODAY)["status"],"no_goal")
        self.assertEqual(build_check_in(report(),{"goal":state()["goal"],"calculation":None},TODAY)["status"],"no_calculation")
