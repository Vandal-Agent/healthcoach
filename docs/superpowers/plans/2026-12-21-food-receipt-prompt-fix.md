# Fix plan
1. Reproduce sticky reply and /menu rejection in Telegram update tests.
2. Replace ForceReply with a temporary amount conversation that restores previous navigation on completion or cancellation. Guard legacy replies and explicitly route slash commands.
3. Run complete existing tests and new regressions for no force reply, plain amount, stale reply, cancel, menu and target switching. No production changes until separately approved.
