1. Isolate the deployed commit tree; run baseline suite. Review existing add and food ledger.
2. Test transactional batch insert (snapshot totals, stale active version, rollback on middle item), meal-aware recent entries, web selection/review/confirm and replay prevention.
3. Implement bounded, searchable batch picker using shared session/CSRF and mutation locks; one sync after commit; preserve single add path and existing food tools.
4. Build phone dashboard with explicit missing data, target progress, compact meals and accessible tools. Preserve older routes.
5. Run all tests, verify the authenticated disposable web flow and inspect phone layout. Save to test branch only after user approval; server deployment separate.
