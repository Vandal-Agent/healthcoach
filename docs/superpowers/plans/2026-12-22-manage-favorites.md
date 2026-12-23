# Quick Log favorite management implementation plan
Goal: Edit shortcuts without changing logged food. Spec: docs/superpowers/specs/2026-12-22-manage-favorites-design.md.
1. Test the Telegram entry point in tests/test_quick_log.py: separate management path, amount validation, move/copy, duplicate protection, confirmed remove/cancel, preserved prior entries and receipt context, all categories. Run baseline and failing tests.
2. Implement exact-ID transactional shortcut mutations in food/ledger.py; add management states and Telegram keyboards in app.py. Keep logged-food actions and original navigation unchanged.
3. Run targeted tests, full unittest discovery, compile and diff checks. Retain isolated changes uncommitted for Tracy's approval.
