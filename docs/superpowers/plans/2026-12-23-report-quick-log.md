# Quick Log from today's detailed report implementation plan
Goal: meal-specific quick logging and immediate refresh of the detailed Telegram report.
Spec: docs/superpowers/specs/2026-12-23-report-quick-log-design.md
Global constraints: app.py only for runtime, no database migrations; preserve standard Quick Log and receipt handling. Verify on isolated temporary SQLite.
1. Extend tests/test_today_reports.py through process_telegram_update: keyboard only on detailed; add favorite into explicitly selected meal at 9 PM, snack, typed food confirms before saving, cancel/back/empty list, duplicate, stale day and updated totals.
2. Run targeted suite to demonstrate missing feature. Add four buttons and store the displayed date, then open existing Quick Log favorites with a scoped report-return/date context. Log under explicitly selected meal rather than the normal time-of-day default. Reuse typed food flow, retain selected date/meal, and refresh report on confirmed entries. Reject stale flow; return on cancellation. 
3. Run targeted suite, then full unittest discover, py_compile and git diff --check. Review all write paths. Leave work uncommitted pending Tracy's approval.
