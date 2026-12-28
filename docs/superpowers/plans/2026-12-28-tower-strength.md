# Tower 200 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox syntax.

**Goal:** Repeatable four-day strength routine and independent workout history in each HealthCoach account.

**Architecture:** Versioned catalog and per-day SQLite session records; effective daily game completion combines independent logs. Private authenticated route and mobile-first form.
**Tech Stack:** Python, SQLite, Flask, Jinja, existing CSS.
**Spec:** docs/superpowers/specs/2026-12-28-tower-strength-design.md

## Global Constraints
No new dependencies, external requests, account data sharing, or live changes. Missing DB fails closed; reads not mutating; current day only; maximum 20 existing daily exercise points.
## Review Focus
- Missing store: no fresh database or false credit.
- Independent prior check-off: strength undo preserves it and vice versa.
- Duplicate/stale submissions: one use and current-day binding.
- Invalid reps/empty completed session: rejected without storage.
- Isolated data paths: different histories using distinct Food DBs.

### Task 1: catalog, session store, score integration
- [ ] Write failing tests for completion-based flexible rotation, rep bounds, independent databases, partial and completed saves, history, effective daily completion.
- [ ] Run failing tests.
- [ ] Create food/strength_training.py with plan_for_day, read_session, history, save_session and completion range helper; modify food/daily_workouts.py to expose raw checkoffs and effective merged completion.
- [ ] Run targeted tests.
### Task 2: authenticated tracker
- [ ] Write failing web tests for dashboard link, private route, save/finish/undo, stale replay, read-only past and preview, invalid reps.
- [ ] Run failing tests.
- [ ] Add private_web_strength.py and web_templates/strength_training.html; register in private_web.py; adapt private_web_game.py and daily_game_card.html with independent source status.
- [ ] Run targeted and full Python and JS suites; inspect diff. Commit and deploy only after separate user approval.

## Implementation notes
- The same existing score calculation now reads the union of independent check-offs and strength-session completions. The original check-off route binds to its original record, not the union, so its undo never cancels a strength session.
- Session forms preserve saved sets when reopening a completed workout. An incomplete save gets no points. The daily-game card labels any second completion as no extra points.
- Added the flexible strength workout link to the existing primary-account morning recap; its original no-equipment workout stays as an optional alternative.
- Precheck: HealthCoach shared code only. No environment/config file changes, no new services or API keys. Before deployment, verify current revisions, independent database backups, secure account settings, and both listeners; update BOT_SYSTEM.md release reference after verification.

- Tracy requested Day 1–4 instead of fixed weekdays and authorized saving the branch. Replaced calendar-based selection with the most recent completed session, retaining the saved plan on its historical date, wrapping Day 4 back to Day 1, and keeping recovery/partial sessions from advancing. Verified same-day stability, rest gaps, separate account rotation, and no extra daily points.
