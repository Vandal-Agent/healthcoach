# Adaptive weight check-in implementation plan

- Test fixed completed-day windows, coverage, duplicates and invalid readings, goal pace and burn review suggestions, absent goal/tracker and no write paths.
- Implement pure analysis in food/adaptive_coaching.py; require both weight windows and latest burn coverage for trend-based suggestions.
- Add authenticated GET-only /reports/weight-check-in using the existing read-only 30-day progress reader and shared saved goal snapshot; render coverage, estimates and clearly review-only actions, then link from weekly coaching.
- Run focused synthetic tests and integrated HTTP checks; leave live deployment and commits for user approval.
