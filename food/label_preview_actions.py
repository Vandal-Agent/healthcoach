"""Nutrition storage for user-confirmed package-label photo actions."""
from __future__ import annotations

import math

from food.library import (
    add_food_with_nutrition, add_user_nutrition_version, find_food, get_active_nutrition, get_food,
)

from food.ledger import active_food_id

NUTRIENTS = ("calories", "protein_g", "carbohydrates_g", "fat_g", "fiber_g", "sugar_g", "sodium_mg")


def _unit_key(unit: str) -> str:
    key = unit.strip().casefold()
    if key in {"gram", "grams", "grm"}:
        return "g"
    if key in {"milliliter", "milliliters", "millilitre", "millilitres"}:
        return "ml"
    return key


def _same_serving(food: dict, amount: float, unit: str) -> bool:
    return (food.get("serving_amount") is not None
            and math.isclose(float(food["serving_amount"]), amount, rel_tol=1e-9)
            and _unit_key(str(food.get("serving_unit") or "")) == _unit_key(unit))


def save_confirmed_label_food(
    label: dict,
    *,
    name: str,
    pantry_item: dict | None,
    activate: bool,
) -> tuple[int, int]:
    """Find/create a Food and return the ID of the exact verified label version.

    A log-only scan can use a nonactive version of a matched Food. A different
    serving can be a separate Food record; the user-confirmed Pantry identity
    remains the same when linked to it.
    """
    description = str(label["serving_description"]).strip()
    amount = float(label["serving_amount"])
    unit = str(label["serving_unit"]).strip()
    brand = str(label.get("brand") or "").strip() or None
    values = {field: None if label.get(field) is None else float(label[field]) for field in NUTRIENTS}
    if label.get("fiber_less_than_g") is not None:
        values["fiber_g"] = None
    if not label.get("readable") or not math.isfinite(amount) or amount <= 0 or not unit or not description:
        raise ValueError("The label serving is unavailable.")
    if values["calories"] is None or any(
        value is not None and (not math.isfinite(value) or value < 0) for value in values.values()
    ):
        raise ValueError("The label nutrition is unavailable.")
    source = {"verification_status": "verified", "verification_source": "user_package_label"}

    linked_id = (pantry_item or {}).get("food_id")
    linked_food = get_food(active_food_id(int(linked_id))) if linked_id else None
    if linked_food and _same_serving(linked_food, amount, unit):
        food_id = int(linked_food["food_id"])
        active = get_active_nutrition(food_id)
    else:
        # First look for an existing user-labeled variant even if the model
        # did not see a brand on today's photo.
        existing = find_food(canonical_name=name, serving_description=description, brand=brand)
        if existing is None and brand:
            unbranded = find_food(canonical_name=name, serving_description=description)
            if unbranded and unbranded.get("verification_source") == "user_package_label":
                existing = unbranded
        if existing:
            food_id = int(existing["food_id"])
            active = get_active_nutrition(food_id)
        else:
            saved = add_food_with_nutrition(
                canonical_name=name, serving_description=description, serving_amount=amount,
                serving_unit=unit, brand=brand, **source, **values,
            )
            food_id = int(saved["food"]["food_id"])
            active = saved["nutrition"]
            existing = saved["food"]
        if not _same_serving(existing, amount, unit):
            raise ValueError("A saved Food with this name has a conflicting serving.")
    if active and all(active.get(field) == value for field, value in values.items()):
        return food_id, int(active["nutrition_version_id"])
    version = add_user_nutrition_version(
        food_id=food_id, activate=activate, **source, **values,
    )
    return food_id, int(version["nutrition_version_id"])
