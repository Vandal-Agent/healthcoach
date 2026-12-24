# Yesterday report implementation plan
Goal: review and correct yesterday as easily as today from Telegram.
Spec: docs/superpowers/specs/2026-12-23-yesterday-report-design.md
- [ ] Add tests for previous-day overview/detail, date isolation, favorite/typed add, cancel/back, receipt change amount/meal/delete, stale date rollover, morning review link, no prior health data or empty food day.
- [ ] Generalize report navigation and same-screen return by report mode and exact target date, keep current UI paths and existing receipt ID verification.
- [ ] Run targeted tests red/green, full unittest, py_compile and git diff --check. Leave uncommitted until user approval.
