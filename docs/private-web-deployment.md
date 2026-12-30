# HealthCoach private mobile web app — release checklist

The default remains the current Telegram bot. The new UI is **disabled** unless
HEALTH_PRIVATE_WEB_ENABLED=1 is explicitly configured. No API keys or live data
are required for the synthetic preview:

`python -m scripts.private_web_preview` (loopback port 5080, disposable data).

## Before enabling

- Confirm server's existing proxy, HTTPS certificate, DNS, firewall, and an unused
  port 5080; identify the dedicated private hostname. Do not put the UI on the
  existing public webhook listener. Do not route this page through a public
  CDN cache. If using an access gateway, restrict it to the owner.
- Use a tested virtualenv with pinned Waitress. Production's separate loopback
  Waitress listener runs in the existing HealthCoach service process so it
  shares Telegram mutation and health-row locks. No second scheduler or
  Telegram poller. Existing webhook remains unchanged.
- Set the four private-web variables in a restricted systemd environment file:
  HEALTH_PRIVATE_WEB_ENABLED=1, HEALTH_PRIVATE_WEB_HOST, HEALTH_PRIVATE_WEB_SECRET
  (random 32+ characters), HEALTH_PRIVATE_WEB_PASSWORD_HASH (Werkzeug scrypt).
  Never put plaintext passwords or secrets in git, chat, or logs.
- The proxy must forward the dedicated host and overwrite (not trust client)
  X-Forwarded-Proto with https. Only the loopback proxy is trusted by Waitress.
  Verify HTTP requests cannot access private data, invalid hosts fail closed,
  login redirects without private data, cookies are Secure/HttpOnly/SameSite,
  and proxy/CDN do not cache responses. No service worker caches health data.
- Verify the Apple Health Shortcut does not overwrite Food Ledger nutrition in
  the Tracker; check shared locks and that no other processes write the ledger
  independently. Review any direct server maintenance before concurrent use.
- Back up both databases, review deploy steps, then approve and enable. Verify
  Telegram is active, inspect listener binding, authenticate privately,
  verify today/yesterday totals and then test an exact log/edit/delete
  including Tracker sync. Remove the test entry. Do not expose credentials.
- Rollback: turn flag off, remove dedicated proxy route, restart the service;
  the ledger is shared and existing records remain intact.

A preview pass is not production verification.

## Food logging bundle (Dec 24)
- Install the updated pinned dependencies in the existing HealthCoach virtualenv
  before restarting; image decoding uses Pillow. It does not require a second
  service, API key, paid Cloudflare plan, or new tunnel. The automatic web
  preview uses the already-configured OpenAI automatic-photo provider.
- The server must keep photo upload bounded. Only authenticated photo requests
  may use the larger route-specific size cap; images are normalized and stripped
  of metadata before one provider call. Keep preview data private; don't test
  using real personal data or make a paid API call during automated tests.
- Favorite operations only modify the shared shortcut list. Verify new favorites
  are available both from the web and Telegram and no meal was logged during
  management. For photography, verify login, preview without writing, then
  confirm a real entry only if intended.
- The service can need more than four seconds after restart on the small
  production droplet. Poll loopback readiness for at least 60 seconds before
  rolling back, verify /login returns 200 and an unauthenticated protected route
  redirects to login. Never print the tunnel token or environment credentials.

## Pantry / Library / Recipes bundle
- Reuses the active private web listener, shared Food Ledger and existing Pantry,
  Food Library and Saved Recipe data. No dependency or proxy changes are needed.
- Test with disposable data: add a manual food, link to Pantry, change category,
  edit nutrition and confirm the old logged entry stays unchanged. Remove the
  Pantry item without deleting its Food entry. Review archive warnings for linked
  foods. Create a recipe from complete saved nutrition, review its per-serving
  estimate, edit the recipe, and confirm historic logged values are unchanged.
- Before production release, verify both backups and the 60-second readiness
  probe for the existing HealthCoach service; confirm authenticated Pantry,
  Food Library and Saved Recipes navigation on the phone. Avoid test writes to
  real nutrition records unless the owner intends them.

