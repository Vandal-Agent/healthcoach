"""Session-bound, review-first food lookup; only explicit requests reach providers."""
from collections import OrderedDict
from math import isfinite
from secrets import token_urlsafe
from threading import RLock, Lock
from time import monotonic
from flask import abort, redirect, render_template, request, session, url_for
from food import finder, ledger, library, online_lookup
from food.database import build_search_key
from private_web_nutrition import display_value
from private_web_barcode_scan import normalize_scanned_barcode
from private_web_save_favorites import selected_meal_favorites, save_meal_favorites

TTL=900
def match(food):
    try:
        key=build_search_key(canonical_name=food["canonical_name"],brand=food["brand"],serving_description=food["serving_description"])
    except ValueError:
        abort(409,"This product name cannot be saved reliably. Choose another item.")
    matches=[]
    for record in finder.list_food_locations():
        same_source=(record.get("source_item_id")==food["source_item_id"] and record.get("verification_source")==food["verification_source"])
        if same_source and build_search_key(canonical_name=record["canonical_name"],brand=record.get("brand"),restaurant=record.get("restaurant"),serving_description=record.get("serving_description"))!=key:
            abort(409,"This source product is already saved under a different name or serving. Use your saved food instead.")
        if build_search_key(canonical_name=record["canonical_name"],brand=record.get("brand"),restaurant=record.get("restaurant"),
                serving_description=record.get("serving_description"))==key:
            matches.append(record)
    if len(matches)>1: abort(409,"More than one matching saved record. Resolve in Food Library first.")
    if not matches: return None
    old=matches[0]
    active=library.get_active_nutrition(old["food_id"])
    if (old.get("verification_source")=="archived_user_food" or not active or
            any(active.get(k)!=food[k] for k in online_lookup.FIELDS) or
            active.get("serving_amount")!=food["serving_amount"] or active.get("serving_unit")!=food["serving_unit"] or
            active.get("source_item_id")!=food["source_item_id"] or active.get("verification_source")!=food["verification_source"]):
        abort(409,"A matching saved record has different nutrition or serving. Review that food in Food Library first; nothing was logged.")
    return old["food_id"],active["nutrition_version_id"]

