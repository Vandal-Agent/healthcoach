"""Recipe-only ingredient lookup. No diary or recipe writes occur here."""
from json import loads, dumps
from math import isfinite
from threading import Lock
from time import monotonic
from flask import abort, request
from food import library, online_lookup, recipes
from food.resolver import is_trusted_saved_food
from private_web_barcode_scan import normalize_scanned_barcode
from private_web_online_food import match


def card(food):
    return {k: food.get(k) for k in (
        "food_id","nutrition_version_id","canonical_name","brand","serving_description",
        "serving_amount","serving_unit","calories","protein_g","aliases","pantry_count")}


def serialize(value):
    return dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def parsed(field):
    try:
        value=loads(request.form.get(field,""))
        if not isinstance(value,dict):
            raise ValueError
        return value
    except (ValueError,TypeError):
        abort(400,"Invalid lookup result. Search again.")


def complete(food):
    return bool(food and all(type(food.get(k)) in (int,float) and isfinite(food[k]) and food[k]>=0
                             for k in recipes.NUTRIENT_FIELDS)
                and type(food.get("serving_amount")) in (int,float) and isfinite(food["serving_amount"])
                and food["serving_amount"]>0 and food.get("serving_unit"))


def register_picker_routes(app, *, writable, issue, consume, mutation_lock, choices_reader,
                           candidate_reader=None, detail_reader=None):
    network=Lock()
    last_search=0.

    def ensure():
        if not writable:
            abort(403)

    def provider(fn,*args):
        if not network.acquire(blocking=False):
            abort(429,"Another recipe lookup is running. Try again shortly.")
        try:
            return fn(*args)
        except Exception:
            abort(503,"Food provider unavailable; try again or complete the food in Food Library.")
        finally:
            network.release()

    @app.post("/recipes/ingredients/lookup")
    def recipe_ingredient_lookup():
        nonlocal last_search
        ensure()
        query=request.form.get("query","").strip()
        if not 2<=len(query)<=150:
            abort(400,"Enter a food name or barcode.")
        barcode=""
        kind=request.form.get("barcode_format")
        if kind is not None:
            try:
                barcode=normalize_scanned_barcode(query,kind)
            except ValueError:
                abort(400,"Check the printed barcode and its format.")
            query=barcode
            with mutation_lock:
                saved=library.get_barcode_food(barcode)
                if saved:
                    selected=choices_reader().get(saved["food_id"])
                    if not selected:
                        abort(409,"This barcode is saved but has incomplete or unverified nutrition. Review it in Food Library.")
                    return {"saved":card(selected)}
        if monotonic()-last_search<6:
            abort(429,"Wait six seconds between online searches.")
        last_search=monotonic()
        options,unavailable=provider(candidate_reader or online_lookup.candidates,query,"auto")
        return {"candidates":[{"candidate":serialize(c),"name":c["name"],"brand":c["brand"],"kind":c["kind"],
                               "barcode":barcode,"action":issue(("recipe-ingredient-select",serialize(c),barcode))}
                              for c in options[:12]],"unavailable":bool(unavailable)}

    @app.post("/recipes/ingredients/select")
    def recipe_ingredient_select():
        ensure()
        candidate=parsed("candidate")
        barcode=request.form.get("barcode","")
        consume(("recipe-ingredient-select",serialize(candidate),barcode))
        food=provider(detail_reader or online_lookup.detail,candidate)
        if not complete(food):
            abort(409,"This result lacks complete nutrition. Complete the package label in Food Library first.")
        if food["verification_status"]!="verified" and candidate["provider"]!="off":
            abort(409,"This ingredient is not verified.")
        if food["verification_status"]=="verified" and not is_trusted_saved_food(food):
            abort(409,"This source cannot be used for recipe calculation.")
        with mutation_lock:
            existing=match(food)
            if existing and existing[0] not in choices_reader():
                abort(409,"This saved food needs verified complete nutrition in Food Library.")
        raw=serialize(food)
        return {"food":food,"food_json":raw,"barcode":barcode,
                "action":issue(("recipe-ingredient-save",raw,barcode))}

    @app.post("/recipes/ingredients/save")
    def recipe_ingredient_save():
        ensure()
        food=parsed("food")
        barcode=request.form.get("barcode","")
        if request.form.get("confirmed")!="yes":
            abort(400,"Confirm the nutrition before adding it.")
        consume(("recipe-ingredient-save",serialize(food),barcode))
        if not complete(food):
            abort(409,"All nutrition fields must be present.")
        community=food["verification_status"]!="verified"
        if community and request.form.get("label_checked")!="yes":
            abort(400,"Compare every nutrition value and serving with the actual package first.")
        if not community and not is_trusted_saved_food(food):
            abort(409,"Unverified ingredient.")
        with mutation_lock:
            existing=match(food)
            if barcode:
                mapped=library.get_barcode_food(barcode)
                if mapped and (not existing or mapped["food_id"]!=existing[0]):
                    abort(409,"This barcode is now linked to another food. Scan again.")
            if existing:
                fid=existing[0]
                if fid not in choices_reader():
                    abort(409,"Review the saved nutrition in Food Library first.")
            else:
                values=dict(food)
                if community:
                    values.update(verification_status="verified",verification_source="user_package_label")
                try:
                    result=library.add_food_with_nutrition(**values)
                    if not result["created"]:
                        abort(409,"A matching food was saved by another account. Search your library again.")
                    fid=result["food"]["food_id"]
                except (ValueError,RuntimeError):
                    abort(409,"Food could not be saved safely. Search your library again.")
            selected=choices_reader().get(fid)
            if not selected:
                abort(409,"Food nutrition needs review in Food Library.")
            if barcode:
                try:
                    library.save_barcode_mapping(barcode=barcode,food_id=fid,replace=False)
                except ValueError:
                    abort(409,"Barcode mapping changed. Food may be saved; search your library. Nothing was logged.")
        return {"saved":card(selected)}
