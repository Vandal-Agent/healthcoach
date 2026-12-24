# Afternoon coaching implementation plan
Goal: one useful, ledger-based check-in at existing 1:30 PM.
Spec: docs/superpowers/specs/2026-12-23-afternoon-coaching-design.md
- [ ] Add tests using temporary/mock health sources and actual scheduled entry point, verify ledger precedence, calories range and daily/early protein, steps missing, candidate fit, missing/unverified entries, incomplete and unavailable sources. 
- [ ] Implement read-only formatter in food/daily_coaching.py and wire run_130_goal_check in app.py. Preserve scheduling and single-message behavior. No API calls or writes.
- [ ] Run targeted tests, compile and full 630+ test suite, git diff --check. Leave uncommitted until approved.
