"""Authenticated recipe management using HealthCoach's frozen recipe versions."""
from datetime import timedelta
from hashlib import sha256
from json import dumps
from math import isfinite

from flask import abort, flash, redirect, render_template, request, url_for

from food import finder, ledger, library, recipes, recipe_import
from private_web_save_favorites import selected_meal_favorites, save_meal_favorites

NUTRIENTS = (
    ("Calories", "calories", "kcal"), ("Protein", "protein_g", "g"),
    ("Carbohydrates", "carbohydrates_g", "g"), ("Fat", "fat_g", "g"),
    ("Fiber", "fiber_g", "g"), ("Sugar", "sugar_g", "g"),
    ("Sodium", "sodium_mg", "mg"),
)
MAX_INGREDIENTS = 30


def stamp(value):
    """Bind only a short digest to the server-held action token."""
    return sha256(dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                        default=str).encode("utf-8")).hexdigest()


def finite_positive(value, maximum):
    try:
        numeric = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Enter a valid number.") from None
    if not isfinite(numeric) or not 0 < numeric <= maximum:
        raise ValueError("Enter a valid positive number.")
    return numeric


def read_recipe(recipe_id):
    recipe = recipes.get_saved_recipe(recipe_id)
    if recipe is None:
        abort(404, "That recipe was not found.")
    linked = recipes.list_saved_recipe_ingredients(recipe_id)
    return recipe, linked


def full_links(recipe, linked):
    """Do not silently replace legacy/manual ingredient text with a partial list."""
    display = recipe.get("ingredients") or []
    return bool(linked and len(display) == len(linked)
                and [r["position"] for r in linked] == list(range(1,len(linked)+1))
                and all(str(r["amount_description"]).strip() == str(i.get("amount","")).strip()
                        for i,r in zip(display,linked)))


def ingredient_choices():
    locations = {int(row["food_id"]): row for row in finder.list_food_locations()
                 if row.get("verification_source") != "archived_user_food"}
    candidates = recipes.list_recipe_ingredient_foods()
    return {int(row["food_id"]): {**row, "aliases": locations[int(row["food_id"])].get("aliases") or "",
                                     "pantry_count": locations[int(row["food_id"])].get("pantry_count") or 0}
            for row in candidates
            if int(row["food_id"]) in locations
            and all(isinstance(row.get(field),(int,float)) and isfinite(row[field]) and row[field]>=0
                    for field in recipes.NUTRIENT_FIELDS)
            and isinstance(row.get("serving_amount"),(int,float))
            and isfinite(row["serving_amount"]) and row["serving_amount"]>0
            and (row.get("serving_unit") or "").strip()}


def choices_stamp(choices):
    return stamp([(key,v["canonical_name"],v["serving_description"],v["serving_amount"],v["serving_unit"],
                   v["nutrition_version_id"]) for key,v in choices.items()])


def active_recipe(recipe):
    current = finder.get_food_location(int(recipe["food_id"]))
    return bool(current and current.get("verification_source") != "archived_user_food"
                and current.get("active_nutrition_version_id") == recipe["nutrition_version_id"]
                and isinstance(recipe.get("calories"),(int,float))
                and isfinite(recipe["calories"]) and recipe["calories"]>=0)


def assert_name_available(name):
    if library.find_food(canonical_name=name,serving_description="1 saved recipe serving"):
        abort(409, "A saved food or recipe already uses that name. Choose a different recipe name.")
    if any(r["canonical_name"].casefold()==name.casefold() for r in recipes.list_saved_recipes()):
        abort(409, "A saved recipe already uses that name. Choose a different name.")


