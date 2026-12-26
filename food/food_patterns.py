"""Conservative descriptive associations in recorded food data, not causal advice."""
from datetime import timedelta
from math import isfinite
from statistics import mean

from food.daily_coaching import number, DAILY_PROTEIN_GOAL_G

MIN_GROUP = 4
MIN_CALORIE_DIFFERENCE = 100
MIN_PROTEIN_DIFFERENCE = 5
MEALS = ("before breakfast","breakfast","school snack","lunch","afternoon snack","dinner","dessert")


def classify_day(entries, threshold):
    """A confirmation concerns logging coverage, never fills unknown nutrients."""
    if not entries:
        return {"calories":None,"protein":None,"confirmed":False,
                "cal_eligible":False,"protein_eligible":False,"balance_eligible":False}
    def total(key):
        values=[number(e.get(key)) for e in entries]
        known=[v for v in values if v is not None]
        result=sum(known) if known else None
        if result is None or not isfinite(result):
            return None, False
        return result, len(known)==len(entries)
    calories,cal_known=total("calories")
    protein,protein_known=total("protein_g")
    confirmed=all(e.get("review_confirmed") is True for e in entries)
    ordinary=cal_known and calories>=threshold
    eligible=cal_known and calories>0 and (ordinary or confirmed)
    return {"calories":calories,"protein":protein,"confirmed":confirmed,
            "cal_eligible":eligible,"protein_eligible":eligible and protein_known,
            "balance_eligible":ordinary}


def build_food_patterns(end, by_day, *, threshold=1500):
    """Compare at least four days per group, always show coverage denominators."""
    days=[end-timedelta(days=i) for i in range(27,-1,-1)]
    by_day=by_day or {}
    records=[]
    for day in days:
        entries=by_day.get(day,[])
        records.append({"day":day,"entries":entries,**classify_day(entries,threshold)})
    cal=[r for r in records if r["cal_eligible"]]
    protein=[r for r in records if r["protein_eligible"]]
    # The food name/brand you see in the diary; never collapse different brands
    # or the generic internal quick-calorie anchor into one food.
    def identity(e):
        if e.get("is_quick_calorie"):
            return None
        name=str(e.get("canonical_name") or "").strip()
        brand=str(e.get("restaurant") or e.get("brand") or "").strip()
        if not name: return None
        return f"{name} ({brand})" if brand else name
    food_days={}
    for r in cal:
        for name in {identity(e) for e in r["entries"]}-{None}:
            key=name.casefold()
            food_days.setdefault(key,{"name":name,"days":set()})["days"].add(r["day"])
    foods=[]
    for item in food_days.values():
        with_values=[r["calories"] for r in cal if r["day"] in item["days"]]
        without=[r["calories"] for r in cal if r["day"] not in item["days"]]
        if min(len(with_values),len(without))<MIN_GROUP: continue
        a,b=mean(with_values),mean(without)
        diff=a-b
        if abs(diff)<MIN_CALORIE_DIFFERENCE: continue
        foods.append({"name":item["name"],"with_count":len(with_values),"without_count":len(without),
                      "with_average":a,"without_average":b,"difference":diff})
    foods.sort(key=lambda f:(-abs(f["difference"]),f["name"].casefold()))
    meal_patterns=[]
    for meal in MEALS:
        hits,below=[],[]
        for r in protein:
            entries=[e for e in r["entries"] if e["meal_category"]==meal]
            if not entries: continue
            amount=sum(number(e["protein_g"]) for e in entries)
            (hits if r["protein"]>=DAILY_PROTEIN_GOAL_G else below).append(amount)
        if min(len(hits),len(below))<MIN_GROUP: continue
        a,b=mean(hits),mean(below)
        if abs(a-b)<MIN_PROTEIN_DIFFERENCE: continue
        meal_patterns.append({"meal":meal,"hit_count":len(hits),"below_count":len(below),
                              "hit_average":a,"below_average":b,"difference":a-b})
    meal_patterns.sort(key=lambda m:-abs(m["difference"]))
    weekdays=[r["calories"] for r in cal if r["day"].weekday()<5]
    weekends=[r["calories"] for r in cal if r["day"].weekday()>=5]
    weekend=None
    if min(len(weekdays),len(weekends))>=MIN_GROUP:
        weekend={"weekday_count":len(weekdays),"weekend_count":len(weekends),
                 "weekday_average":mean(weekdays),"weekend_average":mean(weekends)}
    return {"start":days[0],"end":end,"eligible_calories":len(cal),
            "eligible_protein":len(protein),"confirmed":sum(r["confirmed"] for r in records),
            "not_logged":sum(not r["entries"] for r in records),
            "incomplete_calories":sum(bool(r["entries"]) and not r["cal_eligible"] for r in records),
            "protein_hits":sum(r["protein"]>=DAILY_PROTEIN_GOAL_G for r in protein),
            "foods":foods[:6],"meals":meal_patterns,"weekend":weekend,
            "review_days":[r for r in records if not r["cal_eligible"] or not r["protein_eligible"]],
            "min_group":MIN_GROUP,"threshold":threshold,"protein_goal":DAILY_PROTEIN_GOAL_G}
