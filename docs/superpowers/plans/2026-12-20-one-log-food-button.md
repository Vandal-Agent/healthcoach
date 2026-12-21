# One Log Food Button Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan.

**Goal:** From Telegram's main menu, open both existing logging paths through a single button.
**Architecture:** Add one healthcoach_menu step in app.py and route to existing handlers. The existing Quick Log deployment branch is the base.
**Tech Stack:** Python, Flask, Telegram keyboards, unittest.
**Spec:** docs/superpowers/specs/2026-12-20-one-log-food-button-design.md

## Global Constraints
- Preserve existing menu labels and numeric commands.
- No new dependencies, database schema, service, configuration or external writes.

## Review Focus
- Assert actual home and submenu keyboards, category and favorite selection, free-text exit, and Back without writes.
- Prove the legacy Favorites path still opens and returns as before.
- Check unknown submenu input re-displays choices without a write.

### Task 1: One logging submenu
- [ ] Add failing end-to-end navigation cases to tests/test_quick_log.py.
- [ ] Verify failures with unittest discovery targeted to test_quick_log.py.
- [ ] Add the button, submenu copy, and routing in app.py. Reuse free-text prompt and Quick Log categories without duplicating logging logic.
- [ ] Run targeted test discovery, full unittest discovery, and git diff --check. No deployment or restart.
