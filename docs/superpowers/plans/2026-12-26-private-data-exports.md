# Private data export implementation

- Add output routes under existing reports auth/CSRF. Validate dates/format; only read data upon explicit POST.
- Create bounded read-only snapshot food CSV. Add formula injection handling, date-based attachment filename, and print summary.
- Extend existing health reports reader with one explicit export range read and 30-day chunks. Preserve missing and explicit zero semantics.
- Test actual Flask entry point on synthetic data: no GET fetch, auth/CSRF, bounds/today, fixed nutrition snapshots, CSV injection, no wellness feature exposed, tracker errors, print, prior-day record selection and one tracker read. Run existing report test suite.
