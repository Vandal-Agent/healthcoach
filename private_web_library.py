"""Private web Pantry and Food Library management using shared record APIs."""
from math import isfinite
import sqlite3

from flask import abort, flash, redirect, render_template, request, url_for

from food import database, finder, library, pantry
from food.nutrition_provider import parse_serving_description
from private_web_save_favorites import selected_meal_favorites, save_meal_favorites


NUTRIENTS = (
    ("calories", "Calories (kcal)"), ("protein_g", "Protein (g)"),
    ("carbohydrates_g", "Carbohydrates (g)"), ("fat_g", "Fat (g)"),
    ("fiber_g", "Fiber (g)"), ("sugar_g", "Sugar (g)"),
    ("sodium_mg", "Sodium (mg)"),
)
USER_SOURCES = {"user_package_label", "user_entered"}


def active(food):
    return food and food.get("verification_source") != "archived_user_food"


def ready(food):
    return (active(food) and food.get("active_nutrition_version_id")
            and isinstance(food.get("calories"), (int, float))
            and isfinite(food["calories"]) and food["calories"] >= 0)


def editable(food):
    return bool(active(food) and food.get("verification_source") in USER_SOURCES
                and food.get("active_nutrition_version_id")
                and not food.get("is_saved_recipe") and food.get("food_type") != "recipe")


def archive_dependencies(food):
    dependencies = [label for field, label in (
        ("pantry_count", "Pantry items"), ("favorite_count", "Quick Log favorites"),
        ("barcode_count", "barcode mappings"), ("recipe_ingredient_count", "saved recipes"),
        ("is_saved_recipe", "the saved recipe itself"),
    ) if food.get(field)]
    # Preserve remembered custom serving phrases too. This read uses the
    # shared database module's path and never mutates a dependency.
    with database.get_connection(database.DATABASE_PATH) as connection:
        if connection.execute("SELECT 1 FROM portion_profiles WHERE food_id = ? LIMIT 1",
                              (food["food_id"],)).fetchone():
            dependencies.append("saved portion profiles")
    return dependencies


def food_snapshot(food):
    return (
        food.get("food_id"), food.get("canonical_name"), food.get("brand"),
        food.get("restaurant"), food.get("serving_description"),
        food.get("active_nutrition_version_id"), food.get("verification_source"),
        food.get("verification_status"),
    )


def pantry_snapshot(item):
    return tuple(item.get(key) for key in (
        "pantry_item_id", "display_name", "normalized_name", "food_id",
        "storage_area", "food_category", "source", "barcode_text",
        "nutrition_version_id", "verification_source", "updated_at",
    ))


def field_text(name, label, maximum, *, minimum=1, optional=False, default=None):
    text = request.form.get(name, default if default is not None else "").strip()
    if not text and optional:
        return None
    if (not minimum <= len(text) <= maximum
            or any(ord(c) < 32 or ord(c) == 127 for c in text)):
        abort(400, f"{label} must be {minimum}–{maximum} characters.")
    return text


def nutrients(default=None):
    values = {}
    for key, label in NUTRIENTS:
        raw = request.form.get(key)
        if raw is None and default is not None:
            raw = default.get(key)
        if raw is None or str(raw).strip() == "":
            if key == "calories":
                abort(400, "Enter calories per serving (zero is allowed).")
            values[key] = None
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            abort(400, f"{label} must be a number.")
        if not isfinite(value) or not 0 <= value <= 1_000_000:
            abort(400, f"{label} must be between 0 and 1,000,000.")
        values[key] = value
    return values


def verification():
    choice = request.form.get("verification", "estimated")
    if choice == "label":
        return {"verification_status":"verified", "verification_source":"user_package_label"}
    if choice == "confirmed":
        return {"verification_status":"verified", "verification_source":"user_entered"}
    if choice == "estimated":
        return {"verification_status":"estimated", "verification_source":"user_entered"}
    abort(400, "Choose whether nutrition is confirmed or estimated.")