## Reports and repeat logging bundle
- The existing private web and Telegram process share the same database and
  authentication boundaries. Reports are read-only and use bounded recent
  Tracker history with Food Ledger nutrition. No new dependency or AI call.
- In the disposable preview, check report navigation, completed-day dates,
  missing readings and weight history. Verify the repeat review identifies the
  exact source/target dates, meals, portions and totals; copy into an empty
  target meal and check the original day is unchanged. A second confirmation
  must fail rather than add duplicate entries. Typed input only offers local
  food suggestions and a confirmed amount; unknown foods are not guessed.
- On the server, back up both databases and allow the usual 60-second private
  listener readiness check before deciding whether to roll back. Test reports
  read-only first; only confirm a food entry that the owner actually ate.

### Restaurant Coach
The Food tools and per-meal Add screen link to Restaurant Coach. Saved restaurant
records and day-goal comparisons are local, no API. The optional online search
and menu photo buttons use the existing HEALTH_AUTO_PHOTO_PROVIDER=openai and
HEALTH_OPENAI_PHOTO_API_KEY setting; no new environment file or key. Online
search is deliberately initiated by the user (at most two web tool calls per
request, and one menu photo analysis per scan). No health metrics are submitted
to search or photo analysis; only a restaurant name/location or sanitized
menu image. Results are advisory, not logged, and only actual HTTPS search
citations are displayed. Published/printed nutrition may be missing; never
fill missing values with estimates. Saved-food logging uses the existing exact
meal/date/serving and replay protection. No database migrations or service
changes. Test free lookup and then one real restaurant lookup/photo after deploy.

## Dated scale measurements and secure shortcut migration (both accounts)

