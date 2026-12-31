"""Private, bounded food-photo review and confirmed logging routes."""
from collections import OrderedDict
from datetime import timedelta
from io import BytesIO
from math import isfinite, isclose
from secrets import token_urlsafe
from threading import BoundedSemaphore, RLock
from time import monotonic
import warnings

from flask import Request, abort, flash, redirect, render_template, request, session, url_for
from PIL import Image, ImageOps, UnidentifiedImageError

from food import ledger, library, pantry
from food.label_preview_actions import NUTRIENTS, save_confirmed_label_food
from private_web_save_favorites import selected_meal_favorites, save_meal_favorites

MAX_UPLOAD_BYTES = 6 * 1024 * 1024
MAX_PHOTO_BODY = MAX_UPLOAD_BYTES + 16 * 1024
MAX_PIXELS = 16_000_000
MAX_SIDE = 1600
TTL = 900
IMAGE_FORMATS = {"JPEG", "PNG", "WEBP"}


class MemoryUploadRequest(Request):
    """Prevent Werkzeug from spilling even a large uploaded photo into a file."""
    def _get_file_stream(self, total_content_length, content_type, filename=None, content_length=None):
        return BytesIO()


def sanitize_upload(file):
    """Decode a single still image, bound pixel count, normalize orientation, remove metadata."""
    if not file:
        abort(400, "Choose a photo first.")
    try:
        data = file.stream.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            abort(413, "The photo is too large. Choose a photo smaller than 6 MB.")
        if not data:
            abort(400, "Choose a nonempty photo.")
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(data)) as image:
                if (image.format not in IMAGE_FORMATS or
                    image.width * image.height > MAX_PIXELS or
                    getattr(image, "n_frames", 1) != 1):
                    abort(400, "Use one JPG, PNG or WebP photo under 16 megapixels.")
                # JPEG can decode to a reduced-size buffer instead of allocating
                # every original pixel. Rotating before final resize honors EXIF.
                image.draft("RGB", (MAX_SIDE, MAX_SIDE))
                image.load()
                normalized = ImageOps.exif_transpose(image)
                normalized.thumbnail((MAX_SIDE, MAX_SIDE), Image.Resampling.LANCZOS)
                rgb = normalized.convert("RGB")
                rgb.info.clear()
                output = BytesIO()
                rgb.save(output, format="JPEG", quality=90)
                return output.getvalue(), "image/jpeg"
    except (OSError, ValueError, SyntaxError, UnidentifiedImageError,
            Image.DecompressionBombError, Image.DecompressionBombWarning):
        abort(400, "Couldn't read that image. Choose a JPG, PNG or WebP photo (not HEIC).")


def text_value(value, limit=120):
    return " ".join(str(value or "").split())[:limit]


def nutrient_values(source):
    if not isinstance(source, dict):
        raise ValueError("Invalid nutrition")
    result = {}
    for field in NUTRIENTS:
        value = source.get(field)
        if value is None:
            result[field] = None
        elif isinstance(value, bool):
            raise ValueError("Invalid nutrition")
        else:
            value = float(value)
            if not isfinite(value) or value < 0 or value > 1_000_000:
                raise ValueError("Invalid nutrition")
            result[field] = value
    if result["calories"] is None:
        raise ValueError("Calories absent")
    return result


