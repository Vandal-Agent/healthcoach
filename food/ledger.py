from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from typing import Any

from food.database import (
    DATABASE_PATH,
    current_timestamp,
    get_connection,
    initialize_database,
)
from food.library import (
    get_active_nutrition,
    get_food,
    increment_food_usage,
)

ALLOWED_SOURCES = {
    "telegram_ai",
    "telegram_manual",
    "loseit",
    "barcode",
    "recipe",
    "manual",
}


def normalize_date(value: date | str) -> str:
    """Return a YYYY-MM-DD date string."""
    if isinstance(value, date):
        return value.isoformat()

    return date.fromisoformat(value).isoformat()


def normalize_meal_category(value: str) -> str:
    """Normalize the meal name used by the Food ledger."""
    cleaned = value.strip().lower()

    aliases = {
        "before breakfast": "before breakfast",
        "breakfast": "breakfast",
        "school snack": "school snack",
        "morning snack": "school snack",
        "lunch": "lunch",
        "afternoon snack": "afternoon snack",
        "dinner": "dinner",
        "dessert": "dessert",
        "snack": "afternoon snack",
    }

    if cleaned not in aliases:
        raise ValueError(f"Unsupported meal category: {value}")

    return aliases[cleaned]


def validate_logging_source(value: str) -> str:
    """Validate and return a Food logging source."""
    cleaned = value.strip().lower()

    if cleaned not in ALLOWED_SOURCES:
        raise ValueError(f"Unsupported logging source: {value}")

    return cleaned


def scale_value(
    value: float | None,
    quantity: float,
) -> float | None:
    """Scale an optional nutrient value by quantity."""
    if value is None:
        return None

    return round(float(value) * quantity, 3)


def active_food_id(food_id: int) -> int:
    """Resolve a retired duplicate to its future-facing primary Food."""
    initialize_database()
    with get_connection(DATABASE_PATH) as connection:
        row = connection.execute(
            """
            SELECT COALESCE(
                food_consolidations.primary_food_id,
                foods.food_id
            ) AS food_id
            FROM foods
            LEFT JOIN food_consolidations
              ON food_consolidations.duplicate_food_id = foods.food_id
            WHERE foods.food_id = ?
            """,
            (int(food_id),),
        ).fetchone()
    if row is None:
        raise ValueError(f"Food not found: {food_id}")
    return int(row["food_id"])


