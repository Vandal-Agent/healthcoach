# Home navigation Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans to implement task-by-task. Steps use checkbox syntax.

**Goal:** Provide a clean mobile-first landing page for all users.
**Architecture:** Private Flask routes reuse the current day snapshot; existing detailed diary and workout actions remain available. Jinja layouts and CSS only plus navigation glue.
**Tech Stack:** Flask, Jinja, CSS, unittest/pytest.
**Spec:** docs/superpowers/specs/2026-12-31-home-navigation-design.md

## Global constraints
No changed schema, settings, Telegram, health sync, or scoring; preserve authentication, dated URLs, write guards and CSRF.

## Review focus
Missing/partial nutrition, unavailable health data, unconfigured competition/manual health, historical links and narrow-screen navigation.

- [x] Add failing route tests for five destinations, real independent summaries, settings, and preserved detailed diary and exercise links; ensure authenticated-only and no bad links in optional configurations.
- [x] Render compact default root, food and exercise landing routes and settings link; preserve explicit legacy query URLs. Promote food tools to top of Food and keep health details reachable. Existing daily detail/score tests follow their respective destination.
- [x] Add responsive cards, nav active states, safe-area padding and accessible text.
- [x] Run targeted tests, full Python and JS regression suites, diff check. Leave changes uncommitted until approval.