def clean_recognition(reading, barcode_lookup):
    """Keep only reviewed, bounded values, never provider text or image bytes."""
    if not isinstance(reading, dict):
        raise ValueError("Unrecognized photo")
    kind, result = reading.get("kind"), reading.get("result")
    if not isinstance(result, dict) or result.get("readable") is not True:
        raise ValueError("Unrecognized photo")
    if kind == "label":
        serving = text_value(result.get("serving_description"), 200)
        unit = text_value(result.get("serving_unit"), 24)
        amount = float(result["serving_amount"])
        if not serving or not unit or not isfinite(amount) or not 0 < amount <= 100_000:
            raise ValueError("Invalid serving")
        nutrition = nutrient_values(result)
        fiber_bound = result.get("fiber_less_than_g")
        if fiber_bound is not None:
            fiber_bound = float(fiber_bound)
            if not isfinite(fiber_bound) or not 0 < fiber_bound <= 1_000 or nutrition["fiber_g"] is not None:
                raise ValueError("Invalid fiber data")
        if any(v is None for k,v in nutrition.items() if k != "fiber_g") or (nutrition["fiber_g"] is None and fiber_bound is None):
            raise ValueError("Incomplete label")
        return {"kind":kind,"name":text_value(result.get("product_name")),
                "serving":serving,"nutrition":nutrition,"label":{
                    **nutrition,"readable":True,"brand":text_value(result.get("brand")) or None,
                    "serving_description":serving,"serving_amount":amount,"serving_unit":unit,
                    "fiber_less_than_g":fiber_bound}}
    if kind == "meal":
        from food.menu_photo_advisor import midpoint_food_photo_nutrition
        ranges = []
        for name, low_key, high_key in (("Calories","calories_low","calories_high"),
                ("Protein (g)","protein_low","protein_high"),("Carbs (g)","carbohydrates_low","carbohydrates_high"),
                ("Fat (g)","fat_low","fat_high")):
            low,high = float(result[low_key]),float(result[high_key])
            if not (isfinite(low) and isfinite(high) and 0 <= low <= high <= 100_000):
                raise ValueError("Invalid estimate")
            ranges.append((name,low,high))
        name = text_value(result.get("dish_name"))
        components = [text_value(v,150) for v in result.get("visible_components",[])[:12] if text_value(v,150)]
        if not components:
            raise ValueError("No visible food")
        notes = [text_value(v,200) for key in ("portion_assumptions","uncertainty_notes")
                 for v in result.get(key,[])[:8]]
        nutrition = nutrient_values(midpoint_food_photo_nutrition(result))
        return {"kind":kind,"name":name or ", ".join(components)[:120],"serving":"Entire photographed portion",
                "nutrition":nutrition,"ranges":ranges,"components":components,"notes":notes}
    if kind == "barcode":
        from food.usda_provider import normalize_barcode
        barcode=normalize_barcode(result.get("barcode"))
        if barcode_lookup is None:
            raise ValueError("Barcode lookup unavailable")
        product=barcode_lookup(barcode)
        if not product.get("found"):
            return {"kind":"unmatched","barcode":barcode}
        food=product["food"]
        name=text_value(food.get("canonical_name"))
        serving=text_value(food.get("serving_description"),200)
        unit=text_value(food.get("serving_unit"),24)
        amount=float(food["serving_amount"])
        if not name or not serving or not unit or not isfinite(amount) or not 0 < amount <= 100_000:
            raise ValueError("Invalid barcode result")
        nutrition=nutrient_values(product["nutrition"])
        verification=product.get("verification") or {}
        return {"kind":kind,"name":name,"serving":serving,"nutrition":nutrition,"barcode":barcode,
                "saved_food_id":product.get("saved_food_id"),
                "product":{"canonical_name":name,"serving_description":serving,"serving_unit":unit,
                           "serving_amount":amount,"brand":text_value(food.get("brand")) or None,
                           "source_item_id":text_value(verification.get("source_item_id"),120) or None,
                           "source_url":text_value(verification.get("source_url"),500) or None,
                           "verification_status": "verified",
                           "verification_source":(text_value(verification.get("source"),120) or "barcode") if verification.get("status")=="verified" else "user_entered"},
                "community":verification.get("status") not in ("verified",)}
    raise ValueError("Unrecognized photo")


def pantry_match(name):
    key=pantry.pantry_name_key(name)
    return next((item for item in pantry.list_pantry_items()
                 if item.get("normalized_name")==key or pantry.pantry_name_key(item["display_name"])==key),None)


