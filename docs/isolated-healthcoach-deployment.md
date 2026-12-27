# Isolated HealthCoach deployment (second account)
Same versioned source and feature set; separate process, Linux user, data files, backups, login/session secret and spreadsheet credential. This is a separate release of the same repository, not a fork. The existing Tracy service is unchanged. Future upgrades should test and deploy the same commit to each account; do not blindly copy data or environment files. Until both accounts approve specific sharing, there is no cross-account leaderboard. A first rollout requires separate explicit approval.

## PRECHECK and staging
- Owner HealthCoach; new unit `healthcoach-trish.service`, backup service/timer, root-owned /opt/healthcoach-trish release and virtualenv, private /var/lib/healthcoach-trish, root-only /etc/healthcoach-trish.env and /etc/healthcoach-trish/google.json. Confirm current vendor instructions/BOT_SYSTEM.md, actual memory margin and free loopback port; snapshot original DBs and system document before changes. No other units restarted. Record this independent account/service in BOT_SYSTEM.md after verification. Existing account keeps its current settings and code until separately approved.
- Review exact branch/commit, use an allowlisted source release (Python modules, web_templates, web_static, requirements, scripts needed for backup; not tracked historical key/cert files or .env, data directories or mutable logs). Provision a dedicated non-login, non-sudo Linux account. Root-owned release files and venv readable/executable by this account, not writable. New StateDirectory is private to that service identity; do not copy the first account's DB files, personal goals, favorites, or recipes. If importing a food catalog is desired later, seek explicit permission and use a curated nonpersonal set.
- Install dependencies in dedicated venv. Keep separate credentials through systemd LoadCredential (source root-only; never paste keys or passwords in chat, terminal history, or Git). Move/copy the already verified separate private key securely; verify its mode 600, service-account email and exact spreadsheet ID using a read-only metadata probe under the intended credentials. The service must not have access to Tracy's home, original env, DB, or backup files. Keep Google Sheet restricted and shared to only Trish's own service account. Verify Trish agrees before real health ingestion.
- Use fresh random separate web session secret, password hash (secure prompt; no plaintext in env), independent bearer token, unique host and port. Do NOT inherit /home/vandal/.env, the original web config, or original Telegram credentials. The runner refuses missing isolated data or authentication configuration. Only enable separately approved API providers with distinct restricted key(s) scoped to the same billing project if desired. No AI request at startup.

## Required environment (example values are placeholders)
```
HEALTH_INSTANCE_MODE=isolated
HEALTH_INSTANCE_ROOT=/var/lib/healthcoach-trish
HEALTH_GOOGLE_SERVICE_ACCOUNT_EMAIL=<Trish's verified service account email>
HEALTH_GOOGLE_SHEET_ID=<exact second spreadsheet ID>
HEALTH_PRIVATE_WEB_ENABLED=1
HEALTH_PRIVATE_WEB_HOST=<dedicated hostname>
HEALTH_PRIVATE_WEB_PORT=5081
HEALTH_PRIVATE_WEB_SECRET=<new random 32+ character secret>
HEALTH_PRIVATE_WEB_PASSWORD_HASH=<separate scrypt password hash>
HEALTH_SYNC_TOKEN=<separate random base64url 32+ character token>
HEALTH_TELEGRAM_ENABLED=0
HEALTH_DAILY_PROTEIN_GOAL_G=<Trish's chosen whole gram target>
```
The unit supplies HEALTH_GOOGLE_JSON_PATH from LoadCredential. Optional USDA and AI keys go in this dedicated root-only environment, never use the original bot's full environment. Keep Telegram off until Trish has her own bot token and private chat ID; then set HEALTH_TELEGRAM_ENABLED=1 and only her HEALTH_TELEGRAM_TOKEN and HEALTH_CHAT_ID. No scheduler runs otherwise. Her weight goal and calorie range remain blank until she sets them; scoring references are editable in her private app. Steps/sleep score defaults are configurable there. The code does not copy Tracy's goals.

## Routing, privacy, and readiness
- Bind only 127.0.0.1:5081 (or dedicated unused configured port). Do not expose a new public port. Dedicated Cloudflare hostname, existing tunnel, Access restricted to Trish's consenting account, HTTPS. App session cookie is host-only, distinct signing secret, no cross-domain cookie. No public health pages or caching.
- For phone sync authorize exactly POST /webhook via its separate high-entropy bearer header. If Access requires browser login, use a separate appropriately scoped Cloudflare service-token policy for this exact endpoint, or narrowly bypass Access ONLY for the exact /webhook path with app bearer enforcement. Never bypass broad paths or private page access. Do not expose sync credentials in URLs or logs. Verify wrong host, HTTP, absent/wrong token, GET, malformed or oversized JSON reject without touching Sheets. No session cookie can authorize sync; token cannot authorize other pages. Nutrition stays ledger-owned; shortcut health values go only to Trish's sheet. Do not enable either user's old shortcut on the new endpoint before successful validation.
- Before routing, verify local service active, correct loopback port/host and HTTPS forwarded header, /login 200, private dashboard 302 without login, unauthorized POST /webhook 401. Run the isolated backup service once and verify both databases; enable timer after confirming. With synthetic fixtures, verify independent auth/data, then test with Trish on her own phone. Do not log a real or test food or health value without her consent. Confirm Tracy's existing app and other services remain active. Sample memory and swap during testing and after typical use.
- Rollback: remove only the new hostname/Access route, stop only healthcoach-trish.service and disable only its backup timer if needed. Keep her private data and backups; do not restore or modify Tracy's databases. Start the prior code independently if needed. Do not disable original OpenClaw startup without approval.
