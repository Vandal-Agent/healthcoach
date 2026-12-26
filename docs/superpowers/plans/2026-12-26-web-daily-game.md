# Daily Game Implementation Plan

> **For agentic workers:** Use test-driven development and verify the entire feature branch before offering commit. User requires separate commit and deploy approval.

**Goal:** Bring points, workouts and personal records into a cleaner private web diary.
**Architecture:** Standalone pure scoring and date-based workout modules; new private web route and templates; use existing authentication, SQLite backup, date validation and bounded report reader.
**Tech Stack:** Python 3, Flask/Jinja, SQLite, existing CSS.
**Spec:** docs/superpowers/specs/2026-12-26-web-daily-game-design.md

## Global constraints

- No live writes, schema-version change, new dependency, AI, web requests at runtime or second user.
- No weight-loss or calorie-burn incentives; no missing-data zeros or inflated denominators.
- Preserve historical diary links, quick logging and nutrition calculations.
- One workout completion per current local date, explicitly undoable.

## Review focus
- Missing health, partial protein, zero steps: distinguish pending from known zero.
- Stale or repeated forms: no duplicate award, no date drift.
- No-data days and excluded today on the personal leaderboard; bounded report snapshot and no fabricated scores.
- Unauthenticated/read-only requests cannot change state.
- Mobile navigation and existing meal/edit tools continue working.

## Tasks
- [x] Workout catalog and idempotent persistence: food/daily_workouts.py, tests/test_daily_workouts.py.
- [x] Score and summary: food/daily_score.py, tests/test_daily_score.py.
- [x] Failing route and homepage tests; integrate private_web_game.py, private_web.py, home and leaderboard templates, CSS; verify input validation and existing navigation.
- [x] Run focused tests, full Python suite and existing browser JS suites, synthetic loopback check. Review diff, then offer commit/test branch.

Verification: 935 Python tests passed, both existing JavaScript test suites passed, and synthetic Waitress login, exact-day tools, workout check-off and authenticated leaderboard verified. Independent review identified navigation and duplicate tracker-row consistency concerns; both fixed and covered by regression tests. No commit or deployment yet.