def find_recent_duplicate_entry(
    *,
    entry_date: date | str,
    meal_category: str,
    food_id: int,
    quantity: float,
    window_minutes: int = 5,
) -> dict[str, Any] | None:
    """Return a matching recently logged Food entry, if one exists."""
    initialize_database()

    normalized_date = normalize_date(entry_date)
    normalized_meal = normalize_meal_category(meal_category)
    numeric_quantity = float(quantity)

    if numeric_quantity <= 0:
        raise ValueError("quantity must be greater than zero.")

    if window_minutes <= 0:
        raise ValueError(
            "window_minutes must be greater than zero."
        )

    with get_connection(DATABASE_PATH) as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM food_entries
            WHERE entry_date = ?
              AND meal_category = ?
              AND food_id = ?
              AND ABS(quantity - ?) < 0.000001
            ORDER BY food_entry_id DESC
            """,
            (
                normalized_date,
                normalized_meal,
                int(food_id),
                numeric_quantity,
            ),
        ).fetchall()

    now = datetime.now().astimezone()

    for row in rows:
        created_at = row["created_at"]

        try:
            created_time = datetime.fromisoformat(
                str(created_at)
            )
        except (TypeError, ValueError):
            continue

        if created_time.tzinfo is None:
            created_time = created_time.astimezone()

        age_seconds = (
            now - created_time.astimezone()
        ).total_seconds()

        if 0 <= age_seconds <= window_minutes * 60:
            return dict(row)

    return None


QUICK_CALORIE_SOURCE = "quick_calorie_diary_only"
QUICK_CALORIE_KEY = "internal:quick-calorie-diary-only:v1"


def add_quick_calorie_entry(*, entry_date, meal_category, name, calories, protein_g=None):
    """Atomically create a diary-only snapshot; never expose a reusable Food."""
    day = normalize_date(entry_date)
    meal = normalize_meal_category(meal_category)
    label = " ".join(str(name or "").split())
    if not label or len(label)>120:
        raise ValueError("Enter a name up to 120 characters.")
    try:
        calories=float(calories)
        protein_g=None if protein_g is None else float(protein_g)
    except (TypeError,ValueError,OverflowError):
        raise ValueError("Enter valid nutrition numbers.") from None
    if not math.isfinite(calories) or not 0<=calories<=100000:
        raise ValueError("Calories must be between 0 and 100000.")
    if protein_g is not None and (not math.isfinite(protein_g) or not 0<=protein_g<=10000):
        raise ValueError("Protein must be between 0 and 10000 grams.")
    initialize_database()
    timestamp=current_timestamp()
    from food.shared_catalog import private_id
    with get_connection(DATABASE_PATH) as connection:
        connection.execute("BEGIN IMMEDIATE")
        anchor=connection.execute("SELECT * FROM foods WHERE search_key=?",(QUICK_CALORIE_KEY,)).fetchone()
        if anchor is None:
            food_id=connection.execute("""
                INSERT INTO foods (food_id,search_key,canonical_name,food_type,serving_description,serving_amount,
                    serving_unit,verification_status,verification_source,created_at,updated_at)
                VALUES (?, ?, 'Internal quick calorie diary', 'food', 'Internal diary snapshot', 1,
                    'diary entry','unverified',?,?,?)
                """,(private_id(connection,"foods","food_id"),QUICK_CALORIE_KEY,QUICK_CALORIE_SOURCE,timestamp,timestamp)).lastrowid
        else:
            if anchor["verification_source"]!=QUICK_CALORIE_SOURCE or anchor["active_nutrition_version_id"] is not None:
                raise RuntimeError("Internal quick entry anchor is unavailable.")
            food_id=int(anchor["food_id"])
        version=connection.execute("SELECT COALESCE(MAX(version_number),0)+1 FROM nutrition_versions WHERE food_id=?",
                                   (food_id,)).fetchone()[0]
        version_id=connection.execute("""
            INSERT INTO nutrition_versions (nutrition_version_id,food_id,version_number,calories,protein_g,serving_amount,serving_unit,
                verification_status,verification_source,source_item_id,created_at)
            VALUES (?,?,?,?,?,1,'diary entry','estimated',?,?,?)
            """,(private_id(connection,"nutrition_versions","nutrition_version_id"),food_id,version,calories,protein_g,QUICK_CALORIE_SOURCE,label,timestamp)).lastrowid
        entry_id=connection.execute("""
            INSERT INTO food_entries (entry_date,meal_category,food_id,nutrition_version_id,quantity,
                original_text,logging_source,quantity_is_estimated,user_confirmed,calories,protein_g,
                created_at,updated_at)
            VALUES (?,?,?,?,1,'Confirmed quick estimated calorie entry','manual',0,1,?,?,?,?)
            """,(day,meal,food_id,version_id,calories,protein_g,timestamp,timestamp)).lastrowid
        connection.commit()
    return int(entry_id)


def add_food_entry(
    *,
    entry_date: date | str,
    meal_category: str,
    food_id: int,
    quantity: float,
    logging_source: str,
    original_text: str | None = None,
    quantity_is_estimated: bool = False,
    user_confirmed: bool = True,
    nutrition_version_id: int | None = None,
) -> dict[str, Any]:
    """Add a confirmed Food entry and retain its origin as metadata."""
    initialize_database()

    normalized_date = normalize_date(entry_date)
    normalized_meal = normalize_meal_category(meal_category)
    source = validate_logging_source(logging_source)
    numeric_quantity = float(quantity)

    if numeric_quantity <= 0:
        raise ValueError("quantity must be greater than zero.")

    food_id = active_food_id(food_id)
    food = get_food(food_id)

    if food is None:
        raise ValueError(f"Food not found: {food_id}")
    if food.get("verification_source")==QUICK_CALORIE_SOURCE:
        raise ValueError("Use quick calorie entry to create a new diary estimate.")

    if nutrition_version_id is None:
        nutrition = get_active_nutrition(food_id)
    else:
        # A confirmed package-label log can use a snapshot without changing
        # the Food's active nutrition or the associated Pantry item.
        with get_connection(DATABASE_PATH) as connection:
            nutrition = connection.execute(
                "SELECT * FROM nutrition_versions WHERE nutrition_version_id = ? AND food_id = ?",
                (int(nutrition_version_id), food_id),
            ).fetchone()

    if nutrition is None:
        raise ValueError(
            "This Food has no active Nutrition Version."
        )

    timestamp = current_timestamp()

    values = {
        "calories": scale_value(
            nutrition["calories"],
            numeric_quantity,
        ),
        "protein_g": scale_value(
            nutrition["protein_g"],
            numeric_quantity,
        ),
        "carbohydrates_g": scale_value(
            nutrition["carbohydrates_g"],
            numeric_quantity,
        ),
        "fat_g": scale_value(
            nutrition["fat_g"],
            numeric_quantity,
        ),
        "fiber_g": scale_value(
            nutrition["fiber_g"],
            numeric_quantity,
        ),
        "sugar_g": scale_value(
            nutrition["sugar_g"],
            numeric_quantity,
        ),
        "sodium_mg": scale_value(
            nutrition["sodium_mg"],
            numeric_quantity,
        ),
    }

    with get_connection(DATABASE_PATH) as connection:
        cursor = connection.execute(
            """
            INSERT INTO food_entries (
                entry_date,
                meal_category,
                food_id,
                nutrition_version_id,
                quantity,
                original_text,
                logging_source,
                quantity_is_estimated,
                user_confirmed,
                calories,
                protein_g,
                carbohydrates_g,
                fat_g,
                fiber_g,
                sugar_g,
                sodium_mg,
                created_at,
                updated_at
            )
            VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
            )
            """,
            (
                normalized_date,
                normalized_meal,
                food_id,
                nutrition["nutrition_version_id"],
                numeric_quantity,
                original_text,
                source,
                1 if quantity_is_estimated else 0,
                1 if user_confirmed else 0,
                values["calories"],
                values["protein_g"],
                values["carbohydrates_g"],
                values["fat_g"],
                values["fiber_g"],
                values["sugar_g"],
                values["sodium_mg"],
                timestamp,
                timestamp,
            ),
        )

        connection.commit()

        row = connection.execute(
            """
            SELECT *
            FROM food_entries
            WHERE food_entry_id = ?
            """,
            (cursor.lastrowid,),
        ).fetchone()

    increment_food_usage(food_id)

    return dict(row)


def add_food_batch(
    *,
    entry_date: date | str,
    meal_category: str,
    items: list[tuple[int, int, float]],
) -> list[dict[str, Any]]:
    """Log reviewed active nutrition snapshots atomically, including usage counts."""
    day = normalize_date(entry_date)
    meal = normalize_meal_category(meal_category)
    if not 1 <= len(items) <= 20:
        raise ValueError("Select between one and twenty foods.")
    seen = set()
    normalized = []
    for food_id, version_id, quantity in items:
        food_id, version_id, quantity = int(food_id), int(version_id), float(quantity)
        if food_id in seen or not math.isfinite(quantity) or not 0 < quantity <= 100:
            raise ValueError("Choose each food once and enter a valid amount.")
        seen.add(food_id)
        normalized.append((food_id, version_id, quantity))

    initialize_database()
    timestamp = current_timestamp()
    fields = ("calories", "protein_g", "carbohydrates_g", "fat_g", "fiber_g", "sugar_g", "sodium_mg")
    results = []
    with get_connection(DATABASE_PATH) as connection:
        connection.execute("BEGIN IMMEDIATE")
        for food_id, version_id, quantity in normalized:
            nutrition = connection.execute(
                """SELECT n.* FROM foods f
                JOIN nutrition_versions n ON n.nutrition_version_id = f.active_nutrition_version_id
                    AND n.food_id = f.food_id
                WHERE f.food_id = ? AND f.active_nutrition_version_id = ?
                  AND COALESCE(f.verification_source, '') NOT IN ('archived_user_food','quick_calorie_diary_only')
                  AND NOT EXISTS (SELECT 1 FROM food_consolidations c WHERE c.duplicate_food_id = f.food_id)""",
                (food_id, version_id),
            ).fetchone()
            if nutrition is None or nutrition["calories"] is None:
                raise ValueError("A selected food changed. Review again.")
            if not math.isfinite(float(nutrition["calories"])) or nutrition["calories"] < 0:
                raise ValueError("A selected food has invalid calories.")
            values = [scale_value(nutrition[field], quantity) for field in fields]
            cursor = connection.execute(
                """INSERT INTO food_entries (
                    entry_date, meal_category, food_id, nutrition_version_id, quantity,
                    original_text, logging_source, quantity_is_estimated, user_confirmed,
                    calories, protein_g, carbohydrates_g, fat_g, fiber_g, sugar_g, sodium_mg,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, NULL, 'manual', 0, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (day, meal, food_id, version_id, quantity, *values, timestamp, timestamp),
            )
            connection.execute(
                "UPDATE foods SET uses_since_verification = uses_since_verification + 1, updated_at = ? WHERE food_id = ?",
                (timestamp, food_id),
            )
            results.append(dict(connection.execute(
                "SELECT * FROM food_entries WHERE food_entry_id = ?", (cursor.lastrowid,)
            ).fetchone()))
    return results


