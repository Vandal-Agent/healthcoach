# Previous-day activity sync Implementation Plan
> Use test-driven development, isolated branch; commit only after Tracy's approval.

**Goal:** Preserve late-night steps and burn in their correct completed day.
**Architecture:** Separate date/field validation and targeted sheet update; existing secure webhook dispatches dated activity independently from today's sync. Separate private status marker.
**Tech Stack:** Python, Flask, gspread, existing private web runtime.
**Spec:** docs/superpowers/specs/2026-12-30-yesterday-activity-sync-design.md

## Tasks
1. Test real private endpoint with fake Sheet and fixed Pacific time; new year, month boundary, duplicate retry, absent row, zero, missing, malformed, unknown keys, legacy/wrong token/foreign host, storage failure; assert no today or other-field mutation.
2. Implement activity-only helper and dispatch; verify targeted tests RED then GREEN. Test marker partial union and private diagnostics without updating current marker; implement status, verify old route and diagnostics tests.
3. Document Shortcut setup and limitations (calendar date, midnight bounds, count samples before summing; no blank-to-zero, same own token; confirm both phones independently, retry after unlock); full Python suite and existing JS tests. Review diff; wait for commit and deployment approval.
