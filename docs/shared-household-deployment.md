# Household catalog deployment (both accounts)
Deployment is intentionally opt-in. Without the environment flag and an offline
migration, both accounts behave exactly as before. The code alone does not
combine them.

## Precheck
Read /home/vandal/BOT_SYSTEM.md and verify both deployed code revisions, service
users, configuration sources, memory and disk. This change belongs to
HealthCoach, not Cloudflare or Google Sheets. Keep both unique tokens, passwords,
Sheets, data directories and other credentials unchanged.

1. Verify the shared-catalog test branch, both private food DB and memory DB
   backups, and separate code/config rollback snapshots. Stop both HealthCoach
   services before staging; ensure no other program is writing these SQLite DBs.
2. Use the new checked-out source and the existing venv to stage three copies
   into a NEW root-private output directory:
   `sudo /home/vandal/bots/healthcoach/venv/bin/python scripts/stage_household_catalog.py --primary /home/vandal/bots/healthcoach/data/healthcoach_food.db --secondary /var/lib/healthcoach-trish/data/healthcoach_food.db --output /root/healthcoach-household-stage-UNIQUE`
   Run from the verified new source tree. This command does not change either
   input. Conflicting identities, nutrition, recipes, or pantry organization
   stop the merge. Review only the relevant reusable food records; never dump
   either private database or automatically prefer an ambiguous record.
3. Confirm the staging outputs pass integrity checks, preserve diary row
   counts and exact calorie/macronutrient totals, and contain no private
   quick-calorie records in catalog.db. Install primary.db and secondary.db
   into the respective existing locations preserving their original ownership
   and restrictive permissions. Check for SQLite WAL/shm/journal files and stop
   if unexpected; do not discard a pending journal blindly. Keep the originals
   backed up. Refresh browser pages after migration because Trish's internal
   catalog IDs may change; logged quantities and nutrition snapshots do not.
4. Create dedicated Linux group `healthcoach-household` and directory
   `/var/lib/healthcoach-household`, root:healthcoach-household, mode 2770.
   Install ONLY the staged catalog.db there, root:healthcoach-household mode
   0660. Do not copy any personal DB or credential into the shared directory.
   Give both service processes `SupplementaryGroups=healthcoach-household`
   using separate systemd drop-ins. Add
   `ReadWritePaths=/var/lib/healthcoach-household` to Trish's existing service
   sandbox (do not disable ProtectHome/ProtectSystem). Verify both service
   identities can read/write catalog.db and create SQLite sidecars. Keep
   personal directories and credentials inaccessible to the other user.
5. Set `HEALTH_SHARED_CATALOG_PATH=/var/lib/healthcoach-household/catalog.db`
   in the existing primary private-web and Trish env files without printing
   their contents. Install the verified new code for both services, reload
   systemd, restart both, independently verify listeners, login, consented
   Food Library search and secure webhook isolation. Existing pantry and
   recipe mutations are shared; private diary and favorites are not.
6. Install and enable the household backup timer and run its backup service
   once. Verify a three-database generation under root-private
   /var/backups/healthcoach-household. Existing individual backup timers stay
   enabled. Update BOT_SYSTEM.md with deployed commit, shared catalog path,
   group, environment flag and backup timer after success.

## Failure and rollback
On any failed staging or deployment check, do not continue. Before reopening
the applications, restore both pre-migration private DBs, code and env/drop-in
backups together; leave shared files quarantined. After real post-deployment
logging, restoring pre-migration copies would lose new entries. Do not do so
without fresh verified backups and an explicitly approved recovery plan.

The catalog tracks a pending update durably before a local commit. If
interrupted, the originating account's next connection finalizes it if its
local revision committed, or discards the pending update if not. The other
account refuses catalog operations until recovery; it cannot open the
originator's private file. Restart that originating service if recovery is
needed, not both databases. Do not delete pending metadata manually.
Restore only a coherent three-database backup generation (and restore the
independent memory databases separately if necessary). A stale mirror will
refresh from the matching catalog. A mismatched or older catalog fails closed.

Shared database fields are explicitly allowlisted. A future schema change
must review the list and migration before enabling household sharing.
