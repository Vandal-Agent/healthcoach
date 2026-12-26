# Live barcode scanning implementation

- Verify and vendor pinned official offline decoder with license and hashes.
- Add scanner screen inside existing authenticated online lookup routes, clear manual fallback and date/meal display.
- Process local camera frames using decoder hints; release camera on every exit and on late permission after cancellation. No automatic lookup.
- Validate barcode length, format and checksum on client/server; expand UPC-E entered manually and safely reuse explicit provider lookup.
- Test synthetic image fixtures in actual local decoder, lifecycle mock, Flask route auth/CSRF, date binding, malformed barcode rejection and existing lookup behavior. Real device test remains after deployment.