def read_draft(recipe, choices, *, versioned=False):
    if recipe is None:
        name = request.form.get("name","").strip()
        meal_type = request.form.get("meal_type","")
        if not name or len(name)>120 or meal_type not in ("lunch","dinner"):
            abort(400,"Enter a recipe name (up to 120 characters) and choose lunch or dinner.")
        assert_name_available(name)
    else:
        name,meal_type = recipe["canonical_name"],recipe["meal_type"]
    summary = request.form.get("summary","").strip()
    steps = [step.strip() for step in request.form.get("steps","").splitlines() if step.strip()]
    if len(summary)>1500 or not steps or sum(map(len,steps))>3000 or len(steps)>50:
        abort(400,"Enter preparation steps (one per line, up to 3,000 characters total). Summary is optional.")
    try:
        portions = finite_positive(request.form.get("yield_servings"),100)
    except ValueError:
        abort(400,"Recipe yield must be a positive number no greater than 100.")
    ids = request.form.getlist("ingredient_id")
    amounts = request.form.getlist("amount")
    if len(ids)!=len(amounts) or not 1<=len(ids)<=MAX_INGREDIENTS:
        abort(400,"Choose up to 30 ingredients.")
    versions = request.form.getlist("ingredient_version") if versioned else [""] * len(ids)
    if len(versions)!=len(ids):
        abort(400,"Choose each ingredient and its saved nutrition version.")
    ingredients=[]
    for raw_id,amount,version in zip(ids,amounts,versions):
        amount = amount.strip()
        if not raw_id and not amount:
            continue
        if not raw_id or not amount or len(amount)>100:
            abort(400,"Choose a saved ingredient and enter its amount, or leave both blank.")
        try:
            food_id = int(raw_id)
        except ValueError:
            abort(400,"Choose an available saved ingredient.")
        if food_id not in choices:
            abort(409,"An ingredient is no longer available with complete nutrition. Refresh and choose again.")
        if versioned and version != str(choices[food_id]["nutrition_version_id"]):
            abort(409,"An ingredient changed. Review its current saved nutrition before continuing.")
        try:
            ingredient=recipes.prepare_recipe_ingredient(
                food_id=food_id, nutrition_version_id=choices[food_id]["nutrition_version_id"],
                amount_description=amount)
            multiplier=finite_positive(ingredient["serving_multiplier"],1000)
            if any(not isfinite(v) or v<0 for v in ingredient["nutrition"].values()):
                raise ValueError("Invalid ingredient nutrition.")
        except (ValueError,TypeError,OverflowError):
            abort(400,f"Check the amount for {choices[food_id]['canonical_name']}. Use servings or units supported by its label.")
        ingredients.append(ingredient)
    try:
        calculated=recipes.calculate_recipe_nutrition(ingredients,yield_servings=portions)
        if (not isfinite(calculated["per_serving"]["calories"])
            or calculated["per_serving"]["calories"]<=0
            or any(not isfinite(v) or v<0 for row in calculated.values() for v in row.values())):
            raise ValueError
    except (ValueError,TypeError,OverflowError):
        abort(400,"Add at least one ingredient with calories and a valid serving yield.")
    return {"name":name,"meal_type":meal_type,"yield_servings":portions,
            "summary":summary,"preparation_steps":steps,"ingredients":ingredients,
            "calculated":calculated}


