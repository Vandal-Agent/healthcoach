# Scoring Settings and Morning Recap Implementation Plan

> **For agentic workers:** Implement test-first; do not commit or deploy until Tracy separately approves.

**Goal:** Add versioned personal score targets and existing Telegram morning recap.
**Architecture:** Shared versioned SQLite score preferences and shared history reader; private authenticated settings route; pure recap formatter and integration into the existing morning send.
**Tech Stack:** Existing Python, Flask/Jinja, SQLite and Telegram.
**Spec:** docs/superpowers/specs/2026-12-26-score-settings-recap-design.md

## Global constraints
- Preserve existing coaching goals, food diary, calorie targets, notification schedule and private single-user scope.
- Version effective tomorrow Pacific; read past day's exact references; no synthetic zeros.
- One bounded existing tracker read for recap/history; no paid AI or new network provider.
- No new notifications; keep missing-food review buttons and callbacks.

## Review focus
- Stale/replayed forms, midnight crossover, read-only/unauthenticated writes.
- Default and future targets, previous dates unaffected, settings outage pending.
- Yesterday/current day boundaries, unavailable records, no false personal best.
- Telegram morning messages preserve review buttons, send once, do not repeat on callbacks.
- Leaderboard and recap share calculation; mobile settings links.

## Tasks
- [x] Implement test-first score targets and pure score reference parameter.
- [x] Implement test-first recap formatter.
- [x] Implement shared history and game settings page, authenticated mutation and historical score integration.
- [x] Integrate recap into existing morning sender; test normal and missing-food cases with synthetic data.
- [x] Verify full Python and JavaScript suites, real synthetic loopback workflow and review.

Verification: 958 Python tests, both existing JavaScript suites, compile and diff checks passed. Synthetic Waitress test verified private login, score-settings save effective tomorrow, unchanged current reference, authenticated leaderboard and no-store. Shared-history integration verifies identical historical score in web and Telegram; morning tests verify one existing message and callback buttons, including unavailable tracker or food store. Review caught missing numeric prior best and food-store failure; both fixed, tested. No commit or deployment yet.
