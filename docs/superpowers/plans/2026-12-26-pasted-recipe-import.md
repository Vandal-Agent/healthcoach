# Pasted ingredient recipe importer plan

- Add local parser for decimal, common fraction and Unicode fraction amounts, explicit common units, safe mass conversions and exact name/alias matching. Preserve original text.
- Add paste and resolve routes/templates and link in Saved Recipes. Require each line resolved or explicitly omitted before the existing editor. Never write during import.
- Test synthetic saved ingredients, alias/ambiguous/unmatched and unsupported amounts, bounded input, stale/tampered actions, exact final reviewed calorie calculation, replay and no diary mutation. Run existing recipe web tests.
