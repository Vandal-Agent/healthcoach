# Food save upgrades Implementation Plan

> **For agentic workers:** Use test-driven development, verify each isolated task, and combine only after review. Do not commit until Tracy approves the test version.

**Goal:** Remove extra navigation when a recipe ingredient needs nutrition, and save meal favorites directly when creating food or recipes.

**Architecture:** Reuse the existing authenticated recipe picker, reviewed food definitions, shared catalog and owner-specific Quick Log storage. The two tasks are independently implemented in isolated worktrees against the deployed 00bd984 tree, then integrated and tested together.

**Tech Stack:** Flask/Python, SQLite, Jinja, browser JavaScript.

**Spec:** docs/superpowers/specs/2026-12-31-food-save-upgrades-design.md

## Global constraints

- Food and recipe definitions are shared, diary and favorites remain owner-only.
- No guessed nutrition or meal diary writes.
- Retain authentication, CSRF, single-use actions, server validation, existing edit flows and draft state.
- All checkboxes optional, any combination; no removal of existing favorites.
- No new live services, secrets or deployment before approval.

## Tasks

1. Recipe ingredient picker: reproduce the incomplete barcode/online match rejection in the route and DOM test; implement reviewed inline entry preserving current recipe ingredients. Test missing/invalid values, explicit review, cancellation, stale/replayed actions, shared food creation, no diary write.
2. Food/recipe favorites: reproduce missing checkbox controls and save behavior; use existing meal-specific favorites APIs, validate submitted meal values, verify multiple/no selections, duplicate handling, shared versus private data, all supported new-food routes and saved recipes.
3. Integrate the patches without overwriting either feature. Inspect conflicts and verify overlapping forms, route validation and nutrition confirmation. Run full Python and all four JavaScript suites; verify mobile layout and final diff. Ask Tracy before committing or deploying.
