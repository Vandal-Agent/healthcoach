"""Conservative recipe ingredient text parsing and local exact matching only."""
from math import isfinite
import re
import unicodedata

from food import recipes

MAX_LINES=30
MAX_TEXT=5000
MAX_LINE=200

FRACTIONS={"¼":"1/4","½":"1/2","¾":"3/4","⅐":"1/7","⅑":"1/9","⅒":"1/10",
           "⅓":"1/3","⅔":"2/3","⅕":"1/5","⅖":"2/5","⅗":"3/5","⅘":"4/5",
           "⅙":"1/6","⅚":"5/6","⅛":"1/8","⅜":"3/8","⅝":"5/8","⅞":"7/8"}
UNIT_ALIASES={
    "g":"g","gram":"g","grams":"g","grm":"g",
    "kg":"kg","kilogram":"kg","kilograms":"kg",
    "mg":"mg","milligram":"mg","milligrams":"mg",
    "oz":"oz","ounce":"oz","ounces":"oz",
    "lb":"lb","lbs":"lb","pound":"lb","pounds":"lb",
    "cup":"cup","cups":"cup","tablespoon":"tbsp","tablespoons":"tbsp","tbsp":"tbsp",
    "teaspoon":"tsp","teaspoons":"tsp","tsp":"tsp",
    "ml":"ml","milliliter":"ml","milliliters":"ml","l":"l","liter":"l","liters":"l",
    "fl oz":"fl oz","fluid ounce":"fl oz","fluid ounces":"fl oz",
    "serving":"serving","servings":"serving","slice":"slice","slices":"slice",
    "piece":"piece","pieces":"piece","clove":"clove","cloves":"clove",
    "package":"package","packages":"package","bag":"bag","bags":"bag",
    "can":"can","cans":"can","stick":"stick","sticks":"stick",
}
UNIT_PATTERN="|".join(re.escape(x) for x in sorted(UNIT_ALIASES,key=len,reverse=True))
NUMBER=r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|\.\d+)"
QUANTITY=re.compile(rf"^({NUMBER})\s*({UNIT_PATTERN})\b\.?\s+(.+)$",re.I)
BARE=re.compile(rf"^({NUMBER})\s+(.+)$")
BULLET=re.compile(r"^\s*[-*•]\s+")


def key(text):
    return " ".join(unicodedata.normalize("NFKC",str(text or "")).casefold().split())


def lines(text):
    if not isinstance(text,str) or len(text)>MAX_TEXT:
        raise ValueError("Paste up to 5,000 characters.")
    rows=[line.strip() for line in text.splitlines() if line.strip()]
    if not 1<=len(rows)<=MAX_LINES or any(len(line)>MAX_LINE for line in rows):
        raise ValueError("Paste 1–30 ingredient lines, each no longer than 200 characters.")
    return rows


def numbers(text):
    # Preserve the separator in “1½” rather than interpreting it as “11/2”.
    for char,fraction in FRACTIONS.items():
        text=text.replace(char," "+fraction+" ")
    return " ".join(text.replace("⁄","/").split())


def parse(line):
    source=numbers(BULLET.sub("",line)).strip()
    match=QUANTITY.fullmatch(source)
    if match:
        amount,unit,name=match.groups()
        name=re.sub(r"^of\s+","",name,flags=re.I)
        unit=UNIT_ALIASES[unit.lower()]
        try:
            n=recipes._parse_amount_number(amount)
            if not isfinite(n) or n<=0:
                raise ValueError
        except (ValueError,OverflowError):
            return name.strip(),"","Invalid amount; enter a positive quantity."
        if unit in {"kg","mg","lb"}:
            factor={"kg":1000,"mg":.001,"lb":453.59237}[unit]
            converted=n*factor
            if not isfinite(converted) or converted<=0:
                return name.strip(),"","Invalid amount; enter a positive quantity."
            amount=f"{converted:.8f}".rstrip("0").rstrip(".")
            unit="g"
        if amount.startswith("."): amount="0"+amount
        return name.strip(),f"{amount} {unit}",None
    match=BARE.fullmatch(source)
    if match:
        return match[2].strip(),"","Count without a unit; enter a saved serving or measured amount."
    return source,"","Enter a measured ingredient amount."


def alias_map(locations):
    index={}
    for item in locations:
        if item.get("verification_source")=="archived_user_food" or item.get("food_type")=="recipe":
            continue
        fid=int(item["food_id"])
        names=[item.get("canonical_name"),*(item.get("aliases") or "").split(" | ")]
        if item.get("brand"):
            names.append(item["brand"]+" "+str(item.get("canonical_name") or ""))
        for name in names:
            if key(name):
                index.setdefault(key(name),set()).add(fid)
    return index


def amount_for_food(amount,food):
    """Use only conversions the existing trusted ingredient calculator accepts.

    Translate a few exact unit aliases to the explicit saved label unit. Never
    infer density, count size or a compound packaged quantity.
    """
    if not amount:
        return ""
    parts=amount.rsplit(" ",1)
    # fluid ounces have their own multi-word unit, leave untouched.
    if len(parts)==2:
        n,unit=parts
        saved=UNIT_ALIASES.get(key(food["serving_unit"]))
        if unit in {"tbsp","tsp","ml","l"} and saved==unit:
            amount=f"{n} {food['serving_unit']}"
    multiplier=recipes.ingredient_serving_multiplier(
        amount_description=amount,serving_amount=food["serving_amount"],
        serving_unit=food["serving_unit"],serving_description=food["serving_description"])
    if not isfinite(multiplier) or not 0<multiplier<=1000:
        raise ValueError("Amount outside the permitted range.")
    return amount


def suggest(text,choices,locations):
    aliases=alias_map(locations)
    result=[]
    for line in lines(text):
        name,amount,reason=parse(line)
        matches=aliases.get(key(name),set())
        food_id=None
        if len(matches)==1:
            possible=next(iter(matches))
            if possible in choices:
                food_id=possible
                if amount:
                    try:
                        amount=amount_for_food(amount,choices[food_id])
                    except (ValueError,TypeError,OverflowError):
                        reason="Amount cannot be converted to this saved serving; review or enter another amount."
            else:
                reason="Exact saved food lacks complete verified recipe nutrition."
        elif len(matches)>1:
            reason="Several saved foods have this exact name or alias. Choose the right one."
        else:
            reason="No exact saved food name or alias. Choose the ingredient yourself."
        result.append({"line":line,"name":name,"amount":amount,"food_id":food_id,"reason":reason})
    return result
