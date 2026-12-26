# Implementation

1. Add route/finder tests on synthetic database and observe absent-alias-route/rank failures.
2. Improve shared finder rank and typed matching labels/recency tie-breakers. Show recent choices on initial typed page; preserve exact serving review.
3. Add explicit shorthand route and template registered with typed/repeat routes; safe transaction using existing alias schema, active version check and exact name/alias/Pantry conflict detection.
4. Verify exact aliases ahead of broader/high-use matches, explicit ambiguity, no diary changes from alias saving, existing aliases/other food names/Pantry conflict, stale/tampered/replayed actions and prior review behavior.
5. Smoke authenticated HTTP alias save → search → explicit review/confirm only using synthetic database; root integrates remaining navigation and full suite.
