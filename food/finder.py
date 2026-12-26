from __future__ import annotations

from typing import Any
from datetime import date
from math import isfinite

from food.database import (
    DATABASE_PATH,
    get_connection,
    initialize_database,
    normalize_key_part, current_timestamp,
)
from food.resolver import normalized_food_tokens


def _all_food_locations() -> list[dict[str, Any]]:
    """Return Food records with their user-facing locations."""
    initialize_database()

    with get_connection(DATABASE_PATH) as connection:
        rows = connection.execute(
            """
            SELECT
                foods.food_id,
                foods.canonical_name,
                foods.brand,
                foods.restaurant,
                foods.food_type,
                foods.serving_description,
                foods.verification_status,
                foods.verification_source,
                foods.source_item_id,
                foods.source_url,
                foods.last_verified_at,
                foods.uses_since_verification,
                foods.next_verification_due,
                foods.active_nutrition_version_id,
                nutrition_versions.version_number,
                nutrition_versions.calories,
                nutrition_versions.protein_g,
                nutrition_versions.carbohydrates_g,
                nutrition_versions.fat_g,
                nutrition_versions.fiber_g,
                nutrition_versions.sugar_g,
                nutrition_versions.sodium_mg,
                (
                    SELECT COUNT(*)
                    FROM nutrition_versions AS version_history
                    WHERE version_history.food_id = foods.food_id
                ) AS nutrition_version_count,
                (
                    SELECT GROUP_CONCAT(food_aliases.alias_text, ' | ')
                    FROM food_aliases
                    WHERE food_aliases.food_id = foods.food_id
                ) AS aliases,
                (
                    SELECT COUNT(*)
                    FROM pantry_items
                    WHERE pantry_items.food_id = foods.food_id
                ) AS pantry_count,
                (
                    SELECT GROUP_CONCAT(
                        pantry_items.display_name || ' (' ||
                        REPLACE(pantry_items.storage_area, '_', ' ') || ')',
                        ' | '
                    )
                    FROM pantry_items
                    WHERE pantry_items.food_id = foods.food_id
                ) AS pantry_locations,
                EXISTS (
                    SELECT 1
                    FROM saved_recipes
                    WHERE saved_recipes.food_id = foods.food_id
                ) AS is_saved_recipe,
                (
                    SELECT COUNT(*)
                    FROM food_favorites
                    WHERE food_favorites.food_id = foods.food_id
                ) AS favorite_count,
                (
                    SELECT COUNT(*)
                    FROM barcode_mappings
                    WHERE barcode_mappings.food_id = foods.food_id
                ) AS barcode_count,
                (
                    SELECT COUNT(*)
                    FROM food_entries
                    WHERE food_entries.food_id = foods.food_id
                       OR food_entries.food_id IN (
                            SELECT food_consolidations.duplicate_food_id
                            FROM food_consolidations
                            WHERE food_consolidations.primary_food_id =
                                  foods.food_id
                       )
                ) AS log_count,
                (
                    SELECT MAX(food_entries.entry_date)
                    FROM food_entries
                    WHERE food_entries.food_id = foods.food_id
                       OR food_entries.food_id IN (
                            SELECT food_consolidations.duplicate_food_id
                            FROM food_consolidations
                            WHERE food_consolidations.primary_food_id =
                                  foods.food_id
                       )
                ) AS last_logged_date,
                (
                    SELECT COUNT(*)
                    FROM saved_recipe_ingredients
                    WHERE saved_recipe_ingredients.food_id = foods.food_id
                       OR saved_recipe_ingredients.food_id IN (
                            SELECT food_consolidations.duplicate_food_id
                            FROM food_consolidations
                            WHERE food_consolidations.primary_food_id =
                                  foods.food_id
                       )
                ) AS recipe_ingredient_count
            FROM foods
            LEFT JOIN nutrition_versions
              ON nutrition_versions.nutrition_version_id =
                 foods.active_nutrition_version_id
            WHERE COALESCE(foods.verification_source,'') != 'quick_calorie_diary_only'
              AND NOT EXISTS (
                SELECT 1
                FROM food_consolidations
                WHERE food_consolidations.duplicate_food_id = foods.food_id
            )
            ORDER BY lower(foods.canonical_name), foods.food_id
            """
        ).fetchall()

    results = []
    for row in rows:
        item = dict(row)
        item["is_entered_food"] = str(
            item.get("verification_source") or ""
        ) in {"user_entered", "user_package_label"}
        results.append(item)
    return results


def list_food_locations() -> list[dict[str, Any]]:
    """List active Food Library records with their current uses."""
    return _all_food_locations()


def history_rank(food):
    """Only used after textual match quality; more recent and frequent first."""
    try:
        ordinal=date.fromisoformat(str(food.get("last_logged_date"))).toordinal()
    except (ValueError,TypeError):
        ordinal=0
    return (-ordinal,-int(food.get("log_count") or 0))


