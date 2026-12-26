# Apple Health sync diagnostics plan

1. Test distinct date coverage, eligible burn count matching goal planning, zero/missing semantics, unavailable tracker and sync timestamp handling, authentication, and existing tracker deduplication using synthetic readings.
2. Add read-only report builder and GET route using one existing `report_reader(today, "goals", 30)` call, existing `sync_status`, no-store and session safeguards; no writes.
3. Render compact mobile coverage, recent date values, and missing data guidance. Parent adds dashboard/report/Health navigation and route registration.
4. Run focused tests and real loopback HTTP flow, then full regression in combined checkout. No live data, external calls, commit, or deployment until parent/user approvals.
