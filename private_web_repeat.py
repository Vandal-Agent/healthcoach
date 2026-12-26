"""Private web repeat meals and conservative typed local food logging."""
from datetime import date, timedelta
from difflib import SequenceMatcher
from hashlib import sha256
from json import dumps
from math import isfinite
import re

from flask import abort, flash, redirect, render_template, request, url_for
from food import finder, ledger, library, pantry
from food.daily_coaching import nutrient_summary
from food.recipes import ingredient_serving_multiplier
from food.resolver import normalized_food_tokens

MEAL_ORDER = ("before breakfast", "breakfast", "school snack", "lunch",
              "afternoon snack", "dinner", "dessert")
MAX_SOURCE_AGE = 30
MEAL_PATTERN = r"before breakfast|school snack|morning snack|afternoon snack|breakfast|lunch|dinner|dessert|snack"
NUMBER_PATTERN = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|\.\d+)"
UNIT_PATTERN = r"servings?|grams?|g|ounces?|oz"


def stamp(value):
    return sha256(dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),default=str).encode("utf-8")).hexdigest()


def readable_food(food):
    return bool(food and food.get("verification_source")!="archived_user_food"
                and food.get("active_nutrition_version_id")
                and isinstance(food.get("calories"),(float,int))
                and isfinite(food["calories"]) and food["calories"]>=0)


def food_stamp(food):
    # Nutrition version is immutable, but a renamed food or changed serving
    # label must also invalidate a pending review.
    return (food["food_id"],food["active_nutrition_version_id"],food["canonical_name"],
            food.get("brand"),food.get("restaurant"),food.get("serving_description"),food.get("verification_source"))


def parse_typed_query(query, day, meal, today):
    """Strip only recognized sentence framing and explicit amounts.

    Never infer a quantity from an article or count of ambiguous items.
    Never silently override the selected meal or day from a sentence.
    """
    text=" ".join(str(query or "").strip().split()).strip().rstrip(".!?")
    if not 2<=len(text)<=150:
        abort(400,"Enter one food name or short sentence (2–150 characters).")
    # A simple one-food phrase can mention the meal/date before or after it.
    # Repeatedly strip recognized edge phrases, checking each against the form.
    for _ in range(8):
        previous=text
        match=re.match(rf"^for\s+({MEAL_PATTERN})\b[ ,:]*",text,re.I)
        suffix=re.search(rf"\s+for\s+({MEAL_PATTERN})$",text,re.I)
        if match or suffix:
            m=match or suffix
            named_meal=ledger.normalize_meal_category(m.group(1))
            if named_meal!=meal:
                abort(400,"The meal in your sentence differs from the selected meal. Choose the correct meal and try again.")
            text=text[m.end():] if match else text[:m.start()]
        match=re.match(r"^(today|yesterday)\b[ ,:]*",text,re.I)
        suffix=re.search(r"\s+(today|yesterday)$",text,re.I)
        if match or suffix:
            m=match or suffix
            named_day=today if m.group(1).lower()=="today" else today-timedelta(days=1)
            if named_day!=day:
                abort(400,"The date in your sentence differs from the selected day. Choose the correct day and try again.")
            text=text[m.end():] if match else text[:m.start()]
        text=re.sub(r"^i\s+(?:had|ate|drank)\s+","",text,flags=re.I).strip().rstrip(" ,.")
        if previous==text:
            break
    # Only recognize explicitly stated quantities in units the backend safely
    # converts. A bare "2 apples" still needs a confirmed serving amount.
    normalized=re.sub(r"^half\s+(?:a\s+)?servings?\b","0.5 serving",text,flags=re.I)
    normalized=re.sub(r"^½\s+servings?\b","0.5 serving",normalized,flags=re.I)
    match=re.match(rf"^({NUMBER_PATTERN})\s*({UNIT_PATTERN})\s+(?:of\s+)?(.+)$",normalized,re.I)
    bare=None
    amount=None
    if match:
        number=match.group(1)
        if number.startswith("."):
            number="0"+number
        amount=f"{number} {match.group(2).lower()}"
        text=match.group(3)
    else:
        numbered=re.match(rf"^({NUMBER_PATTERN})\s+(.+)$",text)
        if numbered:
            bare=numbered.group(1)
            text=numbered.group(2)
    text=re.sub(r"^(?:a|an|the)\s+","",text,flags=re.I).strip(" .!?")
    if len(text)<2 or not any(c.isalpha() for c in text):
        abort(400,"Enter a food name, such as turkey sandwich or 1 serving of pretzels.")
    # The lookup treats all remaining terms as the food name. Unknown
    # phrasing, ingredients, and multiple foods aren't interpreted or ignored.
    return text,amount,bare