def register_online_food_routes(app,*,writable,today,selected_day,meal_value,issue,consume,mutation_lock,sync_after,candidate_reader=None,detail_reader=None):
    candidate_reader=candidate_reader or online_lookup.candidates
    detail_reader=detail_reader or online_lookup.detail
    pending=OrderedDict()
    guard=RLock()
    network=Lock()
    last_request={}
    def forget(sid):
        with guard:
            for key in list(pending):
                if pending[key]["sid"]==sid: pending.pop(key,None)
            last_request.pop(sid,None)
    def store(state):
        with guard:
            while pending and (len(pending)>=96 or next(iter(pending.values()))["expires"]<monotonic()):
                pending.popitem(last=False)
            key=token_urlsafe(24)
            pending[key]={**state,"sid":session["sid"],"expires":monotonic()+TTL}
            return key
    def take(stage):
        key=request.form.get("key","")
        with guard:
            state=pending.get(key)
            if not state or state["stage"]!=stage or state["sid"]!=session["sid"] or state["expires"]<monotonic():
                abort(409,"This result expired or was already used. Search again.")
            consume(("online-food-"+stage,key))
            pending.pop(key,None)
        return state
    def provider(fn,*args):
        if not network.acquire(blocking=False): abort(429,"Another food lookup is running. Wait and try again.")
        try:
            return fn(*args)
        except Exception:
            abort(503,"The nutrition provider is unavailable. Try again later or enter a package label.")
        finally:
            network.release()
    def ensure():
        if not writable: abort(403)
    @app.get("/online-food")
    def online_food():
        ensure()
        day=selected_day(request.args.get("day"))
        meal=meal_value(request.args.get("meal","breakfast"))
        return render_template("online_food.html",day=day,meal=meal,query=request.args.get("query","")[:150],
            action=issue(("online-food-search",str(day))),current=today())
    @app.get("/scan-barcode")
    def scan_barcode():
        ensure()
        day=selected_day(request.args.get("day"))
        meal=meal_value(request.args.get("meal","breakfast"))
        return render_template("scan_barcode.html",day=day,meal=meal,
            action=issue(("online-food-search",str(day))))

    @app.post("/online-food/search")
    def online_food_search():
        ensure()
        if not request.form.get("day"): abort(400,"Choose the date to log.")
        day=selected_day(request.form.get("day"))
        meal=meal_value(request.form.get("meal"))
        query=request.form.get("query","").strip()
        mode=request.form.get("provider","auto")
        if mode not in ("auto","usda","off"): abort(400,"Choose a food provider.")
        if not 2<=len(query)<=150: abort(400,"Enter a food name or product barcode.")
        barcode_format=request.form.get("barcode_format")
        if barcode_format is not None:
            try:
                query=normalize_scanned_barcode(query,barcode_format)
            except ValueError:
                abort(400,"Check the barcode digits and format. No lookup was made.")
        consume(("online-food-search",str(day)))
        with guard:
            now=monotonic()
            # Provider rate limit, independent of user session or browser tabs.
            if now-last_request.get("global",0)<6: abort(429,"Wait six seconds between searches.")
            last_request["global"]=now
        choices,unavailable=provider(candidate_reader,query,mode)
        cards=[]
        for choice in choices:
            key=store(dict(stage="choice",day=str(day),meal=meal,candidate=choice))
            cards.append(dict(choice=choice,key=key,action=issue(("online-food-choice",key))))
        return render_template("online_food_results.html",day=day,meal=meal,query=query,cards=cards,unavailable=unavailable)
    @app.post("/online-food/select")
    def online_food_select():
        ensure()
        state=take("choice")
        food=provider(detail_reader,state["candidate"])
        if food is None: abort(409,"No exact usable serving and calories for this result. Try another item or a package label.")
        with mutation_lock: existing=match(food)
        key=store({**state,"stage":"review","food":food,"existing":existing})
        return render_template("online_food_select.html",state=state,food=food,key=key,action=issue(("online-food-review",key)),fields=online_lookup.FIELDS, show=display_value)
    @app.post("/online-food/review")
    def online_food_review():
        ensure()
        try:
            q=float(request.form.get("quantity",""))
        except ValueError: abort(400,"Enter a positive serving quantity.")
        if not isfinite(q) or not 0.000001<=q<=100: abort(400,"Enter between 0 and 100 servings.")
        state=take("review")
        food=state["food"]
        with mutation_lock:
            if match(food)!=state["existing"]: abort(409,"Saved food changed. Search again.")
        state={**state,"stage":"confirm","quantity":q}
        key=store(state)
        return render_template("online_food_review.html",state=state,key=key,action=issue(("online-food-confirm",key)),
            totals={k:ledger.scale_value(food[k],q) for k in online_lookup.FIELDS}, show=display_value)
    @app.post("/online-food/confirm")
    def online_food_confirm():
        ensure()
        if request.form.get("confirmed")!="yes": abort(400,"Confirm the reviewed entry.")
        selected_favorites = selected_meal_favorites()
        state=take("confirm")
        food=state["food"]
        if food["verification_status"]!="verified" and request.form.get("label_checked")!="yes":
            abort(400,"Compare this community product with its label before logging.")
        day=selected_day(state["day"])
        with mutation_lock:
            if match(food)!=state["existing"]: abort(409,"Saved food changed. Search again.")
            try:
                if state["existing"]:
                    fid,vid=state["existing"]
                else:
                    result=library.add_food_with_nutrition(**food)
                    if not result["created"]: raise ValueError
                    fid=result["food"]["food_id"];vid=result["nutrition"]["nutrition_version_id"]
                ledger.add_food_entry(entry_date=day,meal_category=state["meal"],food_id=fid,
                    nutrition_version_id=vid,quantity=state["quantity"],logging_source="manual",
                    original_text="Confirmed online nutrition · "+food["source_url"],user_confirmed=True)
            except Exception: abort(503,"Could not finish logging. Check your food diary and Food Library before retrying; a nutrition record may have been saved.")
            sync_after(day)
            save_meal_favorites(fid, selected_favorites)
        return redirect(url_for("home",day=day),code=303)
    return forget