def record_fingerprint(food):
    if not food:
        return None
    return (food.get("food_id"),food.get("canonical_name"),food.get("serving_description"),
            food.get("serving_amount"),food.get("serving_unit"),food.get("verification_source"),
            food.get("active_nutrition_version_id"),food.get("nutrition_version_id"))


def relevant_fingerprint(scan, name, item):
    """Reject changes to the matched Pantry identity, library variants, or barcode."""
    details=scan.get("label") or scan.get("product")
    matched=[]
    mapping=None
    if details:
        for brand in (details.get("brand"),None):
            found=library.find_food(canonical_name=name,serving_description=details["serving_description"],brand=brand)
            matched.append(record_fingerprint(found))
    if scan["kind"]=="barcode":
        mapping=record_fingerprint(library.get_barcode_food(scan["barcode"]))
    linked=library.get_food(int(item["food_id"])) if item and item.get("food_id") else None
    pantry_key=(item["pantry_item_id"],item["display_name"],item.get("food_id"),
                item.get("updated_at"),item.get("nutrition_version_id")) if item else None
    return (pantry_key,record_fingerprint(linked),tuple(matched),mapping)


def same_nutrition(actual, expected):
    for field,value in expected.items():
        existing=actual.get(field)
        if value is None or existing is None:
            if value is not None or existing is not None:
                return False
        elif not isclose(float(existing),value,rel_tol=1e-9,abs_tol=1e-9):
            return False
    return True


def save_barcode(scan):
    # Don't overwrite a mapping or silently use a different nutrition version.
    code=scan["barcode"]
    mapped=library.get_barcode_food(code)
    expected=scan["saved_food_id"]
    if mapped:
        if (expected is None or int(mapped["food_id"])!=int(expected) or
                mapped["verification_source"]=="archived_user_food" or
                not same_nutrition(mapped,scan["nutrition"]) or
                mapped["canonical_name"]!=scan["name"] or mapped["serving_description"]!=scan["serving"]):
            raise ValueError("Barcode mapping changed")
        return int(mapped["food_id"]),int(mapped["nutrition_version_id"])
    if expected is not None:
        raise ValueError("Barcode mapping no longer exists")
    product=scan["product"]
    existing=library.find_food(canonical_name=product["canonical_name"],
        serving_description=product["serving_description"],brand=product["brand"])
    if existing:
        nutrition=library.get_active_nutrition(int(existing["food_id"]))
        if (existing["verification_source"]=="archived_user_food" or
            not nutrition or not same_nutrition(nutrition,scan["nutrition"]) or
            not isclose(float(existing["serving_amount"]),product["serving_amount"]) or
            existing["serving_unit"]!=product["serving_unit"]):
            raise ValueError("Existing barcode product differs")
        food_id,version_id=int(existing["food_id"]),int(nutrition["nutrition_version_id"])
    else:
        saved=library.add_food_with_nutrition(**product,**scan["nutrition"])
        food_id=int(saved["food"]["food_id"])
        version_id=int(saved["nutrition"]["nutrition_version_id"])
    library.save_barcode_mapping(barcode=code,food_id=food_id)
    return food_id,version_id


