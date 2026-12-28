# Body composition and secure sync implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task by task. Steps use checkboxes.

**Goal:** Support dated private body-composition observations and secure sync for both accounts.
**Architecture:** Reuse existing per-account Google spreadsheet and private Flask webhook with a separate optional composition worksheet. No data changes to existing monthly schema.
**Tech stack:** Python, gspread, Flask, unittest, Jinja.
**Spec:** docs/superpowers/specs/2026-12-28-body-composition-secure-sync-design.md

## Constraints / review focus
- No live credentials or calls in tests; no production changes or push without separate approval.
- Valid dated sample, duplicates including same timestamp after restart, missing and invalid/old/future values, distinct account spreadsheets and wrong unit/range; stable timestamp normalization, no duplicated day.
- Secure legacy route opt-in; reject unauthenticated, wrong token/host/plain HTTP, malformed/oversized JSON. Existing old clients unchanged until explicit disable flag; body composition refused on old path. Secure app must still render if spreadsheet unavailable.

## Tasks
- [x] Test `BodyCompositionStore.record(payload, now)` and `.summary(now)` in tests/test_body_composition.py against independent fake spreadsheets. Watch red; implement parsing, durable unique rows, latest date and 30-day changes in health_body_composition.py; rerun.
- [x] Test secure primary-account runtime, secure handler and legacy guard (including missing flag and cutover) in tests/test_body_composition.py. Watch red; wire app.py and private_web_runtime.py. New fields only processed through authenticated route; keep old daily metrics and nutrition semantics.
- [x] Test private Health page latest/date/change and unavailable state, auth required; wire private_web.py and template. Run focused tests, full suite and both JS suites, inspect diff, update docs. Ask before committing/saving branch or deployment.
