# Web reports and repeat logging implementation plan

**Goal:** Bring longer-term reports and repeat food logging to the private mobile app.
**Architecture:** Separate read-only report and confirmed write modules registered by the Flask app; shared health/food logic and existing templates.
**Spec:** docs/superpowers/specs/2026-12-24-web-reports-repeat-design.md

- [ ] Add reports with one bounded history read, period filters, recording coverage, ledger-backed calorie/protein totals, weight history and current goals. Tests: latest per-day readings, no today, missing and partial food data, inaccessible reports without auth.
- [ ] Add repeat meal/day review and confirmation with frozen nutrition, dates, exact portions and duplicate/replay/stale guards. Improve local saved-food text search; no paid AI. Tests: preserved historical entries, destination only, stale and repeated submissions, empty source, auth/CSRF.
- [ ] Register modules, link Reports and repeat logging on mobile dashboard; wire read-only report provider and synthetic preview. Test navigation, runtime and real HTTP flow.
- [ ] Full unit suite, lint/diff checks, isolated smoke test; report limitations and wait for user approval to commit/publish test branch.

No production writes or secret access during development. Backups and controlled service restart only after separate deployment approval.
