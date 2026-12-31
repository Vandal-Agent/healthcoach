"""A dated previous-day sync is deliberately separate from today's health data."""
from datetime import date, datetime, timedelta
from math import isfinite
from pathlib import Path
import json
import os
import tempfile

# Field -> (zero-based tracker column, expected header)
ACTIVITY_FIELDS = {
    "steps": (1, "Steps"),
    "total_calories": (2, "Total Cals"),
    "active_calories": (3, "Active Cals"),
    "exercise_minutes": (10, "Exercise Minutes"),
}


def parse_previous_activity(payload, today):
    """Accept only the previous local calendar date and explicit usable activity."""
    if set(payload) - ({"activity_date"} | ACTIVITY_FIELDS.keys()):
        raise ValueError("Unexpected field")
    raw_day = payload.get("activity_date")
    if not isinstance(raw_day, str):
        raise ValueError("Missing date")
    day = date.fromisoformat(raw_day)
    if day.isoformat() != raw_day or day != today - timedelta(days=1):
        raise ValueError("Not yesterday")

    values = {}
    for name in ACTIVITY_FIELDS:
        raw = payload.get(name)
        if raw is None or (isinstance(raw, str) and raw.strip().lower() in ("", "missing")):
            continue
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            raise ValueError("Invalid activity")
        try:
            value = float(raw)
        except (ValueError, OverflowError):
            raise ValueError("Invalid activity") from None
        if not isfinite(value) or value < 0 or (name == "total_calories" and value == 0):
            raise ValueError("Invalid activity")
        if name == "steps":
            if not value.is_integer():
                raise ValueError("Fractional steps")
            value = int(value)
        values[name] = value
    if not values:
        raise ValueError("No activity")
    return day, values


def update_previous_activity(sheet, day, values, headers):
    """Write only activity cells; never rewrite unrelated values or formulas."""
    rows = sheet.get_all_values()
    if not rows or not rows[0] or rows[0][0] != "Timestamp":
        raise ValueError("Unexpected tracker schema")
    for index, header in ACTIVITY_FIELDS.values():
        if len(rows[0]) <= index or rows[0][index] != header:
            raise ValueError("Unexpected tracker schema")

    date_label = day.strftime("%m/%d/%Y")
    row_index = None
    for index, row in enumerate(rows[1:], start=2):
        if row and (row[0] == date_label or row[0].startswith(date_label + " ")):
            row_index = index
    if row_index is None:
        row = [""] * len(headers)
        row[0] = day.strftime("%m/%d/%Y 12:00 AM")
        for key, value in values.items():
            row[ACTIVITY_FIELDS[key][0]] = value
        sheet.append_row(row)
    else:
        sheet.batch_update([
            {"range": f"{chr(65 + ACTIVITY_FIELDS[key][0])}{row_index}",
             "values": [[value]]}
            for key, value in values.items()
        ], raw=True)


def read_sync_marker(path):
    """Return a verified date/field marker, or None when unavailable."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        day = date.fromisoformat(raw["activity_date"])
        at = datetime.fromisoformat(raw["received_at"])
        fields = raw["fields"]
        if (day.isoformat() != raw["activity_date"] or at.tzinfo is None
                or not isinstance(fields, list) or not fields
                or any(not isinstance(f, str) or f not in ACTIVITY_FIELDS for f in fields)):
            return None
        return day, at, set(fields)
    except (OSError, TypeError, KeyError, ValueError, AttributeError):
        return None


def _receipt_path(path, day):
    path = Path(path)
    return path.with_name(path.stem + "_dates") / (day.isoformat() + ".json")


def read_activity_receipt(path, day):
    """Date-only receipt; legacy latest marker is included until archived."""
    fields = set()
    for candidate in (path, _receipt_path(path, day)):
        marker = read_sync_marker(candidate)
        if marker and marker[0] == day:
            fields.update(marker[2])
    return fields


def _write_marker(path, day, now, fields):
    path = Path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".yesterday-activity-", delete=False) as handle:
            temp = handle.name
            json.dump({"activity_date": day.isoformat(), "received_at": now.isoformat(timespec="seconds"),
                       "fields": sorted(fields)}, handle)
        os.replace(temp, path)
    finally:
        if temp is not None and os.path.exists(temp):
            os.unlink(temp)


def record_sync_marker(path, day, now, fields):
    previous = read_sync_marker(path)
    if previous and previous[0] != day:
        # Preserve the existing single marker on first upgrade and each rollover.
        prior_day, prior_at, prior_fields = previous
        _write_marker(_receipt_path(path, prior_day), prior_day, prior_at,
                      prior_fields | read_activity_receipt(path, prior_day))
    fields = set(fields) | read_activity_receipt(path, day)
    _write_marker(_receipt_path(path, day), day, now, fields)
    _write_marker(path, day, now, fields)


def format_sync_marker(path, now):
    marker = read_sync_marker(path)
    yesterday = now.date() - timedelta(days=1)
    if not marker or marker[0] != yesterday or marker[1] > now:
        return f"Previous-day activity: not yet received for {yesterday.strftime('%b %d, %Y')}."
    count = len(marker[2])
    clock = marker[1].astimezone(now.tzinfo).strftime("%I:%M %p").lstrip("0")
    label = "complete payload" if count == len(ACTIVITY_FIELDS) else "partial payload"
    return (f"Previous-day activity: {marker[0].strftime('%b %d, %Y')} · "
            f"{count} of 4 fields received ({label}) at {clock} Pacific.")