def recent_food_ids(*, entry_date: date | str, meal_category: str) -> list[int]:
    """Unique recent foods, prioritizing the same meal; never read future diary dates."""
    day = date.fromisoformat(normalize_date(entry_date))
    meal = normalize_meal_category(meal_category)
    initialize_database()
    with get_connection(DATABASE_PATH) as connection:
        rows = connection.execute(
            """SELECT f.food_id,
                    MAX(CASE WHEN e.meal_category = ? THEN e.entry_date END) AS matching_meal,
                    MAX(e.entry_date) AS last_day, COUNT(*) AS uses
               FROM food_entries e
               LEFT JOIN food_consolidations c ON c.duplicate_food_id = e.food_id
               JOIN foods f ON f.food_id = COALESCE(c.primary_food_id, e.food_id)
               JOIN nutrition_versions n ON n.nutrition_version_id = f.active_nutrition_version_id
               WHERE e.entry_date BETWEEN ? AND ?
                 AND COALESCE(f.verification_source, '') NOT IN ('archived_user_food','quick_calorie_diary_only')
                 AND n.calories IS NOT NULL
               GROUP BY f.food_id
               ORDER BY matching_meal DESC, last_day DESC, uses DESC, f.food_id LIMIT 30""",
            (meal, (day-timedelta(days=30)).isoformat(), day.isoformat()),
        ).fetchall()
    return [int(row["food_id"]) for row in rows]


