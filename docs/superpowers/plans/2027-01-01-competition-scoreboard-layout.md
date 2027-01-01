# Competition Scoreboard Layout Implementation Plan

**Goal:** Make the daily comparison immediately readable while retaining all existing review information.
**Architecture:** Preserve existing competition snapshot and mutation endpoints. Simplify templates with native details sections, move settings and stretching into their canonical screens, keep private data access scoping intact.
**Tech Stack:** Flask, Jinja, SQLite, CSS, pytest.
**Spec:** docs/superpowers/specs/2027-01-01-competition-scoreboard-layout-design.md

- [x] Failing tests: today and five scoring categories before weekly totals, future/pending and peer-opt-out, collapsed details, prior-day correction with open section and no current forms, settings-only authenticated page/no peer request, old query redirects, canonical Find and Health/Exercise controls.
- [x] Implement the scoreboard and compact styling, shared existing review actions, settings GET and redirect endpoints, relocate stretching and remove duplicate Health manual forms. Preserve tests for existing mutation, privacy and scoring behavior.
- [x] Run focused tests, full Python/JavaScript regression and diff checks; leave test branch uncommitted until approval.
