# Daily Inputs and Find Implementation Plan
**Goal:** Simplify mobile use without changing calculations or records.
**Architecture:** Preserve routes, add dedicated read views and a curated tool index; reuse existing mutation endpoints and bindings.
**Spec:** docs/superpowers/specs/2027-01-01-daily-inputs-find-design.md
## Constraints
Existing auth, CSRF, replay protection, feature gating and local privacy preserved; no schema/config change or live deployment. Save/commit only after Tracy's separate approval.
## Steps
- [ ] Add failing integration tests for Inputs (auth, goals, fresh action bindings, redirects, no peer), quick log/hub links, Find partial/case-insensitive match and feature gating.
- [ ] Factor shared health forms and a local daily goal/checkoff state in private_web.py; add /inputs with whitelisted post-return handling, shared competition forms, no peer calls.
- [ ] Add /log-food and /food/tools, retain old /food and dated diary. Update Home/base/nav_icons and CSS.
- [ ] Build a local categorized index in private_web_find.py and /find with query/search aliases and feature filters, goal links, no peer or diary lookups.
- [ ] Run new and full regression tests, JS tests and mobile layout checks. No changes to live services.
