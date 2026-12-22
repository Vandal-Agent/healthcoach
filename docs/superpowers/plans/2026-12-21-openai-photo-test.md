# OpenAI automatic photo preview implementation plan

**Goal:** Exercise HealthCoach's current photo workflow with an opt-in OpenAI provider.
**Spec:** docs/superpowers/specs/2026-12-21-openai-photo-test.md
**Scope:** HealthCoach Telegram owns this change. food/menu_photo_advisor.py and food/openai_photo_reader.py are the production files; tests cover provider routing and previews. healthcoach.service is not restarted and its environment is not modified. Nothing else uses the new dedicated settings. No live database or system inventory update is required for the isolated work.

- [x] Add failing transport and routing regression tests for the label sample, barcode, meal, and missing provider credentials.
- [x] Add the one-request adapter and opt-in routing; preserve the printed fiber qualifier.
- [x] Run focused tests, a Telegram handler replay, the existing full suite and diff checks.
