# Implementation

1. Add web route regression tests using synthetic sheet rows and temporary Food Ledger; confirm missing route failure.
2. Register the Progress view and 7/30/90 selection using existing read-only report infrastructure and patch only the 90-day adapter to combine three in-memory report windows.
3. Prepare normalized SVG geometry from completed-day records, preserve missing/partial markers and exact-date table; show sparse weight trend only on sufficiently observed dates.
4. Verify authenticated report rendering, sheet/ledger call counts, prior calendar boundaries, sparse/partial data, and unavailability; run existing web tests and smoke test the actual HTTP entry point with synthetic preview.
