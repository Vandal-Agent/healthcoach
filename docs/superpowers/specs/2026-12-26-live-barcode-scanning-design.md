# Live package barcode scanning

Open Scan barcode from a meal/date or the food logging screen. Start camera is explicit, rear camera preferred, secure context and device permission required. The video is inline and muted; downscaled grayscale frames are decoded in the browser using self-hosted ZXing, with at most one attempt every 300 ms. No live camera frames, images or device identifiers are uploaded. Stop camera, page hide/background, disconnection, errors, successful detection and form submit release all video tracks. Late permission resolution after stop also releases its tracks.

Camera scanning recognizes UPC-A, EAN-13 and EAN-8. UPC-E is supported through manual entry and explicit format selection, expanded to UPC-A and checksum validated. The pinned upstream decoder does not reliably decode UPC-E in the fixture test, so this is not advertised as live camera capability. Manual input is available if camera is denied/unavailable; existing photo upload is linked when enabled.

The scanned text fills a visible field. Nothing is looked up, saved or logged until the user verifies printed digits and explicitly submits the existing online search form. The server validates format and checksum independently and reuses existing auth/CSRF/action tokens and date/meal-bound review and confirmation. Native BarcodeDetector is not required (limited browser support). No new API/fees or Python dependencies.

## Vendored decoder

- @zxing/library 0.21.3 official npm release, repository https://github.com/zxing-js/library
- Registry archive https://registry.npmjs.org/@zxing/library/-/library-0.21.3.tgz
- Registry and independently calculated SHA-512 integrity: sha512-hZHqFe2JyH/ZxviJZosZjV+2s6EDSY0O24R+FQmlWZBZXP9IqMo7S3nb3+2LBWxodJQkSurdQGnqE7KXqrYgow==
- Unmodified package umd/index.min.js (336,008 bytes), SHA-256 d7cc8f69dd70bdcf3ac00c9ae572bf2acb9f4132ba379c72df842e4db918652d
- Full official package LICENSE adjacent to bundle (Apache 2.0 and bundled notices, including MIT); no CDN or runtime npm dependency.
- Compatibility reference: https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia and https://developer.mozilla.org/en-US/docs/Web/API/BarcodeDetector (native detection not Baseline). Camera hardware on iPhone was not available in development; fixture decoding and mocked lifecycle verified, real phone check required.