def register_recipe_routes(app, *, writable, today, selected_day, meal_value, issue, consume,
                           mutation_lock, sync_after, candidate_reader=None, detail_reader=None):
    """Use parent app's authentication, CSRF, one-use actions and shared lock."""
    def check_writable():
        if not writable:
            abort(403,"Recipe management is not configured.")

    from private_web_recipe_picker import register_picker_routes
    register_picker_routes(app,writable=writable,issue=issue,consume=consume,mutation_lock=mutation_lock,
                           choices_reader=ingredient_choices,candidate_reader=candidate_reader,detail_reader=detail_reader)

    @app.get("/recipes")
    def recipes_list():
        with mutation_lock:
            items=recipes.list_saved_recipes()
        return render_template("recipes_list.html",recipes=items,day=selected_day(request.args.get("day")))

    @app.get("/recipes/<int:recipe_id>")
    def recipe_detail(recipe_id):
        with mutation_lock:
            recipe,linked=read_recipe(recipe_id)
            available=active_recipe(recipe)
            linked_ok=full_links(recipe,linked)
        return render_template("recipe_detail.html",recipe=recipe,linked=linked,linked_ok=linked_ok,
                               active=available,nutrients=NUTRIENTS,day=selected_day(request.args.get("day")))

    def editable(recipe_id):
        if recipe_id is None:
            return None,[]
        recipe,linked=read_recipe(recipe_id)
        if not full_links(recipe,linked):
            abort(409,"This older recipe has no complete ingredient-version links. You can still view and log its saved nutrition. Create a new recipe to recalculate from ingredients.")
        if not active_recipe(recipe):
            abort(409,"This recipe's active food is no longer available.")
        return recipe,linked

    def editor(recipe_id=None):
        check_writable()
        with mutation_lock:
            recipe,linked=editable(recipe_id)
            choices=ingredient_choices()
            recipe_stamp=stamp((recipe,linked))
            binding=("recipe-form",recipe_id,recipe_stamp,choices_stamp(choices))
            if request.method=="GET":
                rows=[{"food_id":r["food_id"],"amount":r["amount_description"],"name":r["canonical_name"],
                       "version_changed":r["food_id"] in choices and r["nutrition_version_id"] != choices[r["food_id"]]["nutrition_version_id"]}
                      for r in linked]
                if len(rows)>MAX_INGREDIENTS:
                    abort(409,"This recipe exceeds the web editor's 30-ingredient limit. View or log the existing recipe instead.")
                rows+= [{"food_id":None,"amount":"","name":"","version_changed":False} for _ in range(max(0,min(3,MAX_INGREDIENTS)-len(rows)))]
                return render_template("recipe_editor.html",recipe=recipe,choices=choices,rows=rows,
                                       max_ingredients=MAX_INGREDIENTS,action=issue(binding),
                                       ui_action=issue(("recipe-form-ui",recipe_id,recipe_stamp)))
            versioned=request.form.get("editor_mode")=="versioned"
            draft=read_draft(recipe,choices,versioned=versioned)
            consume(("recipe-form-ui",recipe_id,recipe_stamp) if versioned else binding)
            confirm_binding=("recipe-confirm",recipe_id,recipe_stamp,stamp(draft))
            token=issue(confirm_binding)
        return render_template("recipe_review.html",recipe=recipe,draft=draft,action=token,nutrients=NUTRIENTS)

    @app.route("/recipes/import",methods=["GET","POST"])
    def recipe_import_paste():
        check_writable()
        if request.method=="GET":
            return render_template("recipe_import.html",stage="paste",action=issue(("recipe-import-paste",)))
        text=request.form.get("ingredients","")
        try:
            text="\n".join(recipe_import.lines(text))
        except ValueError as exc:
            abort(400,str(exc))
        consume(("recipe-import-paste",))
        with mutation_lock:
            choices=ingredient_choices()
            rows=recipe_import.suggest(text,choices,finder.list_food_locations())
            binding=("recipe-import-resolve",stamp(text),choices_stamp(choices))
            action=issue(binding)
        return render_template("recipe_import.html",stage="resolve",text=text,rows=rows,
                               choices=choices,action=action)

    @app.post("/recipes/import/resolve")
    def recipe_import_resolve():
        check_writable()
        text=request.form.get("ingredients","")
        try:
            lines=recipe_import.lines(text)
            text="\n".join(lines)
        except ValueError as exc:
            abort(400,str(exc))
        ids=request.form.getlist("ingredient_id")
        amounts=request.form.getlist("amount")
        if len(ids)!=len(lines) or len(amounts)!=len(lines):
            abort(400,"Resolve or explicitly omit every imported ingredient line.")
        with mutation_lock:
            choices=ingredient_choices()
            resolve_binding=("recipe-import-resolve",stamp(text),choices_stamp(choices))
            consume(resolve_binding)
            rows=[]
            review_rows=[]
            invalid=False
            for line,raw_id,amount in zip(lines,ids,amounts):
                review_row={"line":line,"food_id":None,"amount":amount[:100],
                            "reason":None,"selected_by_user":True,"omitted":raw_id=="omit"}
                review_rows.append(review_row)
                if raw_id=="omit":
                    continue
                try:
                    food_id=int(raw_id)
                    food=choices[food_id]
                    review_row["food_id"]=food_id
                except (ValueError,TypeError,KeyError,OverflowError):
                    review_row["reason"]="Choose an available saved food, or explicitly omit this line."
                    invalid=True
                    continue
                try:
                    amount=amount.strip()
                    if not amount or len(amount)>100:
                        raise ValueError
                    amount=recipe_import.amount_for_food(amount,food)
                    prepared=recipes.prepare_recipe_ingredient(food_id=food_id,
                        nutrition_version_id=food["nutrition_version_id"],amount_description=amount)
                    finite_positive(prepared["serving_multiplier"],1000)
                except (ValueError,TypeError,KeyError,OverflowError):
                    review_row["reason"]="Check the amount: use a positive measured quantity that converts to this saved serving."
                    invalid=True
                    continue
                rows.append({"food_id":food_id,"amount":amount,"name":food["canonical_name"],
                             "version_changed":False,"original_line":line})
            if invalid or not rows:
                error=("Correct the marked ingredient lines, then continue." if invalid else
                       "Include at least one imported ingredient.")
                return render_template("recipe_import.html",stage="resolve",text=text,
                    rows=review_rows,choices=choices,action=issue(resolve_binding),error=error),400
            binding=("recipe-form",None,stamp((None,[])),choices_stamp(choices))
            action=issue(binding)
        return render_template("recipe_editor.html",recipe=None,choices=choices,rows=rows,
            max_ingredients=MAX_INGREDIENTS,action=action,imported=True,
            ui_action=issue(("recipe-form-ui",None,stamp((None,[])))))

    @app.route("/recipes/new",methods=["GET","POST"])
    def recipe_create():
        return editor()

    @app.route("/recipes/<int:recipe_id>/edit",methods=["GET","POST"])
    def recipe_edit(recipe_id):
        return editor(recipe_id)

    def confirm_editor(recipe_id=None):
        check_writable()
        selected_favorites = selected_meal_favorites()
        with mutation_lock:
            recipe,linked=editable(recipe_id)
            choices=ingredient_choices()
            draft=read_draft(recipe,choices)
            consume(("recipe-confirm",recipe_id,stamp((recipe,linked)),stamp(draft)))
            # Complete validation before any write. Actual storage uses the
            # same recipe-builder API as Telegram, preserving old ledger rows.
            kwargs={"yield_servings":draft["yield_servings"],"ingredients":draft["ingredients"],
                    "preparation_steps":draft["preparation_steps"],"summary":draft["summary"]}
            try:
                if recipe_id is None:
                    result=recipes.create_saved_recipe_from_ingredients(name=draft["name"],
                               meal_type=draft["meal_type"],**kwargs)
                    if not result["created"]:
                        abort(409,"That recipe already exists. Check your recipe list.")
                else:
                    result=recipes.update_saved_recipe_from_ingredients(recipe_id,**kwargs)
            except (ValueError,RuntimeError):
                abort(503,"Could not confirm the recipe was saved. Check your recipe list before trying again.")
            rid=result["recipe"]["saved_recipe_id"]
            save_meal_favorites(result["recipe"]["food_id"], selected_favorites)
        flash("Recipe saved. Food log unchanged.","success")
        return redirect(url_for("recipe_detail",recipe_id=rid),code=303)

    @app.post("/recipes/new/confirm")
    def recipe_create_confirm():
        return confirm_editor()

    @app.post("/recipes/<int:recipe_id>/edit/confirm")
    def recipe_edit_confirm(recipe_id):
        return confirm_editor(recipe_id)

    def log_parameters():
        raw_day = request.form.get("day")
        if not raw_day:
            abort(400,"Choose the date for this meal.")
        day=selected_day(raw_day)
        meal=meal_value(request.form.get("meal"))
        try:
            quantity=finite_positive(request.form.get("quantity"),100)
        except ValueError:
            abort(400,"Enter a serving amount between 0 and 100.")
        return day,meal,quantity

    def require_loggable(recipe):
        if not active_recipe(recipe):
            abort(409,"This recipe is no longer available for food logging.")

    @app.route("/recipes/<int:recipe_id>/log",methods=["GET","POST"])
    def recipe_log(recipe_id):
        check_writable()
        with mutation_lock:
            recipe,linked=read_recipe(recipe_id)
            require_loggable(recipe)
            fingerprint=stamp((recipe,linked))
            binding=("recipe-log",recipe_id,fingerprint)
            if request.method=="GET":
                day=selected_day(request.args.get("day"))
                meal=meal_value(request.args.get("meal",recipe["meal_type"]))
                return render_template("recipe_log.html",recipe=recipe,day=day,meal=meal,
                    current=today(),yesterday=today()-timedelta(days=1),action=issue(binding))
            day,meal,quantity=log_parameters()
            consume(binding)
            action=issue(("recipe-log-confirm",recipe_id,fingerprint,str(day),meal,quantity))
        return render_template("recipe_log_review.html",recipe=recipe,day=day,meal=meal,quantity=quantity,action=action)

    @app.post("/recipes/<int:recipe_id>/log/confirm")
    def recipe_log_confirm(recipe_id):
        check_writable()
        with mutation_lock:
            recipe,linked=read_recipe(recipe_id)
            require_loggable(recipe)
            day,meal,quantity=log_parameters()
            consume(("recipe-log-confirm",recipe_id,stamp((recipe,linked)),str(day),meal,quantity))
            ledger.add_food_entry(entry_date=day,meal_category=meal,food_id=int(recipe["food_id"]),
                                 quantity=quantity,nutrition_version_id=int(recipe["nutrition_version_id"]),
                                 logging_source="recipe")
            sync_after(day)
        return redirect(url_for("home",day=day),code=303)

    @app.route("/recipes/<int:recipe_id>/remove",methods=["GET","POST"])
    def recipe_remove(recipe_id):
        check_writable()
        with mutation_lock:
            recipe,linked=read_recipe(recipe_id)
            binding=("recipe-remove",recipe_id,stamp((recipe,linked)))
            if request.method=="GET":
                return render_template("recipe_remove.html",recipe=recipe,action=issue(binding))
            if request.form.get("confirm")!="yes":
                abort(400,"Confirm removal of this saved recipe first.")
            consume(binding)
            recipes.delete_saved_recipe(recipe_id)
        flash("Removed from Saved Recipes. Your previous food log and saved Food nutrition were kept.","success")
        return redirect(url_for("recipes_list"),code=303)
