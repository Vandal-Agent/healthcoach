# Add saved favorites implementation
1. Add Telegram entry-point tests covering library and Pantry lookup, default amounts, duplicate prevention, missing/archived records, cancellation, and no ledger/sheet mutation.
2. Add the Manage Favorites action, shared saved-food search and validated meal-specific save using the existing ledger function. Keep stable selected IDs and existing navigation state.
3. Run targeted tests and full suite, compile, check diff; save isolated branch only after approval. Deploy only after precheck and verified database backups.
