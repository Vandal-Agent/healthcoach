"""One-use, session-bound restaurant result reviews and exact ledger snapshots."""
from collections import OrderedDict
from datetime import timedelta
from math import isfinite
from secrets import token_urlsafe
from threading import RLock
from time import monotonic

from flask import abort, redirect, render_template, request, session, url_for
from food import finder, ledger, library
from food.database import build_search_key, normalize_key_part
from food.openai_restaurant import clean_text, safe_url, number, NUTRIENT_LIMITS

SERVING="1 listed menu serving"
TTL=900

def existing_food(name, restaurant):
    key=build_search_key(canonical_name=name,restaurant=restaurant,serving_description=SERVING)
    for record in finder.list_food_locations():
        if build_search_key(canonical_name=record["canonical_name"],restaurant=record.get("restaurant"),
                brand=record.get("brand"),serving_description=record.get("serving_description"))==key:
            return record
    return None

def fingerprint(food):
    if not food:
        return None
    return (food["food_id"],food["active_nutrition_version_id"],food["canonical_name"],food["restaurant"],
            food["serving_description"],food["verification_source"])

def save_snapshot(state, existing):
    """Create/reuse only the exact listed-serving record; never activate revised values."""
    item=state["item"]
    source="restaurant_web_lookup" if state["mode"]=="online" else "restaurant_menu_photo"
    url=item.get("source_url")
    nutrients={k:item.get(k) for k in NUTRIENT_LIMITS}
    if existing is None:
        result=library.add_food_with_nutrition(canonical_name=item["name"],restaurant=state["restaurant"],
            serving_description=SERVING,serving_amount=1,serving_unit="menu serving",food_type="meal",
            verification_status="unverified",verification_source=source,source_url=url,**nutrients)
        if not result["created"]:
            raise ValueError("A colliding food record already exists")
        return result["food"]["food_id"],result["nutrition"]["nutrition_version_id"]
    food_id=existing["food_id"]
    active=library.get_active_nutrition(food_id)
    if (active and active["verification_source"]==source and active.get("source_url")==url
        and all(active.get(k)==v for k,v in nutrients.items())):
        return food_id,active["nutrition_version_id"]
    version=library.add_user_nutrition_version(food_id=food_id,activate=False,
        verification_status="unverified",verification_source=source,source_url=url,**nutrients)
    return food_id,version["nutrition_version_id"]

def register_restaurant_log_routes(app,*,writable,today,selected_day,meal_value,issue,consume,
                                   mutation_lock,sync_after,session_active):
    pending=OrderedDict()
    lock=RLock()

    def forget(sid):
        with lock:
            for key in [key for key,value in pending.items() if value["sid"]==sid]:
                pending.pop(key,None)

    def cache_result(item,day,meal,restaurant,mode):
        if not writable or mode not in ("online","photo") or not session_active(session["sid"]):
            return None
        name=clean_text(item.get("name"))
        nutrition={k:number(item.get(k),limit) for k,limit in NUTRIENT_LIMITS.items()}
        url=safe_url(item.get("source_url"))
        if not normalize_key_part(name) or nutrition["calories"] is None or (mode=="online" and not url):
            return None
        key=token_urlsafe(24)
        state={"sid":session["sid"],"stage":"choose","expires":monotonic()+TTL,
               "item":{"name":name,"details":clean_text(item.get("details"),400),
                   "source_url":url,"source_title":clean_text(item.get("source_title")) or "Menu source",**nutrition},
               "day":str(day),"meal":meal,"restaurant":clean_text(restaurant,150),"mode":mode}
        with lock:
            while pending and (len(pending)>=128 or next(iter(pending.values()))["expires"]<monotonic()):
                pending.popitem(last=False)
            pending[key]=state
        return key

    def current(key,stage):
        with lock:
            state=pending.get(key)
            if (not state or state["sid"]!=session["sid"] or state["expires"]<monotonic()
                or state["stage"]!=stage):
                abort(409,"This restaurant result expired or was already submitted. Search again or use saved foods.")
            return state

    @app.route("/restaurant/log/<key>",methods=["GET","POST"])
    def restaurant_log(key):
        if not writable:
            abort(403)
        state=current(key,"choose")
        if request.method=="GET":
            return render_template("restaurant_log.html",key=key,state=state,current=today(),
                yesterday=today()-timedelta(days=1),action=issue(("restaurant-log-review",key)))
        if not request.form.get("day"):
            abort(400,"Choose the date to log.")
        day=selected_day(request.form.get("day"))
        meal=meal_value(request.form.get("meal"))
        restaurant=request.form.get("restaurant","").strip()
        if len(restaurant)>150 or not normalize_key_part(restaurant):
            abort(400,"Enter the restaurant name.")
        try:
            quantity=float(request.form.get("quantity",""))
            if not isfinite(quantity) or not 0<quantity<=100:
                raise ValueError
        except ValueError:
            abort(400,"Enter a valid number of menu servings.")
        with mutation_lock:
            matched=existing_food(state["item"]["name"],restaurant)
            if matched and matched["verification_source"]=="archived_user_food":
                abort(409,"A matching food is archived. Use Food Library to resolve it first.")
            # Existing restaurant casing is preserved.
            if matched:
                restaurant=matched["restaurant"]
            with lock:
                if current(key,"choose") is not state:
                    abort(409,"This result changed. Search again.")
                consume(("restaurant-log-review",key))
                state={**state,"stage":"confirm","restaurant":restaurant,
                    "day":str(day),"meal":meal,"quantity":quantity,"fingerprint":fingerprint(matched)}
                pending[key]=state
        totals={k:ledger.scale_value(state["item"][k],quantity) for k in NUTRIENT_LIMITS}
        return render_template("restaurant_log_confirm.html",key=key,state=state,totals=totals,
            action=issue(("restaurant-log-confirm",key)))

    @app.post("/restaurant/log/<key>/confirm")
    def restaurant_log_confirm(key):
        if not writable:
            abort(403)
        state=current(key,"confirm")
        if request.form.get("confirmed")!="yes":
            abort(400,"Confirm the restaurant meal before logging.")
        day=selected_day(state["day"])
        with mutation_lock:
            matched=existing_food(state["item"]["name"],state["restaurant"])
            if fingerprint(matched)!=state["fingerprint"]:
                abort(409,"A matched food changed. Search again before logging.")
            with lock:
                if current(key,"confirm") is not state:
                    abort(409,"This result changed. Search again.")
                consume(("restaurant-log-confirm",key))
                pending.pop(key,None)
            try:
                food_id,version_id=save_snapshot(state,matched)
                source_note="AI-assisted restaurant "+("lookup" if state["mode"]=="online" else "menu photo")
                original=" · ".join(part for part in (source_note,state["item"].get("details"),state["item"].get("source_url")) if part)
                ledger.add_food_entry(entry_date=day,meal_category=state["meal"],food_id=food_id,
                    nutrition_version_id=version_id,quantity=state["quantity"],logging_source="manual",
                    original_text=original,user_confirmed=True)
                sync_after(day)
            except Exception:
                abort(503,"Could not finish logging. Check your food log before trying again.")
        return redirect(url_for("home",day=day),code=303)

    return cache_result,forget