def _search_rank(food: dict[str, Any], query: str) -> tuple | None:
    """Return a deterministic conservative search rank or no match."""
    requested_tokens = normalized_food_tokens(query)
    if not requested_tokens:
        return None

    canonical = str(food.get("canonical_name") or "")
    brand = str(food.get("brand") or "")
    aliases = str(food.get("aliases") or "")
    combined = " ".join(part for part in (canonical, brand, aliases) if part)
    candidate_tokens = normalized_food_tokens(combined)
    canonical_tokens = normalized_food_tokens(canonical)
    if not candidate_tokens:
        return None

    query_text = " ".join(str(query).lower().split())
    canonical_text = " ".join(canonical.lower().split())
    combined_text = " ".join(combined.lower().split())
    overlap = requested_tokens & candidate_tokens

    individual_aliases = [a.strip() for a in aliases.split(" | ") if a.strip()]
    exact_alias = any(requested_tokens == normalized_food_tokens(a) for a in individual_aliases)
    exact_name = requested_tokens == canonical_tokens
    exact_combined = requested_tokens == candidate_tokens
    requested_is_contained = requested_tokens.issubset(candidate_tokens)
    candidate_name_is_contained = canonical_tokens.issubset(requested_tokens)
    text_match = query_text in combined_text

    if not (
        exact_name
        or exact_alias
        or exact_combined
        or requested_is_contained
        or candidate_name_is_contained
        or text_match
    ):
        return None

    return (
        0 if exact_name or exact_alias else 1 if exact_combined else 2,
        0 if query_text == canonical_text or query_text in [" ".join(a.lower().split()) for a in individual_aliases] else 1,
        0 if requested_is_contained else 1,
        -len(overlap),
        0 if exact_name or exact_alias else len(candidate_tokens - requested_tokens),
        *history_rank(food),
        canonical_text,
        int(food.get("food_id") or 0),
    )


def search_food_locations(
    query: str,
    *,
    limit: int = 12,
) -> list[dict[str, Any]]:
    """Search every Food record and explain where each result is used."""
    cleaned = str(query or "").strip()
    if len(cleaned) < 2:
        raise ValueError("Search for at least two characters.")
    if limit < 1:
        raise ValueError("limit must be positive.")

    ranked = []
    for food in list_food_locations():
        rank = _search_rank(food, cleaned)
        if rank is not None:
            ranked.append((rank, food))

    ranked.sort(key=lambda item: item[0])
    return [food for _, food in ranked[: int(limit)]]


def get_food_location(food_id: int) -> dict[str, Any] | None:
    """Return one Food record with its current locations."""
    return next(
        (
            food
            for food in list_food_locations()
            if int(food["food_id"]) == int(food_id)
        ),
        None,
    )


def validate_shorthand(alias):
    cleaned=" ".join(str(alias or "").strip().split())
    if (not 2 <= len(cleaned) <= 80 or "|" in cleaned
        or not any(c.isalpha() for c in cleaned) or not normalized_food_tokens(cleaned)
        or not normalize_key_part(cleaned)):
        raise ValueError("Enter a short food name (2–80 characters), without a vertical bar.")
    return cleaned


def save_search_alias(*, food_id, version_id, alias_text):
    """Opt-in shorthand using the existing alias table and normalization.

    Unlike the general alias helper, a personal typed-food shortcut may not
    introduce a conflicting exact name/alias/Pantry name for another food.
    Validate and write under the same SQLite transaction as the conflict checks.
    """
    cleaned=validate_shorthand(alias_text)
    key=normalize_key_part(cleaned)
    terms=normalized_food_tokens(cleaned)
    def matches(name):
        return bool(name and (normalize_key_part(name)==key or normalized_food_tokens(name)==terms))
    active_filter="""COALESCE(f.verification_source,'') NOT IN ('archived_user_food','quick_calorie_diary_only')
        AND NOT EXISTS (SELECT 1 FROM food_consolidations c WHERE c.duplicate_food_id=f.food_id)"""
    with get_connection(DATABASE_PATH) as conn:
        conn.execute("BEGIN IMMEDIATE")
        foods=conn.execute(f"""SELECT f.food_id,f.canonical_name,f.brand,f.restaurant,
             f.active_nutrition_version_id,n.calories
             FROM foods f LEFT JOIN nutrition_versions n ON n.nutrition_version_id=f.active_nutrition_version_id
             WHERE {active_filter}""").fetchall()
        chosen=next((f for f in foods if f["food_id"]==food_id),None)
        if (chosen is None or chosen["active_nutrition_version_id"]!=version_id or
            chosen["calories"] is None or not isfinite(chosen["calories"]) or chosen["calories"]<0):
            raise ValueError("This saved food changed. Reopen the search.")
        for f in foods:
            if f["food_id"]==food_id:
                continue
            if matches(f["canonical_name"]) or matches(" ".join(str(f[k] or "") for k in ("canonical_name","brand","restaurant"))):
                raise ValueError("That shorthand is already used by another saved food. Choose a different name.")
        for row in conn.execute(f"""SELECT a.food_id,a.alias_text FROM food_aliases a
            JOIN foods f ON f.food_id=a.food_id WHERE {active_filter}"""):
            if row["food_id"]!=food_id and matches(row["alias_text"]):
                raise ValueError("That shorthand is already used by another saved food. Choose a different name.")
        active_by_id={f["food_id"]:f for f in foods}
        for row in conn.execute("SELECT display_name,food_id FROM pantry_items"):
            linked=active_by_id.get(row["food_id"])
            combined=" ".join([row["display_name"],*(str(linked[k] or "") for k in ("canonical_name","brand"))]) if linked else ""
            if row["food_id"]!=food_id and (matches(row["display_name"]) or matches(combined)):
                raise ValueError("That shorthand is already used by another Pantry item. Choose a different name.")
        timestamp=current_timestamp()
        conn.execute("""INSERT INTO food_aliases(food_id,alias_text,normalized_alias,created_at,updated_at)
            VALUES(?,?,?,?,?) ON CONFLICT(food_id,normalized_alias) DO NOTHING""",
            (food_id,cleaned,key,timestamp,timestamp))
    return cleaned
