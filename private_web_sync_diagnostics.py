"""Read-only diagnostics of the currently saved Apple Health Tracker readings."""
from datetime import date, timedelta

from flask import render_template

from food import goals
from food.daily_coaching import number
from private_web_reports import format_metric, valid_metric

METRICS = (
    ('steps', 'Steps', ''),
    ('total_burn', 'Total burn', 'kcal'),
    ('exercise_minutes', 'Exercise', 'min'),
    ('weight', 'Weight', 'lb'),
    ('sleep_hours', 'Sleep', ''),
)


def build_sync_coverage(report, today):
    """Count existing dated readings without inferring watch wear or complete days."""
    if not isinstance(report, dict) or not report.get('sheet_available'):
        return None
    completed = report.get('completed')
    records = completed.get('records_by_date') if isinstance(completed, dict) else None
    if not isinstance(records, dict):
        return None
    dates = {}
    # Match the date window and positive-burn validity used by the goal editor.
    for key, metrics in records.items():
        try:
            day = date.fromisoformat(str(key))
        except ValueError:
            continue
        if today-timedelta(days=29) <= day <= today and isinstance(metrics, dict):
            dates[day] = metrics

    def readings(day):
        saved = dates.get(day, {})
        result = {key: valid_metric(key, saved.get(key)) for key, _, _ in METRICS}
        burn = number(saved.get('total_burn'))
        # A zero or out-of-range total is not an eligible daily burn estimate.
        result['total_burn'] = burn if burn is not None and 0 < burn <= 10000 else None
        return result

    days = [dict(day=day, **readings(day)) for day in
            (today-timedelta(days=i) for i in range(15))]
    counts = {key: sum(row[key] is not None for row in days[1:]) for key, _, _ in METRICS}
    latest_dates = {key: next((day for day in sorted(dates, reverse=True)
                               if readings(day)[key] is not None), None) for key, _, _ in METRICS}
    burn_dates = [day for day in sorted(dates, reverse=True)
                  if day < today and readings(day)['total_burn'] is not None][:7]
    return {
        'days': days,
        'counts': counts,
        'latest_dates': latest_dates,
        'burn_dates': burn_dates,
        'burn_days': len(burn_dates),
    }


def register_sync_diagnostics_routes(app, *, reader, today, sync_status=None, yesterday_sync_status=None):
    """Use the same authentication and no-store protections as private reports."""
    @app.get('/health/sync')
    def sync_diagnostics():
        current = today()
        try:
            status = sync_status() if sync_status else None
            if not isinstance(status, str) or not status.strip():
                status = 'Sync timestamp unavailable.'
        except Exception:
            status = 'Sync timestamp unavailable.'
        try:
            previous_status = yesterday_sync_status() if yesterday_sync_status else None
        except Exception:
            previous_status = "Previous-day activity status unavailable."
        status_lower = status.casefold()
        attention = any(marker in status_lower for marker in
                        ('not synced today', 'not yet recorded', 'unavailable'))
        try:
            report = reader(current, 'goals', 30) if reader else None
            coverage = build_sync_coverage(report, current)
        except Exception:
            coverage = None
        return render_template('sync_diagnostics.html', day=current, sync_text=status,
                               sync_attention=attention, previous_sync_text=previous_status, coverage=coverage, metrics=METRICS,
                               min_burn_days=goals.MINIMUM_BURN_DAYS, format_metric=format_metric)
