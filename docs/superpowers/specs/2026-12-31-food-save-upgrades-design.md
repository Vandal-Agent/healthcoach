# Food save upgrades

Tracy approved a test version of two food workflow improvements on December 30, 2026.

1. **Finish missing nutrition in Recipe Builder.** A barcode or online match with incomplete nutrition opens an editable package-label review inside Recipe Builder instead of asking the user to leave. Prefill valid provider values when known, require explicit review and completion of required fields; do not fabricate zero values. Cancel or validation failure keeps the existing recipe draft. A successful confirmation creates or selects a verified shared food definition and adds it to the ingredient picker, not the diary. Preserve existing recipes, portion controls, shared catalog rules, and request protections.
2. **Add meal favorites on save.** New-food and recipe save flows offer optional checkboxes for Breakfast, Lunch, Dinner and Snack. Allow any combination or none; leave all unchecked initially. Saving the food or recipe continues to work with no selections. Add chosen entries through the existing meal-specific Quick Log favorites mechanism, without duplication or removing existing favorites. Catalog definitions remain shared; favorites are private to the current account. No diary entry or nutrition history is created by saving a favorite.

Keep the existing web app and its security boundaries. No live changes until separate commit and deployment approvals.
