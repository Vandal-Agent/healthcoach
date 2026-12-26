"""Private, read-only food calendar with bounded ledger markers."""
import calendar
from datetime import date
from pathlib import Path

from flask import abort, render_template, request

from food import ledger

MIN_HISTORY_DAY = date(1900, 1, 1)


def parse_history_day(value, current):
    """Strict ISO dates within practical diary calendar bounds."""
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value or not MIN_HISTORY_DAY <= parsed <= current:
            raise ValueError
    except (TypeError, ValueError):
        abort(400, "Choose a date from January 1, 1900 through today.")
    return parsed


def parse_month(value, current):
    if not value:
        return current.replace(day=1)
    return parse_history_day(value + "-01", current)


def month_marks(first, last):
    """Only presence of actual food entries, no nutrition sums or inferred zeros."""
    if not Path(ledger.DATABASE_PATH).is_file():
        return None
    try:
        with ledger.get_connection(ledger.DATABASE_PATH) as connection:
            rows = connection.execute("""
                SELECT DISTINCT entry_date FROM food_entries
                WHERE entry_date BETWEEN ? AND ?
                """, (first.isoformat(), last.isoformat())).fetchall()
        return {row["entry_date"] for row in rows}
    except Exception:
        return None


def register_history_routes(app, *, today):
    @app.get("/history")
    def history():
        current = today()
        first = parse_month(request.args.get("month"), current)
        year, month = first.year, first.month
        last = date(year, month, calendar.monthrange(year, month)[1])
        marks = month_marks(first, min(last, current))
        previous = None if first == MIN_HISTORY_DAY else (
            date(year-1,12,1) if month==1 else date(year,month-1,1))
        next_month = None if first == current.replace(day=1) else (
            date(year+1,1,1) if month==12 else date(year,month+1,1))
        weeks=[]
        for week in calendar.Calendar(firstweekday=6).monthdayscalendar(year,month):
            weeks.append([date(year,month,n) if n else None for n in week])
        return render_template("history.html", current=current, first=first,
            minimum=MIN_HISTORY_DAY, weeks=weeks, marks=marks,
            previous=previous, next_month=next_month)
