# Implementation

1. Add route tests on synthetic temporary DB; verify the absent endpoint fails.
2. Add optional transactional storage for saved group names, revisions and item snapshots; no historical updates or schema writes on list.
3. Add browse/create from a logged meal or existing foods/edit/remove paths and review-first log using existing atomic batch API. Link from report meal and logging menus.
4. Verify old dates, replay/CSRF and stale version/group protections, archive warnings, transaction rollback, read-only mode and no management sync.
5. Run focused tests and actual HTTP smoke with synthetic data; root integrates shared route registration and navigation, then runs release suite.
