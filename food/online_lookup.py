"""Explicit candidate lookup using existing no-new-charge nutrition providers."""
from math import isfinite
from food import usda_provider as usda, barcode_provider as off
import os
import requests

FIELDS=tuple(usda.NUTRIENT_NAMES)
TYPES={"Foundation","SR Legacy","Survey (FNDDS)","Branded"}

def clean(v, limit=200):
    return " ".join(str(v or "").split())[:limit]

def numeric(v, limit=100000):
    if v is None or isinstance(v,bool):
        return None
    try:
        n=float(v)
    except (TypeError,ValueError,OverflowError):
        return None
    return n if isfinite(n) and 0<=n<=limit else None

def candidates(query, mode='auto', *, allow_incomplete=False):
    result=[]; unavailable=False
    try:
        barcode=usda.normalize_barcode(query)
    except ValueError:
        barcode=None
    if mode != "off" and os.getenv("USDA_FDC_API_KEY"):
        try:
            foods=usda.search_foods(query=query,page_size=12,data_types=sorted(TYPES))
            seen=set()
            for item in foods[:12]:
                fid=item.get("fdcId")
                name=clean(item.get("description"))
                kind=item.get("dataType")
                if type(fid) is not int or fid<=0 or fid in seen or not name or kind not in TYPES:
                    continue
                if barcode and usda.barcode_match_key(item.get("gtinUpc"))!=usda.barcode_match_key(barcode):
                    continue
                seen.add(fid)
                result.append(dict(provider="usda",id=fid,name=name,brand=clean(item.get("brandName") or item.get("brandOwner")),kind=kind))
        except Exception:
            unavailable=True
    if not result and mode!="usda":
        try:
            if barcode:
                found=(off.lookup_open_food_facts_barcode_nutrition(barcode,allow_incomplete=True)
                           if allow_incomplete else off.lookup_open_food_facts_barcode_nutrition(barcode))
                if found.get("found"):
                    result.append(dict(provider="off",id=barcode,name=clean(found["food"]["canonical_name"]),brand=clean(found["food"].get("brand")),kind="Community product"))
            else:
                response=requests.get("https://world.openfoodfacts.org/cgi/search.pl",params={
                    "search_terms":query,"search_simple":1,"action":"process","json":1,"page_size":10,
                    "fields":"code,product_name,brands"},headers={"User-Agent":off.OPEN_FOOD_FACTS_USER_AGENT},timeout=15)
                response.raise_for_status()
                seen=set()
                for item in (response.json().get("products") or [])[:10]:
                    try: code=usda.normalize_barcode(item.get("code"))
                    except ValueError: continue
                    name=clean(item.get("product_name"))
                    if not name or code in seen: continue
                    seen.add(code)
                    result.append(dict(provider="off",id=code,name=name,brand=clean(item.get("brands")),kind="Community product"))
        except Exception:
            unavailable=True
    if mode=="usda" and not os.getenv("USDA_FDC_API_KEY"): unavailable=True
    return result,unavailable

def detail(candidate, *, allow_incomplete=False):
    if candidate["provider"]=="off":
        result=(off.lookup_open_food_facts_barcode_nutrition(candidate["id"],allow_incomplete=True)
                if allow_incomplete else off.lookup_open_food_facts_barcode_nutrition(candidate["id"]))
        if not result.get("found"): return None
        f=result["food"]; n=result["nutrition"]
        name=clean(f.get("canonical_name")); brand=clean(f.get("brand")) or None
        serving=clean(f.get("serving_description"))
        amount=numeric(f.get("serving_amount")); unit=clean(f.get("serving_unit"),30)
        status="unverified"; source="Open Food Facts community database"
        source_id=candidate["id"]; url=f"https://world.openfoodfacts.org/product/{source_id}"
    else:
        record=usda.get_food_record(candidate["id"])
        if record.get("fdcId")!=candidate["id"] or record.get("dataType")!=candidate["kind"]: return None
        name=clean(record.get("description")); brand=clean(record.get("brandName") or record.get("brandOwner")) or None
        if record.get("dataType")=="Branded":
            amount=numeric(record.get("servingSize")); unit=clean(record.get("servingSizeUnit"),30)
            if not amount or unit.lower() not in {"g","gram","grams","grm","ml","milliliter","milliliters","mlt"}:
                if not allow_incomplete: return None
                # No reliable serving basis, so request every label value.
                amount=None;unit="";serving="";n={}
            else:
                unit="g" if unit.lower() in {"g","gram","grams","grm"} else "mL"
                household=clean(record.get("householdServingFullText"),100)
                serving=f"{amount:g} {unit}"
                if household: serving=f"{household} ({serving})"
                n=usda.extract_label_nutrients(record)
                if n.get("calories") is None and unit=="g":
                    scaled=usda.scale_nutrients(per_100g=usda.extract_nutrients_per_100g(record),gram_weight=amount)
                    n=({k:n[k] if n.get(k) is not None else scaled.get(k) for k in FIELDS}
                       if allow_incomplete else scaled)
        else:
            amount=100;unit="g";serving="100 g (USDA reference)"
            n=usda.extract_nutrients_per_100g(record)
        status="verified";source="fdc.nal.usda.gov";source_id=f'fdc-{candidate["id"]}'
        url=f'https://fdc.nal.usda.gov/fdc-app.html#/food-details/{candidate["id"]}/nutrients'
    if not name or name!=candidate["name"] or clean(brand)!=candidate["brand"]:
        return None
    if not serving or not amount or not unit:
        if not allow_incomplete: return None
        n={}
    nutrients={k:numeric(n.get(k)) for k in FIELDS}
    if nutrients["calories"] is None and not allow_incomplete: return None
    return dict(canonical_name=name,brand=brand,serving_description=serving,serving_amount=amount,serving_unit=unit,
        verification_status=status,verification_source=source,source_item_id=source_id,source_url=url,**nutrients)
