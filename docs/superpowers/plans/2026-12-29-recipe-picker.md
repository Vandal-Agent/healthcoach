# Recipe picker Implementation Plan
> **For agentic workers:** Use TDD; no production changes before a test branch and Tracy's release approvals.
**Goal:** Create and edit recipes without scrolling or losing draft during lookups.
**Architecture:** Inline searchable ingredients and barcode camera with existing local decoder. Separate authenticated recipe-only lookup/review/save endpoints reuse the online nutrition provider, validate source and complete nutrients, and never log. Bind browser drafts to recipe revision and selected ingredient versions.
**Tech Stack:** Flask/Jinja, vanilla JavaScript, SQLite.
**Spec:** docs/superpowers/specs/2026-12-29-recipe-picker-design.md
- [x] Test barcode local hit, shared mapping, online search/detail/confirm, incomplete/label-required rejection, replay, CSRF, and stale version.
- [x] Implement recipe-only routes and versioned editor; preserve legacy action binding for no-JS forms.
- [x] Build searchable picker/inline scanner with no navigation and no untrusted HTML; verify selected quantities unchanged.
- [x] Run complete Python and JS suites, diff check, then request commit approval.

Verification: 1,014 Python tests and 102 subtests pass; barcode and batch JS tests, picker ranking and rendered DOM workflow pass. Chromium binary unavailable; actual iPhone camera remains for live acceptance. No deployment or commit yet.
