"""Read-only private mobile reports, using existing Tracker and Ledger semantics."""
from datetime import date, timedelta
from math import isfinite

from flask import abort, render_template, request

from private_web_progress import progress_charts
from food.weekly_coaching import build_weekly_review
from food import goals, ledger
from food.day_reviews import read_reviewed_food_days
from food.food_patterns import classify_day
from food.daily_coaching import (DAILY_PROTEIN_GOAL_G, EARLY_PROTEIN_MEALS,
                                 calorie_range, goal_target, number, nutrient_summary)

DEFAULT_REVIEW_THRESHOLD = 1500
HEALTH_METRICS = (
    ("weight", "Weight", "lb"), ("steps", "Steps", ""),
    ("exercise_minutes", "Exercise", "min"), ("sleep_hours", "Sleep", ""),
    ("total_burn", "Total calories burned", "kcal"),
    ("active_calories", "Active calories burned", "kcal"),
)
FOOD_METRICS = (
    ("dietary_cals", "Calories logged", "kcal"), ("protein", "Protein logged", "g"),
)
HEART_METRICS = (
    ("resting_heart_rate", "Resting heart rate", "bpm", "average_resting_heart_rate", "resting_heart_rate_entries"),
    ("hrv", "Heart rate variability (HRV)", "ms", "average_hrv", "hrv_entries"),
    ("cardio_fitness", "Cardio fitness", "mL/kg/min", "average_cardio_fitness", "cardio_fitness_entries"),
    ("walking_heart_rate_average", "Walking heart rate", "bpm", "average_walking_heart_rate", "walking_heart_rate_entries"),
    ("exercise_minutes", "Exercise", "min", "average_exercise_minutes", "exercise_entries"),
    ("sleep_hours", "Sleep", "", "average_sleep", "sleep_entries"),
    ("weight", "Weight", "lb", "average_weight", "weight_entries"),
)
TODAY_VIEWS = {"heart", "goals", "weight"}
VIEWS = {"weekly": (7,), "coaching": (7,), "averages": (7, 30), "weight": (30,), "heart": (7, 14, 30), "goals": (30,), "progress": (7, 30, 90)}


def make_reports_reader(bot):
    """Lazily reuse the Telegram report builders; never initialize goals or send a message."""
    def read(reference_date, view, days):
        result = {"sheet_available":False, "completed":{}, "heart":{},
                  "activity_goals":[], "review_threshold":DEFAULT_REVIEW_THRESHOLD}
        threshold = number(getattr(bot, "MORNING_FOOD_REVIEW_THRESHOLD",DEFAULT_REVIEW_THRESHOLD))
        if threshold and threshold <= 10_000:
            result["review_threshold"] = threshold
        # Weight history includes today's official weigh-in. Weekly averages,
        # coaching and progress still use completed dates only.
        end = reference_date if view in TODAY_VIEWS or view == "export" else reference_date-timedelta(days=1)
        try:
            rows = bot.get_recent_rows_read_only(reference_date=end,days_back=days-1)
            if view == "export":
                # One read of the exact requested range, followed by bounded
                # existing 30-day builders. Export route filters exact dates.
                combined={}
                heart=[]
                for offset in range(0,days,30):
                    chunk_end=end-timedelta(days=offset)
                    report=bot.build_completed_day_report_data(
                        reference_date=chunk_end+timedelta(days=1),days=30,rows=rows)
                    combined.update(report.get("records_by_date") or {})
                    history=bot.build_health_history_data(reference_date=chunk_end,days=30,rows=rows)
                    heart.extend(history.get("days") or [])
                result["completed"]={"records_by_date":combined}
                result["heart"]={"days":heart}
            elif view == "heart":
                result["heart"] = bot.build_health_history_data(reference_date=end,days=days,rows=rows)
            else:
                # The completed-day builder excludes its reference_date;
                # tomorrow as reference includes today's latest official weight.
                completed_reference = end+timedelta(days=1)
                if view == "progress" and days == 90:
                    # Reuse the bounded completed-day builder for three disjoint
                    # 30-day windows, all from the same already-read sheet rows.
                    # Existing Telegram and report period validation is unchanged.
                    combined = {}
                    for offset in (0, 30, 60):
                        report = bot.build_completed_day_report_data(
                            reference_date=completed_reference-timedelta(days=offset),
                            days=30,rows=rows)
                        combined.update(report.get("records_by_date") or {})
                    result["completed"] = {"records_by_date":combined}
                else:
                    result["completed"] = bot.build_completed_day_report_data(
                        reference_date=completed_reference,days=days,rows=rows)
            result["sheet_available"] = True
        except Exception:
            # Food Ledger reports remain available if Sheets cannot be read.
            pass
        if view in {"weekly","goals","coaching"}:
            try:
                result["activity_goals"] = bot.get_active_goals() or []
            except Exception:
                pass
        return result
    return read