def serving_parts(serving):
    try:
        amount, unit = parse_serving_description(serving)
    except ValueError:
        abort(400, "Use a serving starting with a number, such as 1 bag (30 g) or 100 g.")
    if not isfinite(amount) or not 0 < amount <= 100_000 or len(unit) > 100:
        abort(400, "Enter a valid serving amount and unit.")
    return amount, unit


def pantry_fields():
    storage = request.form.get("storage_area", "unsorted")
    category = request.form.get("food_category", "unsorted")
    try:
        return (pantry.validate_pantry_storage_area(storage),
                pantry.validate_pantry_food_category(category))
    except ValueError:
        abort(400, "Choose a valid category and storage location.")


def pantry_name():
    name = field_text("name", "Pantry name", 120)
    try:
        return pantry.clean_pantry_name(name), pantry.pantry_name_key(name)
    except ValueError:
        abort(400, "Enter a Pantry name containing letters or numbers.")


def pantry_name_exists(key):
    return any(pantry.pantry_name_key(item["display_name"]) == key
               for item in pantry.list_pantry_items())


def food_choice():
    """Bind each visible selection to the current nutrition version."""
    raw = request.form.get("food_choice", "")
    try:
        food_id, version = map(int, raw.split(":"))
    except (ValueError, TypeError):
        abort(400, "Choose a saved food with nutrition.")
    food = finder.get_food_location(food_id)
    if not ready(food) or int(food["active_nutrition_version_id"]) != version:
        abort(409, "That food's nutrition changed. Refresh and choose it again.")
    return food


