# Private HealthCoach mobile web app implementation plan

**Goal:** Deliver a private mobile-first dashboard and exact food logging/editing with the existing ledger.
**Architecture:** Flask factory, server-rendered pages, separate loopback listener; one-person password authentication. Use the same ledger in isolated test mode, and only enable production writes after validating a shared-process locking and HTTPS deployment plan.
**Spec:** docs/superpowers/specs/2026-12-24-private-web-app-design.md

- [x] Auth and privacy: tests for missing configuration, authentication, CSRF, no-store, secure cookies and rate limiting. Implement a session-based sign-in; no private data in assets or URLs.
- [x] Dashboard, library, favorites: fixture-based tests for totals, missing and zero readings, explicit dates, favorite meal defaults and Pantry filters. Use existing ledger/finder and source-of-truth goal APIs, inject metrics reader.
- [x] Exact food mutations: test one-time action tokens, date/entry validation, quantity, archived foods, nutrition version continuity, retry after stale edit and sync failure. Display refreshed dashboard; no changes to history beyond explicitly chosen entry.
- [x] Mobile UI: responsive templates and manifest/icon. Test actual Flask routes with synthetic DB; run full regression suite. Provide a private preview; no live data changes or deployment until approved, server precheck, secure proxy and synchronization verified.
