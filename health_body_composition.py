"""Optional dated scale observations in each account's own Health Tracker."""
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from math import isfinite
from threading import RLock
from zoneinfo import ZoneInfo

from gspread import WorksheetNotFound

TAB = "Body Composition"
HEADERS = ["Metric", "Measured At (UTC)", "Value", "Unit"]
METRICS = {
    "lean_body_mass_lb": ("lean_body_mass_measured_at", "lb", 700),
    "body_fat_percent": ("body_fat_measured_at", "%", 100),
}
BODY_FIELDS = frozenset(METRICS) | frozenset(x[0] for x in METRICS.values())
PACIFIC = ZoneInfo("America/Los_Angeles")


def _number(raw, upper):
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        return None
    try:
        value = float(raw)
    except (ValueError, OverflowError):
        return None
    return value if isfinite(value) and 0 < value <= upper else None


def _instant(raw):
    if not isinstance(raw, str) or len(raw) > 64 or "T" not in raw:
        return None
    try:
        time = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if time.tzinfo is None or time.utcoffset() is None:
            return None
        return time.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def _observations(payload, now):
    earliest = now - timedelta(days=30)
    for metric, (date_key, unit, upper) in METRICS.items():
        value = _number(payload.get(metric), upper)
        measured = _instant(payload.get(date_key))
        if value is not None and measured is not None and earliest <= measured <= now:
            yield (metric, measured.isoformat(timespec="seconds"), value, unit)


class BodyCompositionStore:
    """Build one store per process; its sheet opener is scoped to that account."""
    def __init__(self, open_spreadsheet):
        self.open_spreadsheet = open_spreadsheet
        self._lock = RLock()
        self._seen = OrderedDict()

    @staticmethod
    def _tab(spreadsheet, *, create=False):
        try:
            return spreadsheet.worksheet(TAB)
        except WorksheetNotFound:
            if not create:
                return None
            return spreadsheet.add_worksheet(title=TAB, rows=500, cols=len(HEADERS))

    @staticmethod
    def _read(tab):
        rows = tab.get_all_values()
        # gspread may represent a completely blank worksheet as [[]].
        # Only initialize an entirely empty tab; preserve unexpected content.
        if not any(cell not in ("", None) for row in rows for cell in row):
            return []
        if list(rows[0]) != HEADERS:
            raise ValueError("Unexpected body composition worksheet headers")
        return rows

    def _remember(self, key):
        self._seen[key] = None
        self._seen.move_to_end(key)
        while len(self._seen) > 128:
            self._seen.popitem(last=False)

    def record(self, payload, now):
        """Record at most one value per metric and actual UTC sample instant."""
        with self._lock:
            candidates = [row for row in _observations(payload, now) if row[:2] not in self._seen]
            if not candidates:
                return 0
            tab = self._tab(self.open_spreadsheet(), create=True)
            rows = self._read(tab)
            existing = set()
            for row in rows[1:]:
                if len(row) >= 2:
                    instant = _instant(row[1])
                    if instant is not None:
                        existing.add((row[0], instant.isoformat(timespec="seconds")))
            added = [row for row in candidates if row[:2] not in existing]
            if added:
                if not rows:
                    tab.update(range_name="A1:D1", values=[HEADERS], value_input_option="RAW")
                tab.append_rows([list(row) for row in added], value_input_option="RAW")
            for row in candidates:
                self._remember(row[:2])
            return len(added)

    def summary(self, now):
        """Latest dated observation and change across actual recent readings."""
        with self._lock:
            tab = self._tab(self.open_spreadsheet())
            if tab is None:
                return {}
            rows = self._read(tab)
        observations = {metric: {} for metric in METRICS}
        for row in rows[1:]:
            if len(row) < 4 or row[0] not in METRICS:
                continue
            metric, raw_time, raw_value, unit = row[:4]
            _, expected_unit, upper = METRICS[metric]
            instant = _instant(raw_time)
            value = _number(raw_value, upper)
            if unit == expected_unit and instant is not None and value is not None and instant <= now:
                observations[metric].setdefault(instant, value)
        result = {}
        for metric, readings in observations.items():
            if not readings:
                continue
            latest = max(readings)
            recent = sorted(instant for instant in readings if instant >= now - timedelta(days=30))
            # One latest measurement per Pacific day for a longer-term trend.
            by_day = {}
            for instant in sorted(readings):
                by_day[instant.astimezone(PACIFIC).date()] = readings[instant]
            last_28 = [v for d,v in by_day.items() if d >= now.astimezone(PACIFIC).date() - timedelta(days=27)]
            baseline_day = min(by_day)
            result[metric] = {
                "average_28_days": sum(last_28)/len(last_28) if last_28 else None,
                "average_day_count": len(last_28),
                "baseline": by_day[baseline_day],
                "baseline_date": baseline_day.isoformat(),
                "latest": readings[latest], "measured_at": latest.isoformat(timespec="seconds"),
                "date_label": latest.astimezone(PACIFIC).strftime("%b %d, %Y"),
                "change": readings[recent[-1]] - readings[recent[0]] if len(recent) >= 2 else None,
                "count": len(recent),
            }
        return result
