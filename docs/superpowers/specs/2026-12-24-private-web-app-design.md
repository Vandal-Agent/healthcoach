# Private HealthCoach mobile web app (first release)

Goal: give Tracy a clean home-screen dashboard for her personal use, with the existing HealthCoach server and data as the source of truth. Keep Telegram and Apple Health Shortcut unchanged. No new paid hosting, no App Store or other users in this release.

## Approaches
- Hosted standalone website with duplicate food records: simple UI, but would create a second source of truth and require exposing private records. Reject.
- App within the public existing webhook listener: reuse code, but risks exposing the new interface through the webhook port. Reject.
- Separate loopback-only web listener using existing Python/SQLite modules and a private HTTPS reverse proxy, recommended. No second Telegram or scheduler instance; reuse shared health/nutrition behavior. Establish safe synchronization for writes before enabling them live. Reuse existing DigitalOcean host subject to server precheck.

## First release screens
- Home: selected day (Today or Yesterday), calorie/protein progress using saved goals; actual meal entries and subtotals, missing values clearly marked; Apple Health metrics with last sync timestamp, not fabricated zeros.
- Log Food: choose meal, favorites or saved-food/Pantry search, quantity and explicit confirmation. Add, edit exact entry amount/meal, and confirmed delete; refresh immediately; use the same immutable nutrition history and ledger as Telegram. No API provider change.
- Pantry/Library: search and inspect saved food nutrition; no batch cleanup in first release.
- Mobile-first, large controls, no address bar when installed as web app; Home Screen icon + manifest. Desktop layout adapts. Keep photo tools and deeper charts/restaurant coach for later releases rather than duplicate incomplete flows.

## Privacy, correctness and deployment
- Private one-person sign-in: only Tracy; prefer an email allowlisted access gateway on an existing domain if available, with protected server-side application session and CSRF protection; otherwise strong independent login with securely stored password hash. No credentials or private medical records in source, client cache, URL, logs, or public preview. HTTPS required in production; listener only on loopback, no direct public route, no open CORS. Fail closed if auth unavailable; authenticated responses no-store. No health data service-worker caching.
- Use synthetic test fixtures and isolated SQLite only for development. No actual health data in preview. Tests for authentication/authorization, CSRF, invalid requests and dates, missing data, cross-day ID handling, duplicate submissions, preservation of old versions, correct totals, and existing Telegram tests. Shared ledger writes, existing spreadsheet synchronization and cross-process concurrency need verification before live mutation.
- Separate loopback listener, sharing the existing service process and locks rather than a second bot process; opt-in configuration, read-only precheck of current proxy and HTTPS domain, backup both databases, document and approve setup changes; no changes to live services/configuration until deployment approval. Do not expose any health data on a public endpoint. Keep existing Telegram functionality and allow rollback by disabling private interface.