- The approved Daily Sync copy sends four optional JSON **Text** fields: `lean_body_mass_lb` (lb), `lean_body_mass_measured_at` (ISO 8601 with time and zone), `body_fat_percent` (%), and `body_fat_measured_at` (ISO 8601 with time and zone). Use the sample's Start Date, not Current Date. An absent sample is `missing` for both fields. Read at most the latest sample in the past 30 days; keep manual weight and sleep unchanged. For the on-phone preview, Show Content then Stop This Shortcut must come before Get Contents of URL. Remove those temporary test actions only after the authenticated endpoint is ready.
- First bring both accounts to this verified shared code commit with their existing separate configuration and verified backups. Do not copy either account's database, env file, sheet or token to the other. The new `Body Composition` tab is created only on a valid authorized sample, in that account's own Health Tracker. The existing monthly tracker and diary schema are unchanged. No extra AI request. Latest readings and 30-day changes appear on Health, not leaderboard; repeated readings are not duplicated. Scale estimates are private and descriptive.
- For Tracy only, add a fresh independent `HEALTH_SYNC_TOKEN` (random base64url 32–128 chars, distinct from app secret and Trish's token) to her private web environment. Keep `HEALTH_LEGACY_WEBHOOK_DISABLED=0` for the staged migration. Never show the token in screenshots, email, repository, chat, or command history. Trish's existing token/env remain unchanged. The shared private web listener opts into the bearer-protected `/webhook` only when configured. Both still require the existing app passwords and Access for all private web pages.
- On Tracy's existing Cloudflare Access app, add only the exact `/webhook` public path exception, not a wildcard or broader bypass. Existing tunnel route stays loopback 5080. First verify local authenticated route with synthetic non-writing negative probes (unauthenticated POST = 401, incorrect token = 401, authenticated malformed/empty JSON = 400; no health rows written). Verify the same external statuses over HTTPS and that dashboard remains behind Access. Repeat negative checks on Trish's distinct hostname, including a cross-account token rejection. Never send synthetic health records to a production spreadsheet.
- In the test Daily Sync on Tracy's own phone and separate copy of Heart Sync, change only the endpoint to `https://healthcoach.tcpbotlab.com/webhook` and set header `Authorization: Bearer <Tracy's unique token>` locally, not in a shared link. Once she agrees and results are ready, run manual sync with her real readings and verify the correct sheet, actual measurement dates, Health card and sync diagnostic. Verify Heart Sync independently; no legacy disable until both work and device automations point to the validated copies. Original shortcuts remain as rollback while testing. For Trish, create sanitized copies **without Tracy's URL, tokens, sample values or personal identifiers** and use `https://healthcoach-trish.tcpbotlab.com/webhook` with her own local token; grant Apple Health read permissions on her own iPhone and check both correct sheet and unchanged Tracy records.
- After successful cutover and explicit approval, set `HEALTH_LEGACY_WEBHOOK_DISABLED=1` in Tracy's config, restart only her HealthCoach service, and verify the direct legacy endpoint rejects POST (401) while both secure shortcuts and web app work. If the port is still externally exposed, review closing that ingress separately after confirming no other consumer. To roll back the cutover use the config backup and prior shortcuts; do not remove or overwrite body readings. Keep old direct endpoint disabled once migration is verified. Keep the app private, with the exact webhook exception enforced by bearer auth.

## Previous-day activity sync (both accounts)

This uses the existing authenticated HTTPS /webhook and each account's own
token. No new server port, Cloudflare bypass, secret or configuration is
required. Leave both current Daily and Heart Sync shortcuts intact.

After the shared test branch is deployed and HTTPS auth/empty payload
checks pass, create a separate "HealthCoach Yesterday Sync" Shortcut on
each phone. For a phone in Pacific time:

1. Get Current Date. Find the start of today (local midnight), then subtract
   one **calendar day**, not 24 elapsed hours, to get yesterday's midnight.
   Format yesterday as custom `yyyy-MM-dd` (calendar year, not week-year).
2. Copy the activity calculation blocks from that person's working Daily
   Sync. Change the sample window to yesterday's start inclusive and today's
   start exclusive. Retain the correct account's Apple Watch/source filters
   and units. Steps use count, exercise minutes use minutes, active/resting
   energy uses kcal; compute total calories using the same active + resting
   calculation, only when its inputs are present. Do not sum overlapping
   sources and do not send today's data.
3. Check that each query actually returned samples before using its total.
   Omit fields with unavailable data or use the text `missing`. Do not
   turn an empty query into zero; explicit zero is allowed for steps, active
   calories or exercise minutes when supported by a reading. If queries
   stop because the phone is locked, rerun after unlocking; do not invent
   values or replace existing data with blanks.
4. Use Show Content for a local preview of the formatted date and four
   totals, followed by Stop This Shortcut while testing; do not show the
   token. Once verified, remove these test actions and use the same POST
   JSON Get Contents of URL action as that account's working Daily Sync.
   Include only these keys: `activity_date` (text), `steps`,
   `total_calories`, `active_calories`, `exercise_minutes`. No weight,
   sleep, nutrition, heart or body-composition data. Each account's own
   existing HTTPS URL and Authorization bearer header only. Never copy
   a shortcut containing the other account's token through a shared link.
5. Run manually with real readings; confirm responses identify yesterday
   and only the sent fields. In Health > Apple Health Sync Check, confirm
   Previous-day activity sync has the correct date and status; compare
   with yesterday in Apple Health and with the existing spreadsheet row.
   Today's activity, manual sleep/weight, food/protein and heart readings
   must be unchanged. Run again to confirm totals are replaced, not added.
   Do both accounts independently.
6. Once manually verified, create a daily Time of Day automation for
   around 1:15 AM Pacific (Run Immediately), before the morning recap.
   Check each phone's first real unattended run. If Health access is
   unavailable locked, retry after unlock that morning. Do not assume a
   notification proves data was saved. While traveling outside Pacific,
   verify the date and day boundaries before running; the server rejects
   any date other than yesterday Pacific. Previous-day sync does not
   update the current-day sync timestamp.

Rollback: stop the new automations; keep the original two shortcuts
unchanged. Reverting the code need not undo genuine activity totals.
