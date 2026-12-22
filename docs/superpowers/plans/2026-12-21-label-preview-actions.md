# Label preview actions implementation plan

**Goal:** Turn confirmed nutrition label previews into optional Pantry and Food Ledger actions.
**Architecture:** A per-chat Telegram confirmation state reuses scan data. Food storage and ledger reuse versioned nutrition with a nonactive version for log-only changes.
**Spec:** docs/superpowers/specs/2026-12-21-label-preview-actions.md

- [x] Add failing Telegram and real temporary-database tests for action routing and safe writes.
- [x] Wire the preview keyboard and confirmation flow to existing Pantry and ledger functions.
- [x] Run the targeted tests and full suite; do not commit or deploy without separate approval.
