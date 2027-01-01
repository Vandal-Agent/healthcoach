# Health Calorie Balance Implementation Plan

**Goal:** Compare logged intake and total burn from the same date on Health.
**Architecture:** Reuse the existing authenticated Health route, dated metrics reader, Food Ledger and sync receipt/status callbacks. Render a compact card with a native expandable yesterday section.
**Tech Stack:** Flask, Jinja, SQLite, CSS, pytest.
**Spec:** docs/superpowers/specs/2027-01-01-health-calorie-balance-design.md

- [x] Write and run failing route tests for distinct dates, total vs active burn, logged snacks, deficit/surplus/equal, missing and partial values, stale receipt and optional read failures.
- [x] Add read-only balance helper and private Health context in private_web.py; display card in web_templates/health.html, replacing the duplicated total-burn tile; no mutation or other routes changed.
- [x] Run focused tests, full Python and JavaScript regression suites and diff check; keep test branch uncommitted until Tracy approves.
