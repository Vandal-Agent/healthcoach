# Weekly coaching implementation plan
- Test a pure shared coaching builder for complete/partial/missing data, valid zeros, missing saved goals, goal hits and measured changes.
- Reuse existing seven-day read-only report and Food Ledger readers; render the review as a new Reports section/view, with date range and clear coverage. Test authenticated real route and no mutations.
- Replace the legacy Telegram weekly message's stale nutrition/goal scoring with the same shared review; preserve the weekly schedule, chat and keyboard behavior. Test one send, date bounds and source unavailability.
- Run full regression suite and authenticated synthetic HTTP smoke; hold commit and deployment for Tracy's approval.