def name_tokens(s):
    return normalized_food_tokens(str(s or ""))


def close_term(term,candidate):
    return term==candidate or (min(len(term),len(candidate))>=4
            and SequenceMatcher(None,term,candidate).ratio()>=0.82)


def local_matches(name):
    """Search full local names/aliases, with conservative close Pantry variants."""
    terms=name_tokens(name)
    if not terms:
        return [],[]
    all_food={f["food_id"]:f for f in finder.list_food_locations() if readable_food(f)}
    ranked={}
    labels={}
    missing=[]
    pantry_items=pantry.list_pantry_items()
    pantry_by_food={}
    for item in pantry_items:
        pid=item.get("food_id")
        if pid in all_food:
            pantry_by_food.setdefault(pid,[]).append(str(item["display_name"]))
        names=[item.get("display_name"),item.get("canonical_name")]
        grouped=[name_tokens(n) for n in names if n]
        combined=name_tokens(" ".join(str(item.get(k) or "") for k in ("display_name","canonical_name","brand")))
        grouped.append(combined)
        exact=any(terms==tokens for tokens in grouped)
        literal=any(terms<=tokens for tokens in grouped)
        # Typo suggestion is limited to one short food-name phrase and only
        # when every requested term closely matches a Pantry name token.
        fuzzy=(len(terms)<=5 and not any(t.isdigit() for t in terms)
               and all(any(close_term(t,c) for c in combined) for t in terms))
        if not (exact or literal or fuzzy):
            continue
        if pid not in all_food:
            missing.append((0 if exact else 1 if literal else 2,str(item["display_name"])))
            continue
        rank=(1 if exact else 2 if literal else 4,len(combined-terms),
              *finder.history_rank(all_food[pid]),str(item["display_name"]).casefold(),pid)
        if pid not in ranked or rank<ranked[pid]:
            ranked[pid]=rank
            if exact:
                labels[pid]="Exact Pantry name"
    for fid,food in all_food.items():
        name_options=[str(food.get("canonical_name") or ""),*str(food.get("aliases") or "").split(" | ")]
        combined=" ".join(str(food.get(k) or "") for k in ("canonical_name","brand","restaurant"))
        candidates=[name_tokens(n) for n in [*name_options,combined] if n.strip()]
        if not any(terms<=tokens for tokens in candidates):
            continue
        exact_name=terms==name_tokens(food["canonical_name"])
        exact_alias=any(terms==name_tokens(a) for a in name_options[1:] if a.strip())
        exact=exact_name or exact_alias
        size=min(len(tokens-terms) for tokens in candidates if terms<=tokens)
        rank=(0 if exact else 1 if size==0 else 3,size,*finder.history_rank(food),
              str(food["canonical_name"]).casefold(),fid)
        if exact_name or exact_alias:
            labels[fid]="Exact saved name" if exact_name else "Exact shorthand"
        elif size==0:
            labels.setdefault(fid,"Exact food name and brand")
        if fid not in ranked or rank<ranked[fid]:
            ranked[fid]=rank
    results=[]
    for fid,rank in sorted(ranked.items(),key=lambda x:x[1])[:12]:
        results.append({"food":all_food[fid],"pantry_names":pantry_by_food.get(fid,[]),"close":rank[0]==4,
                        "match_label":labels.get(fid),
                        "exact":rank[0]<=1})
    return results,[n for _,n in sorted(missing)[:5]]


def suggested_servings(food, amount):
    if amount is None:
        return None
    # The same deterministic conversion used for Recipe Builder permits
    # servings and verified weight conversions; no density assumptions.
    current=library.get_active_nutrition(int(food["food_id"]))
    if not current or current["nutrition_version_id"]!=food["active_nutrition_version_id"]:
        return None
    try:
        q=ingredient_serving_multiplier(amount_description=amount,
            serving_amount=float(current["serving_amount"]),serving_unit=str(current["serving_unit"]),
            serving_description=food.get("serving_description"))
        if isfinite(q) and 0<q<=100:
            return format(q,".10g")
    except (ValueError,TypeError,OverflowError,KeyError):
        pass
    return None


