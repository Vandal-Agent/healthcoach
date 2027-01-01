# Exercise Checkoffs Implementation Plan

**Goal:** Move today's workout recording to the Exercise page and preserve quick access from Inputs.
**Architecture:** Reuse existing home() context, action tokens, competition mutation route and workout state. Current workout forms render on Exercise; past corrections remain in Competition.
**Tech Stack:** Flask, Jinja, SQLite, pytest.
**Spec:** docs/superpowers/specs/2027-01-01-exercise-checkoffs-design.md

- [x] Write failing integration tests for the identical Home/Inputs destination, current controls and existing CSRF/replay/strength/score behavior, Find and legacy links, past correction/read-only behavior.
- [x] Change private_web.py, private_web_competition.py, private_web_find.py and templates to relocate controls, return to /exercise#workout, preserve status and past correction, and keep existing exercise plan/record links.
- [x] Run focused navigation/competition tests, all Python and JavaScript regression suites, and diff checks. Do not commit or deploy without Tracy's approval.
