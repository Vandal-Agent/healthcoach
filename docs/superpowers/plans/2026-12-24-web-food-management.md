# Web management implementation plan

1. Isolated development from verified production tree ac2079c94c26f4ca336521b9a279b23fc0d85839.
2. Build and test Pantry and Food Library routes/templates using shared food/pantry records; verify bounded validation, safe archive/removal and historical preservation.
3. Independently build and test Saved Recipes routes/templates using frozen ingredient versions and the existing food ledger; verify quantity validation, confirmation, replay and stale protection, and historical preservation.
4. Register both route groups in the existing private app, keep navigation compact on mobile, and run integration tests plus complete test suite on disposable data.
5. Review diffs, test actual login and both feature entry points in the isolated app. Await approval before saving remote test branch, then separately before deployment with verified database backups and readiness polling.
