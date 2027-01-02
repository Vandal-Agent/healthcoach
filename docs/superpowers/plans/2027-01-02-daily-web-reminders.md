# Daily Web Reminders Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans (inline). Steps use checkbox syntax.

**Goal:** Four configurable conditional HealthCoach push reminders.

**Architecture:** Private SQLite schedule and durable daily claims, read-only evaluators, existing encrypted delivery, allowlisted browser worker. Both production entry points start a bounded polling worker.

**Tech Stack:** Flask, SQLite, Python zoneinfo, existing Web Push, JavaScript service worker.

**Spec:** docs/superpowers/specs/2027-01-02-daily-web-reminders-design.md

## Global constraints
- Pacific time; disabled by default; no real sends in tests; no external credentials or shared data; no commits or live deployment until approved.
- Due window 10 minutes, step freshness 90 minutes, durable once per rule per date.

## Review Focus
- Recent heart-only sync must not make old steps appear fresh.
- Missing or failed source, inactive opt-in, duplicate scheduler iteration and service restart must not send falsely or repeatedly.
- Meeting today's or weekly personal goal and Tower completion must suppress redundant reminders.
- Server and service-worker message allowlists prevent arbitrary content or external URLs.
- No changes to another account or existing subscriptions.

## Tasks
- [x] Add tests for private schedule defaults/save, invalid input/CSRF, due window and exactly-once, account isolation, conditional text and expired subscriptions; run red. Implement private_web_reminders.py and notification route/template, existing encrypted delivery with fixed reminder codes; run green.
- [x] Test step-specific marker persistence and read-only rule evaluation (weight/sleep, meals, steps, weekly personal goals, workout), including unavailable data; run red. Implement timestamp in existing sync marker and runtime evaluators. Run green.
- [x] Test worker allowlist, tap destinations, test message, live scheduler wiring and no preview starts; run red. Implement worker, private web runtime and isolated entry point; run green.
- [x] Document deployment and real-device verification; run full Python and JS suites, inspect diff and isolation. Full suite: 1113 Python tests and 120 subtests; the additional live-start wiring test passed in the focused 13-test run. All five JavaScript suites passed using the test venv on PATH.
- [ ] Stop before commit or deployment until the user approves.
