"""Optional meal-level targets (separate from daily goals and historical logs)."""
from math import isfinite
from pathlib import Path

from food import database
from food.daily_coaching import nutrient_summary, number

CATEGORIES = ("breakfast", "lunch", "dinner", "snack")
MEAL_MAP = {
    "breakfast": "breakfast", "lunch": "lunch", "dinner": "dinner",
    "before breakfast": "snack", "school snack": "snack",
    "afternoon snack": "snack", "dessert": "snack",
}
NUTRIENTS = {"calories": 10000, "protein": 1000}


def blank_targets():
    return {category: {key: None for key in NUTRIENTS} for category in CATEGORIES}


def _storage_exists(conn):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meal_targets'").fetchone() is not None


def _read(conn):
    targets = blank_targets()
    if _storage_exists(conn):
        for row in conn.execute("SELECT category, calories, protein FROM meal_targets"):
            category = row["category"]
            if category in targets:
                for nutrient, upper in NUTRIENTS.items():
                    value = number(row[nutrient])
                    if value is not None and 0 < value <= upper:
                        targets[category][nutrient] = value
    return targets


def load_targets():
    if not Path(database.DATABASE_PATH).is_file():
        return blank_targets()
    with database.get_connection(database.DATABASE_PATH) as conn:
        return _read(conn)


def fingerprint(targets):
    return tuple(tuple(targets[category][key] for key in NUTRIENTS)
                 for category in CATEGORIES)


def validate_targets(targets):
    if set(targets) != set(CATEGORIES):
        raise ValueError("All four meal categories are required.")
    for category in CATEGORIES:
        if set(targets[category]) != set(NUTRIENTS):
            raise ValueError("All meal target fields are required.")
        for nutrient, upper in NUTRIENTS.items():
            value = targets[category][nutrient]
            if value is not None and (
                isinstance(value, bool) or not isinstance(value, (float, int))
                or not isfinite(value) or not 0 < value <= upper
            ):
                raise ValueError(f"Enter a positive {nutrient} target up to {upper:,}, or leave it blank.")


def save_targets(targets, expected):
    """Replace only optional targets in a single atomic, stale-safe transaction."""
    validate_targets(targets)
    with database.get_connection(database.DATABASE_PATH) as conn:
        conn.execute("BEGIN IMMEDIATE")
        if fingerprint(_read(conn)) != expected:
            raise ValueError("Meal targets changed. Reopen settings and review the current values.")
        rows = [(category, values["calories"], values["protein"]) for category, values in targets.items()
                if values["calories"] is not None or values["protein"] is not None]
        if not rows and not _storage_exists(conn):
            return
        conn.execute("""CREATE TABLE IF NOT EXISTS meal_targets (
            category TEXT PRIMARY KEY CHECK(category IN ('breakfast','lunch','dinner','snack')),
            calories REAL CHECK(calories>0 AND calories<=10000),
            protein REAL CHECK(protein>0 AND protein<=1000)
        )""")
        conn.execute("DELETE FROM meal_targets")
        conn.executemany("INSERT INTO meal_targets(category,calories,protein) VALUES (?,?,?)",rows)


def target_sums(targets):
    """Only configured values are included; unconfigured is not a zero plan."""
    result = {}
    for nutrient in NUTRIENTS:
        values = [targets[category][nutrient] for category in CATEGORIES
                  if targets[category][nutrient] is not None]
        result[nutrient] = {"total": sum(values) if values else None, "count": len(values)}
    return result


def progress(entries, targets):
    """Use actual ledger snapshots, never infer missing amounts or food."""
    result = {}
    for category in CATEGORIES:
        meals = [e for e in entries if MEAL_MAP.get(e.get("meal_category")) == category]
        configured = targets[category]
        if all(v is None for v in configured.values()):
            continue
        metrics = {}
        for nutrient, field in (("calories","calories"), ("protein","protein_g")):
            target = configured[nutrient]
            if target is None:
                continue
            amount, incomplete = nutrient_summary(meals,field)
            known = any(number(e.get(field)) is not None for e in meals)
            metrics[nutrient] = {
                "target": target, "value": amount if known and isfinite(amount) else None,
                "partial": incomplete or (known and not isfinite(amount)), "logged":bool(meals),
            }
        result[category] = metrics
    return result
