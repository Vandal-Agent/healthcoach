# Opt-in Web Push Implementation Plan

**Goal:** Add private, device-specific opt-in, opt-out and test-only push notifications in Settings.

**Architecture:** A dedicated private web module uses the authenticated per-instance database, independent VAPID credentials and validated Web Push transport. A same-origin service worker displays a generic message and opens the app; a Settings page controls subscription state.

**Spec:** docs/superpowers/specs/2027-01-02-web-push-notifications-design.md

- [x] Write route tests for private Settings, HTTPS/CSRF, missing configuration, enrollment, same-device test, account isolation, endpoint/key validation, rate limit, opt-out and expired sends. Confirm red.
- [x] Implement configuration, private encrypted storage, current-device routes and transport; implement settings link and searchable navigation. Confirm focused tests green.
- [x] Write service worker and settings JS tests for explicit gesture, unsupported state, payload, no private caching, click target, opt-out and transport errors. Confirm red then implement browser code.
- [x] Document safe deployment and independent key generation without printing credentials. Verify dependency installation on the isolated test environment, focused tests, full Python and JavaScript suites and diff (1100 Python tests, 120 subtests, five JavaScript suites passed).
- [ ] Stop before commit or deployment for user approval.
