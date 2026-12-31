"""Recipe-only ingredient lookup. No diary or recipe writes occur here."""
from json import loads, dumps
from math import isfinite
from threading import Lock
from time import monotonic
import re
from flask import abort, request
from food import finder, library, online_lookup, recipes
from food.nutrition_provider import parse_serving_description
from food.resolver import is_trusted_saved_food
from private_web_barcode_scan import normalize_scanned_barcode
from private_web_online_food import match
from private_web_save_favorites import selected_meal_favorites, save_meal_favorites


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


def usable_number(value, limit=1000000):
    try:
        return type(value) in (int,float) and isfinite(value) and 0<=value<=limit
    except (TypeError,ValueError,OverflowError):
        return False


def usable_serving(food):
    return (usable_number(food.get("serving_amount"),100000) and food["serving_amount"]>0
            and isinstance(food.get("serving_description"),str) and bool(food["serving_description"].strip())
            and isinstance(food.get("serving_unit"),str) and bool(food["serving_unit"].strip()))


def complete(food):
    return bool(food and usable_serving(food)
                and all(usable_number(food.get(k)) for k in recipes.NUTRIENT_FIELDS))


def label_values(food):
    """All values are explicitly confirmed per this one package serving."""
    if request.form.get("label_checked")!="yes":
        abort(400,"Compare every nutrition value and serving with the actual package first.")
    serving=request.form.get("label_serving","").strip()
    if not serving or len(serving)>200:
        abort(400,"Enter the serving size from the package label.")
    # Accept common compact package-label strings (e.g. 30g).
    normalized=re.sub(r"^(\d+(?:\.\d+)?)(?=[a-zA-Z])",r"\1 ",serving)
    try:
        amount,unit=parse_serving_description(normalized)
    except ValueError:
        # Preserve an unchanged provider serving description such as
        # '1/4 cup (30 g)' and its original explicit numeric serving base.
        if serving!=food.get("serving_description"):
            abort(400,"Use a serving starting with a number, such as 1 bag (30 g) or 100 g.")
        amount,unit=food.get("serving_amount"),food.get("serving_unit")
    if type(amount) not in (int,float) or not isfinite(amount) or not 0<amount<=100000 or not isinstance(unit,str) or not unit.strip() or len(unit)>100:
        abort(400,"Enter a valid positive serving size and unit.")
    values={}
    for key in recipes.NUTRIENT_FIELDS:
        raw=request.form.get("label_"+key,"").strip()
        try:
            value=float(raw)
        except (TypeError,ValueError,OverflowError):
            abort(400,"Enter every nutrition value. Use zero only if the label says zero.")
        if not isfinite(value) or not 0<=value<=1000000:
            abort(400,"All nutrition values must be finite and between 0 and 1,000,000.")
        values[key]=value
    return {**food,**values,"serving_description":normalized,"serving_amount":amount,"serving_unit":unit,
            "verification_status":"verified","verification_source":"user_package_label"}


def register_picker_routes(app, *, writable, issue, consume, mutation_lock, choices_reader,
                           candidate_reader=None, detail_reader=None):
    network=Lock()
    last_search=0.

    def ensure():
        if not writable:
            abort(403)

    def provider(fn,*args,**kwargs):
        if not network.acquire(blocking=False):
            abort(429,"Another recipe lookup is running. Try again shortly.")
        try:
            return fn(*args,**kwargs)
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
        options,unavailable=(provider(candidate_reader,query,"auto") if candidate_reader
                             else provider(online_lookup.candidates,query,"auto",allow_incomplete=True))
        return {"candidates":[{"candidate":serialize(c),"name":c["name"],"brand":c["brand"],"kind":c["kind"],
                               "barcode":barcode,"action":issue(("recipe-ingredient-select",serialize(c),barcode))}
                              for c in options[:12]],"unavailable":bool(unavailable)}

    @app.post("/recipes/ingredients/select")
    def recipe_ingredient_select():
        ensure()
        candidate=parsed("candidate")
        barcode=request.form.get("barcode","")
        consume(("recipe-ingredient-select",serialize(candidate),barcode))
        food=(provider(detail_reader,candidate) if detail_reader else
              provider(online_lookup.detail,candidate,allow_incomplete=True))
        # Partial data with valid product identity can be completed; a
        # mismatched/unidentified product must never become a label draft.
        if not isinstance(food,dict) or not food.get("canonical_name") or not food.get("source_item_id") or not food.get("verification_source") or not food.get("verification_status") or "brand" not in food:
            abort(409,"No exact product could be verified. Try another result or enter the package label in Food Library.")
        needs_label=not complete(food)
        if food["verification_status"]!="verified" and candidate["provider"]!="off":
            abort(409,"This ingredient is not verified.")
        if food["verification_status"]=="verified" and not is_trusted_saved_food(food):
            abort(409,"This source cannot be used for recipe calculation.")
        if needs_label:
            # A missing serving basis invalidates all previous nutrient
            # amounts; otherwise keep only usable known numbers.
            serving_ok=usable_serving(food)
            food={**food,**{k:food.get(k) if serving_ok and usable_number(food.get(k)) else None
                             for k in recipes.NUTRIENT_FIELDS}}
        else:
            with mutation_lock:
                existing=match(food)
                if existing and existing[0] not in choices_reader():
                    abort(409,"This saved food needs verified complete nutrition in Food Library.")
        raw=serialize(food)
        return {"food":food,"food_json":raw,"barcode":barcode,"needs_label":needs_label,
                "action":issue(("recipe-ingredient-save",raw,barcode))}

    @app.post("/recipes/ingredients/save")
    def recipe_ingredient_save():
        ensure()
        food=parsed("food")
        barcode=request.form.get("barcode","")
        if request.form.get("confirmed")!="yes":
            abort(400,"Confirm the nutrition before adding it.")
        selected_favorites=selected_meal_favorites()
        needs_label=not complete(food)
        # Only allow edits to the explicit label fields; the original signed
        # provider payload and barcode must remain intact.
        if needs_label:
            if not food.get("canonical_name") or not food.get("source_item_id") or not food.get("verification_source") or not food.get("verification_status"):
                # Keep stale/forged original-payload rejection consistent.
                consume(("recipe-ingredient-save",serialize(food),barcode))
                abort(409,"No valid product to review.")
            values=label_values(food)
            if not complete(values):
                abort(400,"All nutrition fields must be present.")
        else:
            values=dict(food)
        # Consume only once validation succeeded for a partial-label draft,
        # so a missing field or typo can be corrected without searching again.
        consume(("recipe-ingredient-save",serialize(food),barcode))
        community=food["verification_status"]!="verified"
        if community and request.form.get("label_checked")!="yes":
            abort(400,"Compare every nutrition value and serving with the actual package first.")
        if not community and not is_trusted_saved_food(food):
            abort(409,"Unverified ingredient.")
        if community:
            values.update(verification_status="verified",verification_source="user_package_label")
        with mutation_lock:
            if needs_label:
                # Never overwrite an existing household food with different
                # nutrition or silently create a second provider record.
                existing=match(values)
                if not existing and any(r.get("source_item_id")==food["source_item_id"] and
                                        r.get("verification_source")==food["verification_source"]
                                        for r in finder.list_food_locations()):
                    abort(409,"This product is already saved. Review its existing nutrition in Food Library.")
            else:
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
            save_meal_favorites(fid, selected_favorites)
        return {"saved":card(selected)}
