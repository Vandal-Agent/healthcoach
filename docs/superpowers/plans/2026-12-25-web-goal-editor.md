# Web goal editor implementation plan
- Test read-only authenticated goal edit and create, preview using recorded positive completed burn days and latest weight, invalid inputs and missing data, confirmation and replay/staleness.
- Implement exact goal/calculation snapshots and one transaction for the existing goal tables. Register editor using existing auth/CSRF/one-use bindings, shared lock and existing report reader; recheck input at confirmation. Preserve previous calculations and food ledger.
- Provide configurable meal split preview (daily midpoint, 130g protein) and settings prefill, explicit save only. Test real HTTP with synthetic data and run full regression suite. Hold commit/deployment for approval.
