# Morning Food Review Implementation Plan
**Goal:** Add a low-calorie previous-day review to existing morning coaching.
**Architecture:** Use existing ledger totals, existing food meal conversation, and Telegram date-bound inline actions. Keep regular receipt and late logging confirmation; return to review after an approved write. No new scheduler or dependencies.
**Spec:** docs/superpowers/specs/2026-12-22-morning-food-review-design.md
- [ ] Tests: below 1500 prompts, exactly 1500 does not, missing health row still prompts, low log does not present definitive deficit or falsely claim no food, owner-only and yesterday-only callback, meal context exact date, no-write Nothing missing, confirmed logging returns updated total.
- [ ] Implement in app.py and loseit_coaching.py; use existing scheduler, no persistent state change, limit review links to previous day.
- [ ] Run focused regression suite and full unittest suite; inspect diff, no commit/deployment before user approval.
