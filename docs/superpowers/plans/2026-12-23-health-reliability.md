# Health reliability implementation plan
**Goal:** Accurate health reports and sleep protection, plus independent successful Apple Health sync time.
**Architecture:** Validate raw tracker measurements centrally in app.py; propagate missing values to reports/coaching, preserve legitimate activity zeros. Protect existing valid sleep during sheet merge. Record only the last successful health webhook timestamp atomically in its own file, shown in today's overview/detailed report.
**Spec:** docs/superpowers/specs/2026-12-23-health-reliability-design.md
- [ ] Write tests for blank/invalid readings, legitimate zero activity, zero/invalid sleep, manual and automatic sleep, old sleep history, sync state after real webhook success/failure/empty payload, stale or absent marker, same totals in both views. 
- [ ] Run tests and inspect failure. Implement measurement validators, adjust daily and weekly consumers and sheet merge, add last-sync timestamp storage and display. 
- [ ] Run targeted and full unittest suite, py_compile and git diff --check. Do not commit or deploy pending approval.