def list_food_entries(
    *,
    entry_date: date | str,
    meal_category: str | None = None,
) -> list[dict[str, Any]]:
    """Return Food entries for one date."""
    initialize_database()

    normalized_date = normalize_date(entry_date)

    query = """
        SELECT
            food_entries.*,
            CASE WHEN foods.verification_source='quick_calorie_diary_only' THEN nutrition_versions.source_item_id ELSE foods.canonical_name END AS canonical_name,
            (foods.verification_source='quick_calorie_diary_only') AS is_quick_calorie,
            foods.brand,
            foods.restaurant,
            foods.serving_description
        FROM food_entries
        JOIN foods
          ON foods.food_id = food_entries.food_id
        LEFT JOIN nutrition_versions ON nutrition_versions.nutrition_version_id=food_entries.nutrition_version_id AND nutrition_versions.food_id=food_entries.food_id
        WHERE food_entries.entry_date = ?
    """
    parameters: list[Any] = [normalized_date]

    if meal_category is not None:
        query += " AND food_entries.meal_category = ?"
        parameters.append(
            normalize_meal_category(meal_category)
        )

    query += """
        ORDER BY
            food_entries.meal_category,
            food_entries.food_entry_id
    """

    with get_connection(DATABASE_PATH) as connection:
        rows = connection.execute(
            query,
            parameters,
        ).fetchall()

    return [dict(row) for row in rows]


