"""Pure chart preparation for completed-day records. No external assets or I/O."""
from math import isfinite

PROGRESS_METRICS = (
    ("weight", "Weight", "lb"),
    ("dietary_cals", "Calories logged", "kcal"),
    ("protein", "Protein logged", "g"),
    ("steps", "Steps", ""),
    ("sleep_hours", "Sleep", "hours"),
)


def weight_trend(records):
    """A trailing seven-calendar-day mean, with at least three actual weights.

    Output only on measured days, using readings within the displayed period.
    A missing day is never estimated and is represented by None.
    """
    trend = []
    for i, record in enumerate(records):
        weights = [r["weight"] for r in records[max(0, i - 6):i + 1] if r["weight"] is not None]
        trend.append(sum(weights) / len(weights)
                     if record["weight"] is not None and len(weights) >= 3 else None)
    return trend


def axis_label(value):
    """Avoid extremely long labels for outlier records."""
    if abs(value) >= 1_000_000:
        return f"{value:.1e}"
    return f"{value:,.1f}".rstrip("0").rstrip(".")


def progress_charts(records):
    """Keep ordinal day positions: blank days occupy space, not zero values."""
    charts = []
    for key, label, unit in PROGRESS_METRICS:
        values = [r[key] for r in records]
        actual = [(i, value) for i, value in enumerate(values)
                  if value is not None and isfinite(value)]
        card = {"key": key, "label": label, "unit": unit, "count": len(actual),
                "chart": None}
        if not actual:
            charts.append(card)
            continue
        lo, hi = (min(v for _, v in actual), max(v for _, v in actual)) if key == "weight" else (0, max(v for _, v in actual))
        if key == "weight":
            padding = max(1, (hi - lo) * .12)
            lo -= padding
            hi += padding
        if hi == lo:
            hi = lo + 1
        # Divide before applying the coordinate scale to prevent overflow from
        # finite (but absurdly large) corrupted numeric readings.
        left, top, width, height = 48, 12, 292, 104
        day_width = width / max(1, len(records))
        def xy(i, value):
            return (round(left + (i + .5) * day_width, 2),
                    round(top + height * (1 - (value - lo) / (hi - lo)), 2))
        points = []
        for i, value in actual:
            x, y = xy(i, value)
            record = records[i]
            partial = ("Calories incomplete" if key == "dietary_cals" else "Protein incomplete") in record["food_flags"] or "Food log may be incomplete" in record["food_flags"]
            points.append({"day": record["day"], "value": value, "x": x, "y": y,
                           "partial": bool(key in {"dietary_cals", "protein"} and partial),
                           "width": round(min(24, day_width * .7), 2),
                           "height": round(top + height - y, 2)})
        trend = []
        segments = []
        if key == "weight":
            current = []
            for i, value in enumerate(weight_trend(records)):
                if value is None:
                    if len(current) > 1:
                        segments.append(current)
                    current = []
                    continue
                x, y = xy(i, value)
                point = {"day": records[i]["day"], "value": value, "x": x, "y": y}
                current.append(point)
                trend.append(point)
            if len(current) > 1:
                segments.append(current)
        card["chart"] = {"points": points, "trend": trend,
                         "segments": [" ".join(f"{p['x']},{p['y']}" for p in segment)
                                      for segment in segments],
                         "low": axis_label(lo), "high": axis_label(hi)}
        charts.append(card)
    return charts