def register_library_routes(app, *, issue, consume, mutation_lock, writable):
    """Register the existing browse endpoint and separate bounded mutations."""
    def require_write():
        if not writable:
            abort(403, "Library and Pantry management is disabled until safe logging is configured.")

    def lookup_food(food_id, *, posting=False):
        food = finder.get_food_location(food_id)
        if not active(food):
            abort(409 if posting else 404, "That Food Library record no longer exists.")
        return food

    def lookup_pantry(pantry_id, *, posting=False):
        item = next((p for p in pantry.list_pantry_items() if p["pantry_item_id"] == pantry_id), None)
        if item is None:
            abort(409 if posting else 404, "That Pantry item no longer exists.")
        return item

    def choices():
        return [f for f in finder.list_food_locations() if ready(f)]

    @app.route("/library", methods=["GET", "POST"])
    def library_view():
        kind = request.values.get("kind", "library")
        if kind not in ("library", "pantry"):
            abort(400, "Choose Pantry or Food Library.")
        query = request.form.get("query", "").strip()
        if len(query) == 1 or len(query) > 150:
            abort(400, "Search for 2–150 characters.")
        if kind == "pantry":
            items = pantry.list_pantry_items()
            if query:
                key = query.casefold()
                items = [p for p in items if key in " ".join(str(p.get(f) or "") for f in
                         ("display_name", "canonical_name", "brand")).casefold()]
            return render_template("library.html",kind=kind,query=query,items=items,
                                   foods=[],storage_areas=pantry.PANTRY_STORAGE_AREAS,
                                   food_categories=pantry.PANTRY_FOOD_CATEGORIES)
        results = finder.search_food_locations(query, limit=150) if query else finder.list_food_locations()
        foods = [f for f in results if active(f)]
        return render_template("library.html",kind=kind,query=query,foods=foods,items=[])

    @app.route("/library/food/add", methods=["GET", "POST"])
    def library_food_add():
        require_write()
        binding = ("library-food-add",)
        if request.method == "POST":
            name = field_text("name","Food name",120,minimum=2)
            brand = field_text("brand","Brand",120,optional=True)
            serving = field_text("serving","Serving description",200)
            amount, unit = serving_parts(serving)
            data = nutrients()
            source = verification()
            selected_favorites = selected_meal_favorites()
            with mutation_lock:
                consume(binding)
                try:
                    result = library.add_food_with_nutrition(
                        canonical_name=name, brand=brand, serving_description=serving,
                        serving_amount=amount, serving_unit=unit, **source, **data)
                except (ValueError, sqlite3.IntegrityError):
                    abort(409,"A matching food already exists or could not be saved. Nothing was overwritten.")
                if not result.get("created"):
                    abort(409, "That food and serving already exist. Open the existing record to edit it.")
                save_meal_favorites(result["food"]["food_id"], selected_favorites)
            flash("Food added to your library. Nothing was logged.", "success")
            return redirect(url_for("library_food_detail",food_id=result["food"]["food_id"]),code=303)
        return render_template("library_food_add.html",action=issue(binding),nutrients=NUTRIENTS)

    @app.route("/library/food/<int:food_id>", methods=["GET", "POST"])
    def library_food_detail(food_id):
        with mutation_lock:
            food = lookup_food(food_id,posting=request.method=="POST")
            can_edit = editable(food)
            dependencies = archive_dependencies(food)
            if request.method == "POST":
                require_write()
                if not can_edit:
                    abort(403,"Provider and recipe food records are read-only here.")
                operation=request.form.get("operation")
                if operation not in ("rename","nutrition","archive"):
                    abort(400,"Choose a food action.")
                binding=("library-food",operation,food_snapshot(food))
                if operation=="rename":
                    name=field_text("name","Food name",120,minimum=2)
                    consume(binding)
                    try:
                        library.update_user_saved_food_identity(food_id=food_id,canonical_name=name)
                    except (ValueError,sqlite3.IntegrityError):
                        abort(409,"That food name and serving conflict with an existing food.")
                    message="Food renamed."
                elif operation=="nutrition":
                    serving=field_text("serving","Serving description",200,default=food.get("serving_description") or "")
                    changed=serving != food.get("serving_description")
                    if changed:
                        serving_parts(serving)
                    data=nutrients(food)
                    source=verification()
                    consume(binding)
                    try:
                        library.add_user_nutrition_version(food_id=food_id,
                            serving_description=serving if changed else None,**data,**source)
                    except (ValueError,sqlite3.IntegrityError):
                        abort(409,"The revised serving conflicts with another saved food or is invalid.")
                    message="Nutrition saved as a new version. Past food logs keep their original nutrition."
                else:
                    if request.form.get("confirm")!="yes":
                        abort(400,"Confirm archive first.")
                    if dependencies:
                        abort(409,"This food is still used by "+", ".join(dependencies)+". Remove those links first.")
                    consume(binding)
                    try:
                        library.archive_user_saved_food(food_id)
                    except ValueError:
                        abort(409,"That saved food changed. Refresh and try again.")
                    flash("Food archived. Past food logs and nutrition versions were retained.","success")
                    return redirect(url_for("library_view",kind="library"),code=303)
                flash(message+" Nothing was logged.","success")
                return redirect(url_for("library_food_detail",food_id=food_id),code=303)
            actions = {}
            if writable and can_edit:
                for op in ("rename","nutrition","archive"):
                    if op!="archive" or not dependencies:
                        actions[op]=issue(("library-food",op,food_snapshot(food)))
        return render_template("library_food_detail.html",food=food,can_edit=can_edit,
                               actions=actions,dependencies=dependencies,nutrients=NUTRIENTS,
                               can_link=ready(food))

    @app.route("/library/pantry/add", methods=["GET","POST"])
    def library_pantry_add():
        require_write()
        raw_id=request.args.get("food_id")
        with mutation_lock:
            food=None
            if raw_id:
                try:
                    food_id=int(raw_id)
                except ValueError:
                    abort(400,"Choose a saved food.")
                food=lookup_food(food_id,posting=request.method=="POST")
                if not ready(food):
                    abort(409,"Choose a food with usable nutrition.")
            binding=("library-pantry-add", food_snapshot(food) if food else None)
            if request.method=="POST":
                name,key=pantry_name()
                storage,category=pantry_fields()
                consume(binding)
                if pantry_name_exists(key):
                    abort(409,"A Pantry item with that name already exists. Open it to manage the existing item.")
                try:
                    item=pantry.add_pantry_item(display_name=name,food_id=food["food_id"] if food else None,
                        source="saved_food" if food else "manual",storage_area=storage,food_category=category)
                except (ValueError,sqlite3.IntegrityError):
                    abort(409,"That Pantry item could not be saved.")
                flash("Pantry item added. Nothing was logged.","success")
                return redirect(url_for("library_pantry_detail",pantry_id=item["pantry_item_id"]),code=303)
            action=issue(binding)
        return render_template("library_pantry_add.html",food=food,action=action,
            storage_areas=pantry.PANTRY_STORAGE_AREAS,food_categories=pantry.PANTRY_FOOD_CATEGORIES)

    @app.route("/library/pantry/<int:pantry_id>",methods=["GET","POST"])
    def library_pantry_detail(pantry_id):
        with mutation_lock:
            item=lookup_pantry(pantry_id,posting=request.method=="POST")
            operations=("rename","organize","link","unlink","remove")
            if request.method=="POST":
                require_write()
                op=request.form.get("operation")
                if op not in operations:
                    abort(400,"Choose a Pantry action.")
                binding=("library-pantry",op,pantry_snapshot(item))
                if op=="rename":
                    name,_=pantry_name()
                    consume(binding)
                    try:
                        pantry.rename_pantry_item(pantry_id,display_name=name)
                    except (ValueError,sqlite3.IntegrityError):
                        abort(409,"That Pantry name is already used or the item changed.")
                    message="Pantry item renamed."
                elif op=="organize":
                    storage,category=pantry_fields()
                    consume(binding)
                    try:
                        pantry.update_pantry_item_organization(pantry_id,storage_area=storage,food_category=category)
                    except ValueError:
                        abort(409,"The Pantry item changed. Refresh and try again.")
                    message="Category and storage location saved."
                elif op=="link":
                    target=food_choice()
                    if item.get("barcode_text") and item.get("food_id") != target["food_id"]:
                        abort(409,"This Pantry item's barcode refers to the original food. Unlink its nutrition first.")
                    if item.get("food_id") and item["food_id"] != target["food_id"] and request.form.get("confirm")!="yes":
                        abort(400,"Confirm changing the linked nutrition first.")
                    consume(binding)
                    try:
                        pantry.link_pantry_item_to_food(pantry_id,food_id=target["food_id"],source="saved_food")
                    except ValueError:
                        abort(409,"That Pantry item or its nutrition changed. Refresh and try again.")
                    message="Saved food linked to Pantry."
                elif op=="unlink":
                    if request.form.get("confirm")!="yes":
                        abort(400,"Confirm unlinking nutrition from this Pantry item first.")
                    if not item.get("food_id"):
                        abort(409,"This Pantry item has no linked nutrition.")
                    consume(binding)
                    try:
                        pantry.unlink_pantry_item_nutrition(pantry_id)
                    except ValueError:
                        abort(409,"The Pantry item changed. Refresh and try again.")
                    message="Pantry nutrition link removed. Food Library and barcode mapping were retained."
                else:
                    if request.form.get("confirm")!="yes":
                        abort(400,"Confirm removal from Pantry first.")
                    consume(binding)
                    if not pantry.remove_pantry_item(pantry_id):
                        abort(409,"The Pantry item was already removed.")
                    flash("Removed from Pantry only. The Food Library and past food logs are unchanged.","success")
                    return redirect(url_for("library_view",kind="pantry"),code=303)
                flash(message+" Nothing was logged.","success")
                return redirect(url_for("library_pantry_detail",pantry_id=pantry_id),code=303)
            actions={op:issue(("library-pantry",op,pantry_snapshot(item))) for op in operations
                     if op!="unlink" or item.get("food_id")} if writable else {}
            foods=choices() if writable else []
            linked=finder.get_food_location(item["food_id"]) if item.get("food_id") else None
        return render_template("library_pantry_detail.html",item=item,actions=actions,foods=foods,
            linked=linked if active(linked) else None,storage_areas=pantry.PANTRY_STORAGE_AREAS,
            food_categories=pantry.PANTRY_FOOD_CATEGORIES)