def valid_metric(key,value):
    value = number(value)
    if value is None:
        return None
    if key == "weight" and not 50 <= value <= 700:
        return None
    if key == "sleep_hours" and not 0 < value <= 24:
        return None
    return value


def format_metric(value, key="", unit=""):
    if value is None or isinstance(value,bool):
        return "Not recorded"
    try:
        value=float(value)
    except (ValueError,TypeError,OverflowError):
        return "Not recorded"
    if not isfinite(value):
        return "Not recorded"
    if key=="sleep_hours":
        hours, minutes=divmod(round(value*60),60)
        return f"{hours}h {minutes:02d}m"
    text=(f"{value:,.0f}" if key in {"steps","dietary_cals","total_burn","active_calories"}
          else f"{value:,.1f}".rstrip("0").rstrip("."))
    return f"{text} {unit}".strip()


def recorded_change(values,unit):
    valid=[v for v in values if v is not None]
    if len(valid)<2:
        return "Not enough readings"
    return f"{valid[-1]-valid[0]:+.1f} {unit}".strip()


def period_dates(end,days):
    return [end-timedelta(days=offset) for offset in range(days-1,-1,-1)]


def read_food_days(start,end):
    """One bounded snapshot, including voluntary reviews of unchanged entries."""
    grouped,_ = read_reviewed_food_days(start,end)
    return grouped


def summarize_day_food(entries,threshold):
    result={"dietary_cals":None,"protein":None,"early_protein":None,
            "cal_eligible":False,"protein_eligible":False,"early_eligible":False,
            "balance_eligible":False,"review_confirmed":False,
            "entries_count":len(entries) if entries is not None else None,
            "food_status":"Food Ledger unavailable","food_flags":[]}
    if entries is None:
        return result
    if not entries:
        result["food_status"]="No food logged"
        return result
    assessment=classify_day(entries,threshold)
    result.update(dietary_cals=assessment["calories"],protein=assessment["protein"],
                  cal_eligible=assessment["cal_eligible"],protein_eligible=assessment["protein_eligible"],
                  balance_eligible=assessment["balance_eligible"],review_confirmed=assessment["confirmed"])
    _,cal_missing=nutrient_summary(entries,"calories")
    _,protein_missing=nutrient_summary(entries,"protein_g")
    flags=[]
    if cal_missing or assessment["calories"] is None:
        flags.append("Calories incomplete")
    if protein_missing or assessment["protein"] is None:
        flags.append("Protein incomplete")
    if not assessment["cal_eligible"]:
        flags.append("Food log may be incomplete")
    early_entries=[e for e in entries if e.get("meal_category") in EARLY_PROTEIN_MEALS]
    if early_entries:
        early,early_missing=nutrient_summary(early_entries,"protein_g")
        if not early_missing:
            result["early_protein"]=early
            result["early_eligible"]=result["cal_eligible"]
    result["food_flags"]=flags
    result["food_status"]="Food log reviewed" if assessment["confirmed"] else ("Review food data" if flags else "Logged food")
    return result


def completed_records(report,end,days,food_by_date,threshold):
    records=report.get("records_by_date") or {}
    results=[]
    for day in period_dates(end,days):
        metrics=records.get(day) or records.get(day.isoformat()) or {}
        record={"day":day,**{key:valid_metric(key,metrics.get(key)) for key,_,_ in HEALTH_METRICS}}
        record.update(summarize_day_food(None if food_by_date is None else food_by_date.get(day,[]),threshold))
        results.append(record)
    return results


