from datetime import date, timedelta
from unittest import TestCase
from food.food_patterns import build_food_patterns

END = date(2026, 12, 24)
START = END-timedelta(days=27)

def entry(name, calories, protein, meal="breakfast", reviewed=False):
    return {"canonical_name":name,"food_id":1,"calories":calories,"protein_g":protein,
            "meal_category":meal,"review_confirmed":reviewed,"is_quick_calorie":False}

class PatternsTests(TestCase):
    def test_sufficient_comparisons_for_food_and_meal(self):
        rows={}
        for i in range(16):
            day=START+timedelta(days=i)
            high=i%2==0
            rows[day]=[entry("Protein breakfast",400,60 if high else 20),
                       entry("Lunch",700,45,"lunch"),
                       entry("Dinner",600,35,"dinner")]
            if high:
                rows[day].append(entry("Chips",250,2,"afternoon snack"))
        result=build_food_patterns(END,rows,threshold=1500)
        self.assertEqual(result["eligible_calories"],16)
        self.assertEqual(result["eligible_protein"],16)
        chip=next(p for p in result["foods"] if p["name"]=="Chips")
        self.assertEqual((chip["with_count"],chip["without_count"],chip["difference"]),(8,8,250))
        breakfast=next(p for p in result["meals"] if p["meal"]=="breakfast")
        self.assertEqual((breakfast["hit_count"],breakfast["below_count"]),(8,8))
        self.assertEqual((breakfast["hit_average"],breakfast["below_average"]),(60,20))
        self.assertEqual(result["not_logged"],12)

    def test_low_partial_confirmed_without_false_zero(self):
        rows={START:[entry("Low log",800,30)],
              START+timedelta(days=1):[entry("Reviewed",800,30,reviewed=True)],
              START+timedelta(days=2):[entry("Unknown calories",None,30,reviewed=True)],
              START+timedelta(days=3):[entry("Unknown protein",1700,None,reviewed=True)],
              START+timedelta(days=4):[entry("Water",0,0,reviewed=True)],
              END+timedelta(days=1):[entry("Today",1900,150)]}
        result=build_food_patterns(END,rows,threshold=1500)
        self.assertEqual(result["eligible_calories"],2)
        self.assertEqual(result["eligible_protein"],1)
        self.assertEqual(result["confirmed"],4)
        self.assertEqual(result["foods"],[])
        self.assertEqual(result["meals"],[])
        self.assertIsNone(result["weekend"])
        self.assertEqual(result["incomplete_calories"],3)

    def test_no_food_comparison_for_small_or_universal_samples(self):
        rows={START+timedelta(days=i):[entry("Every day",1700,130)] for i in range(10)}
        rows[START].append(entry("Uncommon",900,1))
        result=build_food_patterns(END,rows,threshold=1500)
        self.assertFalse(result["foods"])
        self.assertFalse(result["meals"])

    def test_weekday_weekend_uses_recorded_days_only(self):
        rows={END-timedelta(days=i):[entry("Meal",1800+(200 if (END-timedelta(days=i)).weekday()>=5 else 0),130)]
              for i in range(28)}
        result=build_food_patterns(END,rows,threshold=1500)
        self.assertEqual(result["weekend"]["weekday_count"],20)
        self.assertEqual(result["weekend"]["weekend_count"],8)
        self.assertEqual(result["weekend"]["weekday_average"],1800)
        self.assertEqual(result["weekend"]["weekend_average"],2000)
