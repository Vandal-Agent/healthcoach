# Competition implementation plan
1. Test pure scoring, calendar boundaries, capped weekly goals, versioned settings and peer snapshot schema. Build in local isolated branch without deployment.
2. Store checkoffs, versioned settings, explicit consent and finalized snapshots in the private food database (included by existing coherent backups). No cross-account writes. Record dated activity sync receipts per day in private persistent tracker state.
3. Render local and peer data over separate fixed authenticated endpoint; protect every mutation with existing CSRF/action binding, enforce date window and allowed IDs. Keep old scores and link only to new Competition. Add stretching plan, Tower automatic completion, optional own specific goals, completed-day review.
4. Verify mobile entry point, state isolation, opt-out/default privacy, reward gates, incomplete records, rollover and regression suites. Do not commit or deploy until Tracy approves.