def summary_cards(records):
    cards=[]
    for key,label,unit in HEALTH_METRICS+FOOD_METRICS:
        eligible="cal_eligible" if key=="dietary_cals" else "protein_eligible" if key=="protein" else None
        values=[r[key] for r in records if r[key] is not None and (not eligible or r[eligible])]
        cards.append({"key":key,"label":label,"unit":unit,"average":sum(values)/len(values) if values else None,
                      "count":len(values),"food":bool(eligible)})
    return cards


def calorie_balance(records):
    values=[r["total_burn"]-r["dietary_cals"] for r in records
            if r["balance_eligible"] and r["total_burn"] is not None and r["total_burn"]>0]
    return {"average":sum(values)/len(values) if values else None,"count":len(values)}


def all_logged(records):
    count=sum(1 for r in records if (r["entries_count"] or 0)>0)
    result={"count":count,"partial_count":sum(1 for r in records if r["food_flags"]),
            "entries":sum(r["entries_count"] or 0 for r in records)}
    for field in ("dietary_cals","protein"):
        values=[r[field] for r in records if r[field] is not None]
        result[field]=sum(values) if values else None
        result[field+"_days"]=len(values)
    return result


def weekly_goals(records,active_goals):
    summaries=[]
    for label,key,target,eligible in (
        ("Daily steps","steps",goal_target(active_goals,"steps_daily"),None),
        ("Early protein (breakfast, school snack, lunch)","early_protein",goal_target(active_goals,"protein_early"),"early_eligible"),
        ("Daily protein","protein",DAILY_PROTEIN_GOAL_G,"protein_eligible"),
    ):
        if target is None:
            continue
        values=[r[key] for r in records if r.get(key) is not None and (not eligible or r[eligible])]
        summaries.append({"label":label,"target":target,"unit":"" if key=="steps" else "g",
                          "hits":sum(v>=target for v in values),"count":len(values),
                          "coverage":"eligible days" if eligible else "recorded days"})
    return summaries


def weight_chart(records):
    points=[(i,r["day"],r["weight"]) for i,r in enumerate(records) if r["weight"] is not None]
    if not points:
        return None
    lo=min(w for _,_,w in points)
    hi=max(w for _,_,w in points)
    padding=max(1.0,(hi-lo)*0.12)
    lo-=padding
    hi+=padding
    chart_points=[]
    for i,day,w in points:
        chart_points.append({"x":round(36+i*304/max(1,len(records)-1),2),
                             "y":round(12+(hi-w)*116/(hi-lo),2),"day":day,"weight":w})
    return {"points":chart_points,"line":" ".join(f"{p['x']},{p['y']}" for p in chart_points),
            "low":lo,"high":hi}


def heart_cards(history,days):
    rows=history.get("days") or []
    cards=[]
    for key,label,unit,avg_field,count_field in HEART_METRICS:
        values=[valid_metric(key,row.get(key)) for row in rows]
        avg=valid_metric(key,history.get(avg_field))
        count=history.get(count_field) or 0
        cards.append({"key":key,"label":label,"unit":unit,"average":avg,
                      "count":count,"change":recorded_change(values,unit) if key not in {"sleep_hours","exercise_minutes"} else None})
    valid_bp=[r for r in rows if r.get("blood_pressure_systolic") is not None
              and r.get("blood_pressure_diastolic") is not None and r.get("blood_pressure_measured_at") is not None]
    systolic=history.get("average_blood_pressure_systolic")
    diastolic=history.get("average_blood_pressure_diastolic")
    avg_bp=(f"{float(systolic):.0f}/{float(diastolic):.0f} mmHg"
            if number(systolic) is not None and number(diastolic) is not None else "Not recorded")
    latest=valid_bp[-1] if valid_bp else None
    return cards,{"average":avg_bp,"latest":latest,"count":history.get("blood_pressure_entries") or 0}


def goal_details(records,active_goals):
    latest=next((r for r in reversed(records) if r["weight"] is not None),None)
    goal=None
    calculation=None
    available=True
    try:
        goal=goals.get_active_weight_goal()
        if goal:
            calculation=goals.get_latest_weight_goal_calculation(goal["weight_goal_id"])
    except Exception:
        available=False
    detail={"available":available,"goal":goal,"calculation":calculation,"latest":latest,
            "calorie_range":calorie_range(calculation),"lost":None,"remaining":None,"progress":None}
    if latest and goal:
        start=number(goal.get("start_weight"))
        target=number(goal.get("target_weight"))
        if start is not None and target is not None and start>target:
            detail["lost"]=start-latest["weight"]
            detail["remaining"]=max(0,latest["weight"]-target)
            detail["progress"]=max(0,min(1,detail["lost"]/(start-target)))
    detail["steps_target"]=goal_target(active_goals,"steps_daily")
    detail["early_target"]=goal_target(active_goals,"protein_early")
    return detail


