# Shared household catalog implementation plan
**Goal:** Both accounts use a single private household catalog, while diaries and health information remain isolated.
**Architecture:** Catalog-only snapshot in a dedicated SQLite file; mirrors retain existing foreign keys, with lock-serialized refresh and recoverable two-phase publication. An offline staging script merges existing catalogs and remaps local references without modifying sources.
**Tech Stack:** Python, SQLite, Flask existing routes, Linux flock.
**Spec:** docs/superpowers/specs/2026-12-29-shared-household-catalog-design.md

- [x] Add tests for two synthetic instances including existing records, a private quick entry, cross-account catalog search, pantry and nutrition edits; run red.
- [x] Implement catalog snapshot, merge and mirror validation; maintain per-account usage and private anchor/version IDs, verify foreign keys and reviewed days. Test conflict and integrity failure.
- [x] Wire opt-in shared connections, fail-closed markers, recoverable publish and lock timeout; test rollback, concurrent updates and no personal payload.
- [x] Document staged deployment, shared group permissions, service sandbox and backup timer; run full regression and JavaScript tests before commit approval.
