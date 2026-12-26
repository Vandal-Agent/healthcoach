"""Private, explicit read-only exports of frozen Food Ledger and Tracker records."""
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta
from math import isfinite
from pathlib import Path
import csv
import io
import sqlite3
import unicodedata

from flask import abort, Response, render_template, request
from food import ledger

MAX_DAYS=90
MAX_ENTRIES=10000
FOOD_COLUMNS=(
    ("entry_date","date"),("day_status","day_status"),("meal_category","meal"),("food_entry_id","entry_id"),
    ("canonical_name","food_name"),("brand","brand"),("restaurant","restaurant"),
    ("quantity","quantity_servings"),("snapshot_serving_amount","saved_serving_amount"),
    ("snapshot_serving_unit","saved_serving_unit"),("nutrition_version_id","nutrition_version_id"),("snapshot_version","nutrition_version"),
    ("snapshot_verification","nutrition_status"),("quantity_is_estimated","quantity_estimated"),
    ("user_confirmed","user_confirmed"),("calories","calories_kcal"),("protein_g","protein_g"),
    ("carbohydrates_g","carbohydrates_g"),("fat_g","fat_g"),("fiber_g","fiber_g"),
    ("sugar_g","sugar_g"),("sodium_mg","sodium_mg"),
)
HEALTH_COLUMNS=(
    ("day","date"),("day_status","day_status"),("weight","weight_lb"),
    ("steps","steps"),("exercise_minutes","exercise_minutes"),("sleep_hours","sleep_hours"),
    ("total_burn","total_calories_burned_kcal"),("active_calories","active_calories_burned_kcal"),
    ("resting_heart_rate","resting_heart_rate_bpm"),("hrv","hrv_ms"),
    ("cardio_fitness","cardio_fitness_ml_kg_min"),("walking_heart_rate_average","walking_heart_rate_bpm"),
    ("blood_pressure_systolic","bp_systolic_mmhg"),("blood_pressure_diastolic","bp_diastolic_mmhg"),
    ("blood_pressure_measured_at","bp_measured_at"),
)


def period(start,end,current):
    try:
        first=date.fromisoformat(start)
        last=date.fromisoformat(end)
        if first.isoformat()!=start or last.isoformat()!=end:
            raise ValueError
    except (TypeError,ValueError):
        abort(400,"Choose valid start and end dates.")
    if first<date(1900,1,1) or not first<=last<=current or (last-first).days>=MAX_DAYS:
        abort(400,"Choose an inclusive range of 1 to 90 days, ending no later than today.")
    return first,last


def days_between(first,last):
    return (first+timedelta(days=i) for i in range((last-first).days+1))


def status(day,current):
    return "in-progress" if day==current or day==current.isoformat() else "past-day"


def readonly():
    # Use the Ledger's current DB path, but do not initialize or migrate it.
    connection=sqlite3.connect(Path(ledger.DATABASE_PATH).resolve().as_uri()+"?mode=ro",uri=True)
    connection.row_factory=sqlite3.Row
    return connection


def food_rows(first,last,current):
    try:
        with closing(readonly()) as db:
            rows=db.execute("""
                SELECT e.entry_date,e.meal_category,e.food_entry_id,e.nutrition_version_id,e.quantity,e.quantity_is_estimated,e.user_confirmed,
                       e.calories,e.protein_g,e.carbohydrates_g,e.fat_g,e.fiber_g,e.sugar_g,e.sodium_mg,
                       CASE WHEN f.verification_source='quick_calorie_diary_only'
                            THEN n.source_item_id ELSE f.canonical_name END AS canonical_name,
                       f.brand,f.restaurant,n.serving_amount AS snapshot_serving_amount,
                       n.serving_unit AS snapshot_serving_unit,n.version_number AS snapshot_version,
                       n.verification_status AS snapshot_verification
                FROM food_entries e JOIN foods f ON f.food_id=e.food_id
                LEFT JOIN nutrition_versions n ON n.food_id=e.food_id AND n.nutrition_version_id=e.nutrition_version_id
                WHERE e.entry_date BETWEEN ? AND ?
                ORDER BY e.entry_date,e.food_entry_id LIMIT ?
            """,(first.isoformat(),last.isoformat(),MAX_ENTRIES+1)).fetchall()
    except (sqlite3.Error,OSError):
        abort(503,"Food Ledger is unavailable. No food export was created.")
    if len(rows)>MAX_ENTRIES:
        abort(400,"This range has too many food entries. Select a shorter date range.")
    return [{**dict(r),"day_status":status(r["entry_date"],current)} for r in rows]


