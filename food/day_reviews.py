"""Durable, exact-entry reminders of voluntary Food Ledger review."""
from datetime import date
from hashlib import sha256
from json import dumps
from pathlib import Path
from food import database

_FINGERPRINT_FIELDS=("food_entry_id","entry_date","food_id","nutrition_version_id","meal_category",
    "quantity","calories","protein_g","carbohydrates_g","fat_g","fiber_g","sugar_g",
    "sodium_mg","updated_at","quantity_is_estimated","user_confirmed")


def review_fingerprint(entries):
    rows=[[entry.get(key) for key in _FINGERPRINT_FIELDS] for entry in
          sorted(entries,key=lambda e:e["food_entry_id"])]
    return sha256(dumps(rows,separators=(",",":"),ensure_ascii=False).encode()).hexdigest()


def _rows(conn,start,end):
    found=conn.execute("""
        SELECT e.food_entry_id,e.entry_date,e.food_id,e.nutrition_version_id,
               e.meal_category,e.quantity,e.calories,e.protein_g,e.carbohydrates_g,
               e.fat_g,e.fiber_g,e.sugar_g,e.sodium_mg,e.updated_at,
               e.quantity_is_estimated,e.user_confirmed,
               CASE WHEN f.verification_source='quick_calorie_diary_only'
                    THEN n.source_item_id ELSE f.canonical_name END AS canonical_name,
               (f.verification_source='quick_calorie_diary_only') AS is_quick_calorie,
               f.brand,f.restaurant
        FROM food_entries e JOIN foods f ON f.food_id=e.food_id
        LEFT JOIN nutrition_versions n ON n.nutrition_version_id=e.nutrition_version_id
        WHERE e.entry_date BETWEEN ? AND ? ORDER BY e.entry_date,e.food_entry_id
        """,(str(start),str(end))).fetchall()
    grouped={}
    for row in found:
        item=dict(row); day=date.fromisoformat(item["entry_date"])
        grouped.setdefault(day,[]).append(item)
    return grouped


def _exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='food_day_reviews'").fetchone() is not None


def read_reviewed_food_days(start,end):
    """One read-only snapshot of a date range; never creates review storage."""
    path=database.DATABASE_PATH
    if not Path(path).is_file():
        raise FileNotFoundError("Food Ledger unavailable.")
    with database.get_connection(path) as conn:
        conn.execute("BEGIN")
        grouped=_rows(conn,start,end)
        reviews=conn.execute("SELECT entry_date,fingerprint FROM food_day_reviews WHERE entry_date BETWEEN ? AND ?",
                             (str(start),str(end))).fetchall() if _exists(conn) else []
        confirmed=set()
        for review in reviews:
            day=date.fromisoformat(review["entry_date"])
            if review["fingerprint"]==review_fingerprint(grouped.get(day,[])):
                confirmed.add(day)
        for day,entries in grouped.items():
            for entry in entries:
                entry["review_confirmed"]=day in confirmed
    return grouped,confirmed


def confirm_food_day(day, *, expected_fingerprint=None):
    """Record only the currently reviewed snapshot; never create/change diary entries."""
    day=date.fromisoformat(str(day))
    path=database.DATABASE_PATH
    if not Path(path).is_file():
        raise FileNotFoundError("Food Ledger unavailable.")
    with database.get_connection(path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows=_rows(conn,day,day).get(day,[])
        fingerprint=review_fingerprint(rows)
        if expected_fingerprint is not None and fingerprint!=expected_fingerprint:
            raise ValueError("The food log changed. Review the day again before confirming.")
        conn.execute("""CREATE TABLE IF NOT EXISTS food_day_reviews (
          entry_date TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, confirmed_at TEXT NOT NULL
        )""")
        conn.execute("""INSERT INTO food_day_reviews(entry_date,fingerprint,confirmed_at)
          VALUES (?,?,?) ON CONFLICT(entry_date) DO UPDATE SET
          fingerprint=excluded.fingerprint,confirmed_at=excluded.confirmed_at
        """,(str(day),fingerprint,database.current_timestamp()))
    return fingerprint