def register_repeat_routes(app, *, writable, today, selected_day, meal_value, issue, consume,
                           mutation_lock, sync_after):
    """Reuse the parent app's authentication, CSRF, mutation lock and actions."""
    from private_web_food_search import register_food_search_routes
    register_food_search_routes(app,writable=writable,selected_day=selected_day,meal_value=meal_value,
        issue=issue,consume=consume,mutation_lock=mutation_lock,readable_food=readable_food,
        food_stamp=food_stamp,parse_typed_query=parse_typed_query,today=today)

    def check_writable():
        if not writable:
            abort(403,"Food logging is not configured.")

    def target_day(value, required=False):
        if required and not value:
            abort(400,"Choose the day to log.")
        return selected_day(value)

    def source_date(target,value,required=False):
        if target <= date(1900,1,1):
            abort(400,"No earlier diary date is available to copy.")
        if not value:
            if required:
                abort(400,"Choose the source day.")
            return target-timedelta(days=1)
        try:
            source=date.fromisoformat(value)
        except (TypeError,ValueError):
            abort(400,"Choose a valid earlier date.")
        if not max(date(1900,1,1),target-timedelta(days=MAX_SOURCE_AGE))<=source<target or source>=today():
            abort(400,"Choose a completed day within the previous 30 days and before the target day.")
        return source

    def ordered(entries):
        return sorted(entries,key=lambda e:(MEAL_ORDER.index(e["meal_category"]) if e["meal_category"] in MEAL_ORDER else len(MEAL_ORDER),e["food_entry_id"]))

    def copy_rows(source,target,scope=None):
        all_source=ordered(ledger.list_food_entries(entry_date=source))
        all_target=ordered(ledger.list_food_entries(entry_date=target))
        if scope is not None and scope!="all":
            chosen=[e for e in all_source if e["meal_category"]==scope]
        else:
            chosen=all_source
        meals={e["meal_category"] for e in chosen}
        occupied={e["meal_category"] for e in all_target} & meals
        return all_source,all_target,chosen,occupied

    def copy_context():
        day=target_day(request.form.get("day"),required=True)
        source=source_date(day,request.form.get("source"),required=True)
        scope=request.form.get("scope")
        if scope!="all":
            scope=meal_value(scope)
        return day,source,scope

    def copy_menu_stamp(day,source,all_source,all_target):
        return ("repeat-menu",str(day),str(source),stamp(all_source),stamp(all_target))

    def copy_confirm_stamp(day,source,scope,chosen):
        return ("repeat-confirm",str(day),str(source),scope,stamp(chosen))

    def require_copyable(chosen,occupied):
        if not chosen:
            abort(409,"There are no recorded foods for that source meal or day.")
        if occupied:
            abort(409,"Food is already recorded for a matching target meal. Nothing was copied. Choose an empty meal.")

    @app.get("/repeat")
    def repeat_log():
        check_writable()
        with mutation_lock:
            day=target_day(request.args.get("day"))
            source=source_date(day,request.args.get("source"))
            preferred=request.args.get("meal","all")
            if preferred!="all":
                preferred=meal_value(preferred)
            all_source,all_target,_,_=copy_rows(source,day)
            occupied={r["meal_category"] for r in all_target}
            available=[m for m in MEAL_ORDER if any(r["meal_category"]==m for r in all_source)]
            action=issue(copy_menu_stamp(day,source,all_source,all_target))
        return render_template("repeat_log.html",day=day,source=source,source_min=max(date(1900,1,1),day-timedelta(days=MAX_SOURCE_AGE)),
            source_max=day-timedelta(days=1),entries=all_source,available=available,occupied=occupied,
            preferred=preferred,action=action)

    @app.post("/repeat/review")
    def repeat_review():
        check_writable()
        with mutation_lock:
            day,source,scope=copy_context()
            all_source,all_target,chosen,occupied=copy_rows(source,day,scope)
            require_copyable(chosen,occupied)
            consume(copy_menu_stamp(day,source,all_source,all_target))
            token=issue(copy_confirm_stamp(day,source,scope,chosen))
            calories,cal_missing=nutrient_summary(chosen,"calories")
            protein,protein_missing=nutrient_summary(chosen,"protein_g")
        return render_template("repeat_review.html",day=day,source=source,scope=scope,entries=chosen,
            calories=calories,protein=protein,incomplete=cal_missing or protein_missing,action=token)

    @app.post("/repeat/confirm")
    def repeat_confirm():
        check_writable()
        with mutation_lock:
            day,source,scope=copy_context()
            _,_,chosen,occupied=copy_rows(source,day,scope)
            require_copyable(chosen,occupied)
            consume(copy_confirm_stamp(day,source,scope,chosen))
            try:
                ledger.copy_food_entries_to_date(source_date=source,target_date=day,
                    meal_category=None if scope=="all" else scope,logging_source="manual")
            except ValueError:
                abort(409,"Those food entries changed or the target meal was filled. Nothing was copied.")
            except Exception:
                abort(503,"Could not verify the copy. Check the day report before trying again.")
            sync_after(day)
        flash(f"Copied {len(chosen)} food entries using their original recorded nutrition.","success")
        return redirect(url_for("home",day=day),code=303)

    def typed_context():
        day=target_day(request.form.get("day"),required=True)
        meal=meal_value(request.form.get("meal"))
        return day,meal

    @app.route("/typed-food",methods=["GET","POST"])
    def typed_food():
        check_writable()
        if request.method=="GET":
            day=target_day(request.args.get("day"))
            meal=meal_value(request.args.get("meal","breakfast"))
            with mutation_lock:
                active={f["food_id"]:f for f in finder.list_food_locations() if readable_food(f)}
                recent=[active[fid] for fid in ledger.recent_food_ids(entry_date=day,meal_category=meal) if fid in active][:8]
                cards=[{"food":f,"quantity":None,"pantry_names":[],"match_label":"Recently logged",
                        "action":issue(("typed-choice",str(day),meal,food_stamp(f)))} for f in recent]
            return render_template("typed_food.html",day=day,meal=meal,query=str(request.args.get("query",""))[:150],cards=cards,missing=[],
                searched=False,current=today(),yesterday=today()-timedelta(days=1))
        day,meal=typed_context()
        query=request.form.get("query","")
        name,amount,bare=parse_typed_query(query,day,meal,today())
        with mutation_lock:
            matches,missing=local_matches(name)
            cards=[]
            for match in matches:
                food=match["food"]
                quantity=suggested_servings(food,amount)
                cards.append({**match,"quantity":quantity,
                    "action":issue(("typed-choice",str(day),meal,food_stamp(food)))})
        return render_template("typed_food.html",day=day,meal=meal,query=query,cards=cards,missing=missing,
            amount=amount,bare=bare,searched=True,current=today(),yesterday=today()-timedelta(days=1),
            search_name=name, ambiguous=sum(bool(card.get("exact")) for card in cards)>1)

    def typed_food_and_amount():
        try:
            food_id=int(request.form.get("food_id",""))
            quantity=float(request.form.get("quantity",""))
        except (ValueError,TypeError,OverflowError):
            abort(400,"Choose a saved food and enter the number of servings.")
        if not isfinite(quantity) or not 0.000001<=quantity<=100:
            abort(400,"Enter a positive serving amount no greater than 100.")
        food=finder.get_food_location(food_id)
        if not readable_food(food):
            abort(409,"That saved food no longer has usable nutrition. Search again.")
        return food,quantity

    @app.post("/typed-food/review")
    def typed_food_review():
        check_writable()
        with mutation_lock:
            day,meal=typed_context()
            food,quantity=typed_food_and_amount()
            consume(("typed-choice",str(day),meal,food_stamp(food)))
            action=issue(("typed-confirm",str(day),meal,food_stamp(food),quantity))
        return render_template("typed_food_review.html",food=food,quantity=quantity,day=day,meal=meal,action=action,
            calories=ledger.scale_value(food["calories"],quantity),protein=ledger.scale_value(food.get("protein_g"),quantity))

    @app.post("/typed-food/confirm")
    def typed_food_confirm():
        check_writable()
        with mutation_lock:
            day,meal=typed_context()
            food,quantity=typed_food_and_amount()
            consume(("typed-confirm",str(day),meal,food_stamp(food),quantity))
            ledger.add_food_entry(entry_date=day,meal_category=meal,food_id=food["food_id"],
                quantity=quantity,nutrition_version_id=food["active_nutrition_version_id"],logging_source="manual",
                original_text="Confirmed typed web food",user_confirmed=True)
            sync_after(day)
        return redirect(url_for("home",day=day),code=303)
