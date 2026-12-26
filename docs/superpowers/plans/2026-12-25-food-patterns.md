# Implementation plan
- Test and implement atomic review fingerprints, exact completed-date storage, expiry after diary changes; integrate Telegram existing Nothing missing callback and optional past-day web action with CSRF/token/lock.
- Reuse bounded ledger read in web reports; keep missing nutrients and empty days excluded. Create deterministic 28-day pattern analysis with coverage and minimum group counts, explicit no-causation caveat and weekday/weekend labels.
- Add Reports navigation, linked dates for incomplete days, safe GET/POST paths, no additional data calls. Test synthetic auth/sync and stale binding, real HTTP sample flow and full regression suite. Hold commit and live deployment for approval.
