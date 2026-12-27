# Isolated HealthCoach account Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement task-by-task. Steps use checkbox syntax.

**Goal:** Same HealthCoach features with a second independent account.
**Architecture:** Separate process, storage root, exact spreadsheet ID, scoped credentials, host/port and webhook token. Keep legacy behavior by default; test with mock Sheets and temporary stores.
**Tech Stack:** Python, Flask, Waitress, SQLite, systemd, gspread.
**Spec:** docs/superpowers/specs/2026-12-27-isolated-healthcoach-design.md

- [x] Add failing tests for explicit configuration and process-specific storage; implement instance_settings.py, path selection in food/database.py, memory/database.py, conversation_engine.py and app.py; ensure read and write Sheets calls share the ID resolver. Preserve legacy defaults.
- [x] Test dedicated web webhook host, TLS, bearer, JSON and no session access; add route only if a sync handler and token configured, reuse underlying health logic and bounded request handling.
- [x] Test independent startup and Telegram opt-in; implement isolated runner, separate loopback Waitress, create fresh databases and fail closed before binding; scope credentials and backups.
- [x] Test selected account protein references and meal split, never copy a goal or history. Test independent synthetic food writes, goals, scores and exports, and legacy suite.
- [x] Document separate OS service, environment and backup timer, exact host + Access boundary, secure credential provision, rollout/readiness/rollback. No production changes or commit before approval.
