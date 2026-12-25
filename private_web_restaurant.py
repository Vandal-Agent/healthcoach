"""Restaurant Coach: local suggestions and explicit, read-only menu analysis."""
from threading import BoundedSemaphore
from flask import abort, render_template, request
from food import finder, ledger, goals
from food.daily_coaching import calorie_range, nutrient_summary, DAILY_PROTEIN_GOAL_G
from food.openai_restaurant import clean_text, safe_url, number, NUTRIENT_LIMITS
from private_web_photo import sanitize_upload

def budget(day):
    try:
        entries=ledger.list_food_entries(entry_date=day)
        calories,missing_cal=nutrient_summary(entries,"calories")
        protein,missing_pro=nutrient_summary(entries,"protein_g")
    except Exception:
        entries=None
        calories=protein=0
        missing_cal=missing_pro=True
    try:
        _,high=calorie_range(goals.get_latest_weight_goal_calculation())
    except Exception:
        high=None
    return {"calories":calories if entries is not None else None,
        "protein":protein if entries is not None else None,
        "remaining":max(0,high-calories) if entries and not missing_cal and high is not None else None,
        "gap":max(0,DAILY_PROTEIN_GOAL_G-protein) if entries and not missing_pro else None,
        "incomplete":not entries or missing_cal or missing_pro,
        "target":high,"protein_goal":DAILY_PROTEIN_GOAL_G}

def label_fit(item, context):
    calories=item.get("calories")
    protein=item.get("protein_g")
    remaining=context["remaining"]
    gap=context["gap"]
    if calories is None or remaining is None:
        return "Calorie fit unknown"
    if remaining==0:
        return "Logged calories have reached the upper target"
    if calories>remaining:
        return "Above remaining logged calorie budget"
    if protein is None:
        return "Within logged calorie budget; protein unknown"
    if gap is not None and gap>0 and protein>=gap:
        return "Within logged calorie budget; covers remaining protein goal"
    return "Within logged calorie budget"

def rank(items,context):
    remaining=context["remaining"]
    gap=context["gap"]
    def key(item):
        calories=item.get("calories")
        protein=item.get("protein_g")
        fits=(item.get('verified',True) and remaining is not None and remaining>0
              and calories is not None and calories<=remaining)
        return (not fits, not item.get("verified",True), protein is None, -min(protein or 0,gap if gap and gap>0 else 130),
                calories if calories is not None else float("inf"),item["name"].casefold())
    return sorted(items,key=key)

def register_restaurant_routes(app,*,today,selected_day,meal_value,issue,consume,writable,
                               online_reader,photo_reader,cache_result):
    busy=BoundedSemaphore(1)
    def selection():
        return selected_day(request.values.get("day")),meal_value(request.values.get("meal","dinner"))
    def query_value():
        q=request.values.get("query","").strip()
        if len(q)>150 or len(q)==1:
            abort(400,"Enter a restaurant name between 2 and 150 characters.")
        return q
    def render(day,meal,query="",results=None,mode=None,restaurant_name=None,source_links=None):
        context=budget(day)
        records=[f for f in finder.list_food_locations() if f.get("restaurant")
            and f.get("verification_source") not in ("archived_user_food","consolidated_food_record")]
        restaurants=sorted({f["restaurant"] for f in records},key=str.casefold)
        saved=[]
        if query:
            for f in records:
                if query.casefold() not in f["restaurant"].casefold():
                    continue
                cal=number(f.get("calories"),5000)
                protein=number(f.get("protein_g"),500)
                if cal is None or not f.get("active_nutrition_version_id"):
                    continue
                item={"name":f["canonical_name"],"restaurant":f["restaurant"],"serving":f["serving_description"],
                      "calories":cal,"protein_g":protein,"source_url":safe_url(f.get("source_url")),
                      "verified":f.get("verification_status")=="verified",
                      "food_id":f["food_id"],"action":issue(("add",str(day),meal,f["food_id"],f["active_nutrition_version_id"])) if writable else None}
                item["fit"]=label_fit(item,context) if item["verified"] else "Estimated/unverified saved nutrition"
                saved.append(item)
        saved=rank(saved,context)
        if results is not None:
            results=rank(results,context)
            for item in results:
                item["fit"]=label_fit(item,context)
                item["log_id"]=cache_result(item,day,meal,restaurant_name or query,mode)
        return render_template("restaurant.html",day=day,meal=meal,query=query,restaurants=restaurants,
            saved=saved[:40],context=context,results=results,mode=mode,restaurant_name=restaurant_name,
            source_links=source_links or [],
            online_action=issue(("restaurant-online",str(day),meal)) if online_reader else None,
            photo_action=issue(("restaurant-photo",str(day),meal)) if photo_reader else None)
    @app.get("/restaurant")
    def restaurant():
        day,meal=selection()
        return render(day,meal,query=query_value())
    @app.post("/restaurant/online")
    def restaurant_online():
        if online_reader is None:
            abort(403,"Online restaurant search is not configured.")
        day,meal=selection()
        query=query_value()
        if not query:
            abort(400,"Enter the restaurant name; add city and state for a local restaurant.")
        if not busy.acquire(blocking=False):
            abort(429,"A restaurant lookup is already running. Please wait.")
        try:
            consume(("restaurant-online",str(day),meal))
            try:
                raw=online_reader(query)
                results=[]
                source_links=[{"url":safe_url(row.get("source_url")),"title":clean_text(row.get("source_title")) or "Menu source"}
                    for row in raw.get("sources",[])[:6] if safe_url(row.get("source_url"))]
                for row in raw.get("items",[])[:3]:
                    url=safe_url(row.get("source_url"))
                    name=clean_text(row.get("item_name"))
                    if url and name:
                        results.append({"name":name,**{k:number(row.get(k),limit) for k,limit in NUTRIENT_LIMITS.items()},
                            "details":clean_text(row.get("details"),400),
                            "source_url":url,"source_title":clean_text(row.get("source_title")) or "Menu source",
                            "additional_sources":[{"url":safe_url(link.get("source_url")),"title":clean_text(link.get("source_title")) or "Nutrition source"}
                                for link in row.get("additional_sources",[])[:3] if safe_url(link.get("source_url"))]})
            except Exception:
                abort(503,"Online menu lookup unavailable. Check your API credits or use saved foods. Nothing was logged.")
        finally:
            busy.release()
        return render(day,meal,query=query,results=results,mode="online",source_links=source_links)
    @app.post("/restaurant/photo")
    def restaurant_photo():
        if photo_reader is None:
            abort(403,"Menu photo analysis is not configured.")
        day,meal=selection()
        if not busy.acquire(blocking=False):
            abort(429,"A restaurant lookup is already running. Please wait.")
        try:
            consume(("restaurant-photo",str(day),meal))
            image,mime=sanitize_upload(request.files.get("photo"))
            try:
                raw=photo_reader(image,mime_type=mime)
                results=[]
                if raw.get("readable") is True:
                    for row in raw.get("candidates",[])[:3]:
                        name=clean_text(row.get("item_name"))
                        if name:
                            results.append({"name":name,"calories":number(row.get("printed_calories"),5000),
                                "protein_g":number(row.get("printed_protein_g"),500),
                                "details":clean_text(row.get("visible_details"),400),
                                "reason":clean_text(row.get("recommendation_reason"),300)})
                restaurant_name=clean_text(raw.get("restaurant_name"))
            except Exception:
                abort(503,"Menu photo analysis unavailable. Check your API credits or try again later. Nothing was logged.")
        finally:
            busy.release()
        return render(day,meal,results=results,mode="photo",restaurant_name=restaurant_name)
