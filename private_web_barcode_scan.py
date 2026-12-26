"""Strict scanned-barcode validation before the existing explicit lookup."""
import re
from food.usda_provider import normalize_barcode


def normalize_scanned_barcode(value,format_name):
    text=re.sub(r"[\s-]+","",str(value or ""))
    if not re.fullmatch(r"[0-9]{8,14}",text):
        raise ValueError("Enter the digits printed on the barcode.")
    if format_name=="gtin":
        return normalize_barcode(text)
    if format_name!="upce" or len(text)!=8 or text[0] not in "01":
        raise ValueError("UPC-E requires eight digits starting with 0 or 1.")
    number_system,body,check=text[0],text[1:7],text[7]
    last=body[5]
    if last in "012":
        expanded=body[:2]+last+"0000"+body[2:5]
    elif last=="3":
        expanded=body[:3]+"00000"+body[3:5]
    elif last=="4":
        expanded=body[:4]+"00000"+body[4]
    else:
        expanded=body[:5]+"0000"+last
    return normalize_barcode(number_system+expanded+check)
