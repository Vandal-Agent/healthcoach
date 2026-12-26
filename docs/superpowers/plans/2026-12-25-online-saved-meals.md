# Online food and saved meals implementation plan
- Build two independent modules and feature tests from the deployed weekly coaching version. Online search uses existing provider results and safe review/confirmation; saved meals use persistent additive storage and atomic Food Ledger writes.
- Register both modules with the existing Private Web protection and mutation hooks, add context-preserving navigation from log food and dashboard, and verify no extra dependencies or configuration.
- Verify focused provider/storage/route tests and full suite plus synthetic authenticated HTTP smoke flows. Do not touch live data. Hold commit and deployment until user approval, with verified DB backups.