def safe_numeric(value):
    if value is None or isinstance(value,bool):
        return None
    try:
        numeric=float(value)
    except (TypeError,ValueError,OverflowError):
        return None
    return numeric if isfinite(numeric) and numeric>=0 else None


def metric(key,value):
    n=safe_numeric(value)
    if n is None:
        return None
    if key=="weight" and not 50<=n<=700:
        return None
    if key=="sleep_hours" and not 0<n<=24:
        return None
    if key in {"resting_heart_rate","hrv","cardio_fitness","walking_heart_rate_average",
               "blood_pressure_systolic","blood_pressure_diastolic"} and n<=0:
        return None
    return n


def health_rows(reader,first,last,current):
    try:
        data=reader(last,"export",(last-first).days+1) if reader else None
        if not data or not data.get("sheet_available"):
            return None
        completed=data["completed"]["records_by_date"]
        heart={str(r["date"]):r for r in data["heart"]["days"]}
    except Exception:
        return None
    records=[]
    for day in days_between(first,last):
        c=completed.get(day) or completed.get(day.isoformat()) or {}
        h=heart.get(day.isoformat()) or {}
        row={"day":day.isoformat(),"day_status":status(day,current)}
        for k,_ in HEALTH_COLUMNS[2:8]:
            row[k]=metric(k,c.get(k))
        for k,_ in HEALTH_COLUMNS[8:-1]:
            row[k]=metric(k,h.get(k))
        timestamp=h.get("blood_pressure_measured_at")
        if timestamp and row["blood_pressure_systolic"] is not None and row["blood_pressure_diastolic"] is not None:
            row["blood_pressure_measured_at"]=str(timestamp)[:100]
        else:
            row["blood_pressure_systolic"]=row["blood_pressure_diastolic"]=row["blood_pressure_measured_at"]=None
        records.append(row)
    return records


def csv_cell(value):
    if value is None:
        return ""
    if isinstance(value,(int,float)):
        return value if isfinite(value) else ""
    # Quoting alone is insufficient for formulas in spreadsheets. Neutralize
    # leading formula/control characters (including disguised fullwidth forms).
    text=str(value)
    normalized=unicodedata.normalize("NFKC",text)
    first=normalized
    while first and (first[0].isspace() or unicodedata.category(first[0]) in {"Cc","Cf"}):
        first=first[1:]
    if first.startswith(("=","+","-","@")) or normalized.startswith(("\t","\r","\n")):
        return "'"+text
    return text


def csv_response(rows,columns,kind,first,last):
    output=io.StringIO(newline="")
    writer=csv.writer(output,quoting=csv.QUOTE_ALL)
    writer.writerow([header for _,header in columns])
    for row in rows:
        writer.writerow([csv_cell(row.get(key)) for key,_ in columns])
    return Response("\ufeff"+output.getvalue(),mimetype="text/csv",
        headers={"Content-Disposition":f'attachment; filename="healthcoach-{kind}-{first}-{last}.csv"'})

def daily_summary(first,last,current,foods,health):
    grouped=defaultdict(list)
    for entry in foods:
        grouped[entry["entry_date"]].append(entry)
    metrics={r["day"]:r for r in (health or [])}
    result=[]
    for day in days_between(first,last):
        key=day.isoformat()
        entries=grouped[key]
        r={"day":key,"day_status":status(day,current),"entry_count":len(entries),**metrics.get(key,{})}
        for nutrient in ("calories","protein_g"):
            values=[v for e in entries if (v:=safe_numeric(e.get(nutrient))) is not None]
            r[nutrient]=sum(values) if values else None
            r[nutrient+"_partial"]=len(values)<len(entries)
        result.append(r)
    return result

def register_export_routes(app,*,reader,today):
    @app.route("/reports/export",methods=["GET","POST"])
    def export_data():
        current=today()
        if request.method=="GET":
            return render_template("export_data.html",start=current-timedelta(days=7),end=current-timedelta(days=1),current=current)
        first,last=period(request.form.get("start"),request.form.get("end"),current)
        kind=request.form.get("format")
        if kind=="food":
            return csv_response(food_rows(first,last,current),FOOD_COLUMNS,kind,first,last)
        if kind=="health":
            health=health_rows(reader,first,last,current)
            if health is None:
                abort(503,"Health Tracker is unavailable. No health export was created. Try again later.")
            return csv_response(health,HEALTH_COLUMNS,kind,first,last)
        if kind=="print":
            foods=food_rows(first,last,current)
            health=health_rows(reader,first,last,current)
            return render_template("export_print.html",start=first,end=last,rows=daily_summary(first,last,current,foods,health),
                health_available=health is not None)
        abort(400,"Choose a data export format.")
