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