def copy_food_entries_to_date(
    *,
    source_date: date | str,
    target_date: date | str,
    meal_category: str | None = None,
    logging_source: str = "telegram_manual",
) -> list[dict[str, Any]]:
    """
    Copy exact Food Ledger snapshots to another date.

    The operation is all-or-nothing. A selected target meal must be empty,
    which prevents an accidental second copy or mixing a copied meal into
    food already recorded for that meal.
    """
    initialize_database()
    normalized_source = normalize_date(source_date)
    normalized_target = normalize_date(target_date)

    if normalized_source == normalized_target:
        raise ValueError("source_date and target_date must be different.")

    normalized_meal = (
        normalize_meal_category(meal_category)
        if meal_category is not None
        else None
    )
    source = validate_logging_source(logging_source)
    timestamp = current_timestamp()
    copied_ids: list[int] = []
    copied_food_ids: list[int] = []

    with get_connection(DATABASE_PATH) as connection:
        query = """
            SELECT *
            FROM food_entries
            WHERE entry_date = ?
        """
        parameters: list[Any] = [normalized_source]
        if normalized_meal is not None:
            query += " AND meal_category = ?"
            parameters.append(normalized_meal)
        query += " ORDER BY food_entry_id"

        source_rows = connection.execute(
            query,
            parameters,
        ).fetchall()
        if not source_rows:
            raise ValueError("No source food entries were found.")

        selected_meals = sorted({
            str(row["meal_category"])
            for row in source_rows
        })
        placeholders = ", ".join("?" for _ in selected_meals)
        overlap = connection.execute(
            f"""
            SELECT DISTINCT meal_category
            FROM food_entries
            WHERE entry_date = ?
              AND meal_category IN ({placeholders})
            ORDER BY meal_category
            """,
            [normalized_target, *selected_meals],
        ).fetchall()
        if overlap:
            occupied = ", ".join(
                str(row["meal_category"]).title()
                for row in overlap
            )
            raise ValueError(
                "Food is already recorded for the selected target "
                f"meal(s): {occupied}. Nothing was copied."
            )

        for row in source_rows:
            original = str(row["original_text"] or "").strip()
            copied_text = f"Copied from {normalized_source}"
            if original:
                copied_text += f": {original}"

            cursor = connection.execute(
                """
                INSERT INTO food_entries (
                    entry_date,
                    meal_category,
                    food_id,
                    nutrition_version_id,
                    quantity,
                    original_text,
                    logging_source,
                    quantity_is_estimated,
                    user_confirmed,
                    calories,
                    protein_g,
                    carbohydrates_g,
                    fat_g,
                    fiber_g,
                    sugar_g,
                    sodium_mg,
                    created_at,
                    updated_at
                )
                VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, 1,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    normalized_target,
                    row["meal_category"],
                    row["food_id"],
                    row["nutrition_version_id"],
                    row["quantity"],
                    copied_text,
                    source,
                    row["quantity_is_estimated"],
                    row["calories"],
                    row["protein_g"],
                    row["carbohydrates_g"],
                    row["fat_g"],
                    row["fiber_g"],
                    row["sugar_g"],
                    row["sodium_mg"],
                    timestamp,
                    timestamp,
                ),
            )
            copied_ids.append(int(cursor.lastrowid))
            copied_food_ids.append(int(row["food_id"]))

        connection.commit()

        id_placeholders = ", ".join("?" for _ in copied_ids)
        copied_rows = connection.execute(
            f"""
            SELECT
                food_entries.*,
                CASE WHEN foods.verification_source='quick_calorie_diary_only' THEN nutrition_versions.source_item_id ELSE foods.canonical_name END AS canonical_name,
                (foods.verification_source='quick_calorie_diary_only') AS is_quick_calorie,
                foods.brand,
                foods.restaurant,
                foods.serving_description
            FROM food_entries
            JOIN foods
              ON foods.food_id = food_entries.food_id
            LEFT JOIN nutrition_versions ON nutrition_versions.nutrition_version_id=food_entries.nutrition_version_id AND nutrition_versions.food_id=food_entries.food_id
            WHERE food_entries.food_entry_id IN ({id_placeholders})
            ORDER BY food_entries.food_entry_id
            """,
            copied_ids,
        ).fetchall()

    for food_id in copied_food_ids:
        increment_food_usage(food_id)

    return [dict(row) for row in copied_rows]


def save_food_favorite_from_entry(
    food_entry_id: int,
    *,
    meal_category: str | None = None,
) -> dict[str, Any]:
    """Save a logged food and portion in the chosen favorites category."""
    initialize_database()

    with get_connection(DATABASE_PATH) as connection:
        entry = connection.execute(
            """
            SELECT food_id, quantity, meal_category
            FROM food_entries
            WHERE food_entry_id = ?
            """,
            (int(food_entry_id),),
        ).fetchone()

        if entry is None:
            raise ValueError("Food entry not found.")

    return save_food_favorite(
        food_id=int(entry["food_id"]),
        quantity=float(entry["quantity"]),
        meal_category=meal_category if meal_category is not None else entry["meal_category"],
    )


def save_food_favorite(
    *, food_id: int, quantity: float, meal_category: str,
) -> dict[str, Any]:
    """Save a library food and portion without creating a ledger entry."""
    initialize_database()
    future_food_id = active_food_id(food_id)
    food=get_food(future_food_id)
    if food and food.get("verification_source")==QUICK_CALORIE_SOURCE:
        raise ValueError("Quick calorie estimates are diary-only and cannot be saved as favorites.")
    category = normalize_meal_category(meal_category)
    timestamp = current_timestamp()
    with get_connection(DATABASE_PATH) as connection:
        connection.execute(
            """
            INSERT INTO food_favorites (
                food_id,
                quantity,
                meal_category,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (food_id, quantity, meal_category)
            DO UPDATE SET updated_at = excluded.updated_at
            """,
            (
                future_food_id,
                float(quantity),
                category,
                timestamp,
                timestamp,
            ),
        )
        connection.commit()

        favorite = connection.execute(
            """
            SELECT food_favorites.*, foods.canonical_name,
                   foods.brand, foods.restaurant,
                   foods.serving_description
            FROM food_favorites
            JOIN foods
              ON foods.food_id = food_favorites.food_id
            WHERE food_favorites.food_id = ?
              AND ABS(food_favorites.quantity - ?) < 0.000001
              AND food_favorites.meal_category = ?
            """,
            (
                future_food_id,
                float(quantity),
                category,
            ),
        ).fetchone()

    return dict(favorite)


def list_food_favorites() -> list[dict[str, Any]]:
    """Return saved Food favorites with current serving nutrition."""
    initialize_database()

    with get_connection(DATABASE_PATH) as connection:
        rows = connection.execute(
            """
            SELECT food_favorites.*, foods.canonical_name,
                   foods.brand, foods.restaurant,
                   foods.serving_description,
                   nutrition_versions.calories,
                   nutrition_versions.protein_g
            FROM food_favorites
            JOIN foods
              ON foods.food_id = food_favorites.food_id
            LEFT JOIN nutrition_versions
              ON nutrition_versions.nutrition_version_id =
                 foods.active_nutrition_version_id
            ORDER BY food_favorites.updated_at DESC,
                     food_favorites.food_favorite_id DESC
            """
        ).fetchall()

    return [dict(row) for row in rows]


def delete_food_favorite(food_favorite_id: int) -> bool:
    """Delete one saved Food favorite."""
    initialize_database()

    with get_connection(DATABASE_PATH) as connection:
        deleted = connection.execute(
            """
            DELETE FROM food_favorites
            WHERE food_favorite_id = ?
            """,
            (int(food_favorite_id),),
        ).rowcount
        connection.commit()

    return bool(deleted)


def manage_food_favorite(
    food_favorite_id: int, *, action: str,
    quantity: float | None = None, meal_category: str | None = None,
) -> None:
    """Modify one shortcut atomically; never modify the food or food ledger."""
    if action not in {"amount", "move", "copy", "remove"}:
        raise ValueError("Unsupported favorite action.")
    initialize_database()
    with get_connection(DATABASE_PATH) as connection:
        connection.execute("BEGIN IMMEDIATE")
        favorite = connection.execute(
            "SELECT * FROM food_favorites WHERE food_favorite_id = ?",
            (int(food_favorite_id),),
        ).fetchone()
        if favorite is None:
            raise ValueError("That favorite no longer exists.")
        if action == "remove":
            connection.execute(
                "DELETE FROM food_favorites WHERE food_favorite_id = ?",
                (int(food_favorite_id),),
            )
            return
        amount = float(quantity) if action == "amount" and quantity is not None else favorite["quantity"]
        if action == "amount" and (not math.isfinite(amount) or not 0 < amount <= 100):
            raise ValueError("Enter an amount greater than zero and at most 100 servings.")
        category = normalize_meal_category(meal_category) if action in {"move", "copy"} and meal_category else favorite["meal_category"]
        if action in {"move", "copy"} and category == favorite["meal_category"]:
            raise ValueError("Choose a different meal menu.")
        snack_meals = ("before breakfast", "school snack", "afternoon snack", "dessert")
        categories = snack_meals if category in snack_meals else (category,)
        placeholders = ", ".join("?" for _ in categories)
        duplicate = connection.execute(
            f"""SELECT food_favorite_id FROM food_favorites
                WHERE food_id = ? AND quantity = ? AND meal_category IN ({placeholders})
                  AND food_favorite_id != ?""",
            (favorite["food_id"], amount, *categories, favorite["food_favorite_id"]),
        ).fetchone()
        if duplicate:
            raise ValueError("That food and amount are already saved in that menu. Nothing changed.")
        timestamp = current_timestamp()
        if action == "copy":
            connection.execute(
                """INSERT INTO food_favorites
                   (food_id, quantity, meal_category, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (favorite["food_id"], amount, category, timestamp, timestamp),
            )
        else:
            connection.execute(
                """UPDATE food_favorites SET quantity = ?, meal_category = ?, updated_at = ?
                   WHERE food_favorite_id = ?""",
                (amount, category, timestamp, favorite["food_favorite_id"]),
            )


def get_daily_totals(
    entry_date: date | str,
) -> dict[str, float]:
    """Return summed nutrition for one date."""
    initialize_database()

    normalized_date = normalize_date(entry_date)

    with get_connection(DATABASE_PATH) as connection:
        row = connection.execute(
            """
            SELECT
                COALESCE(SUM(calories), 0) AS calories,
                COALESCE(SUM(protein_g), 0) AS protein_g,
                COALESCE(SUM(carbohydrates_g), 0)
                    AS carbohydrates_g,
                COALESCE(SUM(fat_g), 0) AS fat_g,
                COALESCE(SUM(fiber_g), 0) AS fiber_g,
                COALESCE(SUM(sugar_g), 0) AS sugar_g,
                COALESCE(SUM(sodium_mg), 0) AS sodium_mg
            FROM food_entries
            WHERE entry_date = ?
            """,
            (normalized_date,),
        ).fetchone()

    return {
        key: round(float(row[key] or 0), 3)
        for key in row.keys()
    }


def update_food_entry(
    food_entry_id: int,
    *,
    quantity: float | None = None,
    meal_category: str | None = None,
) -> dict[str, Any] | None:
    """Update one entry's quantity or meal while preserving its snapshot."""
    initialize_database()

    with get_connection(DATABASE_PATH) as connection:
        row = connection.execute(
            """
            SELECT *
            FROM food_entries
            WHERE food_entry_id = ?
            """,
            (int(food_entry_id),),
        ).fetchone()

        if row is None:
            return None

        existing = dict(row)
        old_quantity = float(existing["quantity"])
        new_quantity = (
            old_quantity
            if quantity is None
            else float(quantity)
        )

        if new_quantity <= 0:
            raise ValueError("quantity must be greater than zero.")

        new_meal = (
            existing["meal_category"]
            if meal_category is None
            else normalize_meal_category(meal_category)
        )

        ratio = new_quantity / old_quantity
        nutrient_columns = (
            "calories",
            "protein_g",
            "carbohydrates_g",
            "fat_g",
            "fiber_g",
            "sugar_g",
            "sodium_mg",
        )
        scaled = {
            column: (
                None
                if existing[column] is None
                else round(float(existing[column]) * ratio, 3)
            )
            for column in nutrient_columns
        }

        connection.execute(
            """
            UPDATE food_entries
            SET meal_category = ?,
                quantity = ?,
                calories = ?,
                protein_g = ?,
                carbohydrates_g = ?,
                fat_g = ?,
                fiber_g = ?,
                sugar_g = ?,
                sodium_mg = ?,
                updated_at = ?
            WHERE food_entry_id = ?
            """,
            (
                new_meal,
                new_quantity,
                scaled["calories"],
                scaled["protein_g"],
                scaled["carbohydrates_g"],
                scaled["fat_g"],
                scaled["fiber_g"],
                scaled["sugar_g"],
                scaled["sodium_mg"],
                current_timestamp(),
                int(food_entry_id),
            ),
        )
        connection.commit()

        updated = connection.execute(
            """
            SELECT *
            FROM food_entries
            WHERE food_entry_id = ?
            """,
            (int(food_entry_id),),
        ).fetchone()

    return dict(updated) if updated is not None else None


def delete_food_entry(food_entry_id: int) -> bool:
    """Delete one Food entry."""
    initialize_database()

    with get_connection(DATABASE_PATH) as connection:
        deleted = connection.execute(
            """
            DELETE FROM food_entries
            WHERE food_entry_id = ?
            """,
            (food_entry_id,),
        ).rowcount

        connection.commit()

    return bool(deleted)
