# Together weekly scoreboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax.

**Goal:** Display independent daily points side by side for a calendar week.
**Architecture:** Own score computation uses local ledger, workout completions, effective-dated scoring settings and a bounded existing report reader. Internal authenticated loopback export only returns points, gated by stored consent. The authenticated page fetches peer data only after local opt-in.
**Tech Stack:** Flask, SQLite, requests, Jinja, existing CSS.
**Spec:** docs/superpowers/specs/2026-12-30-together-scoreboard-design.md

## Global Constraints
- No live changes, external push or commit until separately approved.
- No raw data or target values transferred. Existing credentials/database separation untouched.
- Pacific Monday week, seven rows; not scored before SCORE_START; future days blank; missing components remain null.
- Peer request fixed address/host, no proxies or redirects, short timeout; loopback HTTP endpoint refuses public HTTPS and unauthorized requests.

## Review Focus
- Week boundary across December/January; future/unscored dates.
- Missing inputs and shared consent changes; peer unavailable.
- Malformed responses, unauthorized or wrong credentials.
- Separate individual scoring targets, points only.
- Web login, action replay, and CSRF.

## Task 1: local scores, consent and summary
- [x] Write failing tests for week parsing, bounded seven-day score snapshot, versioned targets, unavailable inputs and consent.
- [x] Implement food/together_score.py.
- [x] Run focused Python tests to green.
## Task 2: protected routes and UI
- [x] Write failing Flask tests for login, consent POST, opt-out, peer export, response validation, and weekly rendering.
- [x] Implement private_web_together.py, runtime config and registration, templates/navigation and deployment notes.
- [x] Run focused tests, full Python suite, git diff check. No commit until user approves.

Verification: full run 1,025 tests + 102 subtests passed; subsequent focused run (including the added truncated peer-body regression) 12 passed. Four existing JS suites passed. Real synthetic Waitress loopback checked consent, unauthorized access, forwarded HTTPS rejection, minimal points response and revocation. No live code/config changes. Await separate commit and branch-save approval.
