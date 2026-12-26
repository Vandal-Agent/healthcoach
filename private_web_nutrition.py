"""Read-only private nutrition breakdown of exact food ledger snapshots."""
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from math import fsum
import sqlite3

from flask import abort, render_template, request
from food import ledger
from food.daily_coaching import number

METRICS = (
    ("calories","Calories","kcal"),
    ("protein_g","Protein","g"),
    ("carbohydrates_g","Carbohydrates","g"),
    ("fat_g","Fat","g"),
    ("fiber_g","Fiber","g"),
    ("sugar_g","Sugar","g"),
    ("sodium_mg","Sodium","mg"),
)


def read_nutrition_entries(day):
    """Read saved totals and verification/serving metadata from each exact linked version."""
    # Explicitly read-only: direct navigation must not create or migrate
    # a missing/unavailable database. The route reports a controlled error.
    uri=Path(ledger.DATABASE_PATH).resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True)) as connection:
        connection.row_factory=sqlite3.Row
        rows=connection.execute("""
            SELECT e.*, CASE WHEN f.verification_source='quick_calorie_diary_only' THEN n.source_item_id ELSE f.canonical_name END AS canonical_name, f.brand, f.restaurant,
                   n.version_number AS snapshot_version,
                   n.serving_amount AS snapshot_serving_amount,
                   n.serving_unit AS snapshot_serving_unit,
                   n.verification_status AS snapshot_verification
            FROM food_entries e
            JOIN foods f ON f.food_id=e.food_id
            LEFT JOIN nutrition_versions n
                ON n.nutrition_version_id=e.nutrition_version_id AND n.food_id=e.food_id
            WHERE e.entry_date=?
            ORDER BY e.food_entry_id
            """,(day.isoformat(),)).fetchall()
    return [dict(row) for row in rows]


def summarize(entries, key):
    known=[value for entry in entries if (value:=number(entry.get(key))) is not None]
    return {"value":fsum(known) if known else None,
            "count":len(known),"total":len(entries),
            "partial":0<len(known)<len(entries)}


def contributors(entries,key):
    groups=defaultdict(list)
    for entry in entries:
        # Stable identity & exact immutable version, not just current display
        # name. A changed package serving must appear separately.
        groups[(entry["food_id"],entry["nutrition_version_id"])].append(entry)
    result=[]
    for rows in groups.values():
        summary=summarize(rows,key)
        if summary["value"] is None or summary["value"]<=0:
            continue
        first=rows[0]
        result.append({"name":first["canonical_name"],"brand":first.get("brand"),
                       "restaurant":first.get("restaurant"),"version":first.get("snapshot_version"),
                       "serving_amount":first.get("snapshot_serving_amount"),
                       "serving_unit":first.get("snapshot_serving_unit"),
                       "quantity":fsum(float(row["quantity"]) for row in rows),
                       "estimated_amount":any(row.get("quantity_is_estimated") for row in rows),
                       "verification":first.get("snapshot_verification"),**summary})
    result.sort(key=lambda r:(-r["value"],r["name"].casefold(),r["version"] or 0))
    return result[:10]


def display_value(value):
    if value is None:
        return "Not recorded"
    if 0 < value < 0.001:
        return "<0.001"
    return f"{value:,.3f}".rstrip("0").rstrip(".")


def register_nutrition_routes(app, *, selected_day):
    """The parent app enforces authentication and date policy."""
    @app.get("/nutrition")
    def nutrition():
        day=selected_day(request.args.get("day"))
        metric=request.args.get("nutrient","calories")
        selected=next((m for m in METRICS if m[0]==metric),None)
        if selected is None:
            abort(400,"Choose a listed nutrient.")
        try:
            entries=read_nutrition_entries(day)
        except sqlite3.Error:
            abort(503, "Food Ledger is temporarily unavailable. Try again shortly.")
        cards=[{"key":key,"label":label,"unit":unit,**summarize(entries,key)}
               for key,label,unit in METRICS]
        warnings={"estimated_amount":any(e.get("quantity_is_estimated") for e in entries),
                  "estimated_nutrition":any(e.get("snapshot_verification")=="estimated" for e in entries),
                  "unverified":any(e.get("snapshot_verification") not in ("estimated","verified") for e in entries)}
        return render_template("nutrition.html",day=day,cards=cards,selected=selected,
                               entries_count=len(entries),foods=contributors(entries,metric),
                               warnings=warnings,display_value=display_value)