def weekly_coaching_review(data, end):
    """Shared web/Telegram review; reads the same seven completed dates."""
    threshold = number(data.get("review_threshold")) or DEFAULT_REVIEW_THRESHOLD
    try:
        food_by_date = read_food_days(end-timedelta(days=6), end)
    except Exception:
        food_by_date = None
    records = completed_records(data.get("completed") or {}, end, 7, food_by_date, threshold)
    try:
        calculation = goals.get_latest_weight_goal_calculation()
    except Exception:
        calculation = None
    review = build_weekly_review(
        records, active_goals=data.get("activity_goals") or [],
        calculation=calculation, food_available=food_by_date is not None,
    )
    review["note"] += f" Food logs below {threshold:,.0f} calories are excluded unless you confirmed a positive, fully known calorie total. Missing calories always exclude calorie scoring, and missing protein excludes protein scoring."
    if not data.get("sheet_available"):
        review["summary"].insert(0, "Health Tracker is unavailable; health readings were not assumed.")
    return review


def register_report_routes(app, *, reader, today):
    """Register a read-only route; the host's session and no-store protections apply."""
    from private_web_exports import register_export_routes
    register_export_routes(app,reader=reader,today=today)
    @app.get("/reports")
    def reports():
        view=request.args.get("view","weekly")
        if view not in VIEWS:
            abort(400,"Choose a valid report.")
        try:
            days=int(request.args.get("days",str(VIEWS[view][0])))
        except (TypeError,ValueError):
            abort(400,"Choose a valid reporting period.")
        if days not in VIEWS[view]:
            abort(400,"Choose a valid reporting period.")
        reference_date=today()
        end=reference_date if view in TODAY_VIEWS else reference_date-timedelta(days=1)
        start=end-timedelta(days=days-1)
        data={}
        try:
            if reader:
                data=reader(reference_date,view,days) or {}
        except Exception:
            # Never reveal a network/provider exception in the private UI.
            pass
        threshold=number(data.get("review_threshold")) or DEFAULT_REVIEW_THRESHOLD
        active_goals=data.get("activity_goals") or []
        context={"view":view,"days":days,"start":start,"end":end,
                 "sheet_available":bool(data.get("sheet_available")),
                 "review_threshold":threshold,"format_metric":format_metric}
        if view=="coaching":
            context.update(review=weekly_coaching_review(data,end))
        elif view=="heart":
            cards,bp=heart_cards(data.get("heart") or {},days)
            context.update(cards=cards,bp=bp)
        else:
            food_by_date=None
            if view in {"weekly","averages","progress"}:
                try:
                    food_by_date=read_food_days(start,end)
                except Exception:
                    pass
            records=completed_records(data.get("completed") or {},end,days,food_by_date,threshold)
            context.update(records=records,weight_points=[r for r in records if r["weight"] is not None])
            if view=="progress":
                # Guard against aggregate overflow (for instance from corrupt
                # imported values) instead of plotting a nonfinite total.
                for record in records:
                    for field in ("dietary_cals","protein"):
                        if record[field] is not None and not isfinite(record[field]):
                            record[field] = None
                            record["food_flags"].append(
                                "Calories total unavailable" if field=="dietary_cals" else "Protein total unavailable")
                context.update(charts=progress_charts(records),
                               food_available=food_by_date is not None)
            elif view=="goals":
                context.update(goal_detail=goal_details(records,active_goals),protein_goal=DAILY_PROTEIN_GOAL_G)
            elif view=="weight":
                context.update(today_weight=records[-1]["weight"],chart=weight_chart(records),
                               change=recorded_change([r["weight"] for r in records],"lb"))
            else:
                context.update(cards=summary_cards(records),logged=all_logged(records),
                               food_available=food_by_date is not None,balance=calorie_balance(records),
                               goal_results=weekly_goals(records,active_goals),
                               weight_change=recorded_change([r["weight"] for r in records],"lb"))
        return render_template("reports.html",**context)
