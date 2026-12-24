# Web Reports implementation
- Add private Flask route tests with synthetic Tracker rows and isolated Food Ledger entries; verify dates, duplicates, missing values, eligible food averages, goals/heart history, source failures and authentication.
- Build independent report registration and lazy reader in private_web_reports.py; reuse existing read-only Tracker builders, one bounded Ledger snapshot read, existing goal getters.
- Create reports.html with mobile-friendly navigation, recorded counts, explicit source/completeness caveats and private inline SVG weight history.
- Root connects optional report_reader in app factory and runtime and adds navigation. Execute focused and full web regression tests before deployment.
