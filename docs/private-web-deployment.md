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