def register_photo_routes(app, *, reader, barcode_lookup, today, selected_day, meal_value,
                          issue, consume, mutation_lock, sync_after, session_active):
    """Register without constructing providers or running any network call at startup."""
    pending=OrderedDict()
    pending_lock=RLock()
    scan_lock=BoundedSemaphore(1)

    def forget(sid):
        with pending_lock:
            pending.pop(sid,None)

    def current(stage):
        with pending_lock:
            key=session["sid"]
            state=pending.get(key)
            if not state or state["expires"] < monotonic() or state["stage"]!=stage:
                abort(409,"This photo review expired or was already submitted. Start again.")
            return state

    def store(state, previous=None):
        with pending_lock:
            sid=session["sid"]
            if previous is not None and pending.get(sid) is not previous:
                abort(409,"This photo review changed. Start again.")
            while pending and (len(pending)>=32 or next(iter(pending.values()))["expires"]<monotonic()):
                pending.popitem(last=False)
            pending[sid]=state
            pending.move_to_end(sid)

    def claim(state, stage):
        with pending_lock:
            if pending.get(session["sid"]) is not state or state["expires"]<monotonic():
                abort(409,"This photo review changed. Start again.")
            consume(("photo",stage,state["id"]))
            pending.pop(session["sid"],None)

    @app.route("/photo",methods=["GET","POST"])
    def photo_upload():
        if reader is None:
            abort(403,"Photo recognition is not configured.")
        day=selected_day(request.values.get("day"))
        meal=meal_value(request.values.get("meal","breakfast"))
        if request.method=="GET":
            return render_template("photo_upload.html",day=day,meal=meal,
                action=issue(("photo-upload",str(day),meal)))
        if not scan_lock.acquire(blocking=False):
            abort(429,"A photo is already being analyzed. Try again shortly.")
        try:
            consume(("photo-upload",str(day),meal))
            forget(session["sid"])
            image,mime=sanitize_upload(request.files.get("photo"))
            try:
                scan=clean_recognition(reader(image,mime_type=mime),barcode_lookup)
            except (ValueError,TypeError,KeyError,OverflowError,AttributeError):
                abort(422,"Couldn't identify complete nutrition. Take a clear photo of only the label, barcode, or plated food.")
            except Exception:
                abort(503,"Photo recognition is temporarily unavailable. Try again later.")
            finally:
                del image
            if not session_active(session["sid"]):
                abort(409,"Your session ended. Sign in again.")
            if scan["kind"]=="unmatched":
                return render_template("photo_upload.html",day=day,meal=meal,
                    unmatched=scan["barcode"],action=issue(("photo-upload",str(day),meal)))
            state={"id":token_urlsafe(24),"stage":"preview","expires":monotonic()+TTL,"scan":scan}
            store(state)
            return render_template("photo_review.html",scan=scan,day=day,meal=meal,current=today(),
                yesterday=today()-timedelta(days=1),action=issue(("photo","preview",state["id"])),
                cancel_action=issue(("photo","cancel",state["id"],"preview")))
        finally:
            scan_lock.release()

    @app.post("/photo/review")
    def photo_review():
        if reader is None:
            abort(403)
        state=current("preview")
        scan=state["scan"]
        op=request.form.get("operation")
        if op not in ("save","log","both") or (scan["kind"]=="meal" and op!="log"):
            abort(400,"Choose an available action.")
        if not request.form.get("day"):
            abort(400,"Choose the date to log.")
        day=selected_day(request.form.get("day"))
        meal=meal_value(request.form.get("meal"))
        try:
            q=float(request.form.get("quantity","")) if op!="save" else 1.0
            if not isfinite(q) or not 0<q<=(1 if scan["kind"]=="meal" else 100):
                raise ValueError
            name=scan["name"] if scan["kind"]=="barcode" else pantry.clean_pantry_name(request.form.get("name",""))
            pantry.pantry_name_key(name)
        except (ValueError,TypeError):
            abort(400,"Enter a food name and valid amount.")
        with mutation_lock:
            item=pantry_match(name) if scan["kind"]!="meal" else None
            fp=relevant_fingerprint(scan,name,item)
            # A barcode must match the existing mapped product from the scan;
            # do not relink different products under the same Pantry name.
            if scan["kind"]=="barcode" and op!="log" and item and item.get("food_id") and int(item["food_id"])!=scan.get("saved_food_id"):
                abort(409,"A Pantry item with this name is already linked to a different food. Use Log Food or manage the Pantry item first.")
        with pending_lock:
            if pending.get(session["sid"]) is not state:
                abort(409,"This photo review changed. Start again.")
            consume(("photo","preview",state["id"]))
            review={**state,"stage":"confirm","operation":op,"day":str(day),"meal":meal,"quantity":q,
                    "name":name,"fingerprint":fp}
            store(review,previous=state)
        return render_template("photo_confirm.html",scan=scan,review=review,item=item,
                               action=issue(("photo","confirm",state["id"])),
                               cancel_action=issue(("photo","cancel",state["id"],"confirm")))

    @app.post("/photo/confirm")
    def photo_confirm():
        if reader is None:
            abort(403)
        state=current("confirm")
        scan=state["scan"]
        selected_favorites = selected_meal_favorites()
        if scan["kind"]=="meal" and selected_favorites:
            abort(400,"Visual meal estimates are not available as saved food favorites.")
        if scan["kind"]=="barcode" and scan["community"] and request.form.get("compared")!="yes":
            abort(400,"Confirm you compared the product and nutrition with the package first.")
        day=selected_day(state["day"])
        op,name,q=state["operation"],state["name"],state["quantity"]
        with mutation_lock:
            selected_day(str(day))
            item=pantry_match(name) if scan["kind"]!="meal" else None
            if relevant_fingerprint(scan,name,item)!=state["fingerprint"]:
                forget(session["sid"])
                abort(409,"Matched food or Pantry item changed. Rescan before confirming.")
            claim(state,"confirm")
            try:
                if scan["kind"]=="label":
                    food_id,version_id=save_confirmed_label_food(scan["label"],name=name,pantry_item=item,activate=op!="log")
                elif scan["kind"]=="barcode":
                    food_id,version_id=save_barcode(scan)
                else:
                    saved=library.add_food_with_nutrition(canonical_name=name,
                        serving_description=f"1 visual estimate {token_urlsafe(12)}",serving_amount=1,
                        serving_unit="estimated meal",verification_status="estimated",
                        verification_source="visual_estimate",food_type="meal",**scan["nutrition"])
                    food_id=int(saved["food"]["food_id"])
                    version_id=int(saved["nutrition"]["nutrition_version_id"])
                if op!="log":
                    if item:
                        pantry.link_pantry_item_to_food(int(item["pantry_item_id"]),food_id=food_id)
                    else:
                        pantry.add_pantry_item(display_name=name,food_id=food_id,
                            source="barcode" if scan["kind"]=="barcode" else "saved_food",
                            barcode_text=scan.get("barcode"))
                    flash("Product saved to Pantry.","success")
                if op!="save":
                    ledger.add_food_entry(entry_date=day,meal_category=state["meal"],food_id=food_id,
                        nutrition_version_id=version_id,quantity=q,logging_source="barcode" if scan["kind"]=="barcode" else "manual",
                        original_text="Confirmed private web food photo",quantity_is_estimated=scan["kind"]=="meal",user_confirmed=True)
                    sync_after(day)
            except Exception:
                # Storage helpers may have completed one step; never retry
                # automatically and never reveal raw provider/database errors.
                abort(503,"Could not finish saving. Check Pantry and the food log before trying again.")
            save_meal_favorites(food_id, selected_favorites)
        if op=="save":
            return redirect(url_for("library_view",kind="pantry"),code=303)
        return redirect(url_for("home",day=day),code=303)

    @app.post("/photo/cancel")
    def photo_cancel():
        if reader is None:
            abort(403)
        stage=request.form.get("stage")
        if stage not in ("preview","confirm"):
            abort(400)
        state=current(stage)
        with pending_lock:
            if pending.get(session["sid"]) is not state:
                abort(409,"This photo review changed. Start again.")
            consume(("photo","cancel",state["id"],stage))
            forget(session["sid"])
        flash("Photo review discarded. Nothing saved.","success")
        return redirect(url_for("photo_upload"),code=303)

    return forget
