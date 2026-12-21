# Automatic Photo Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan.

**Goal:** Detect clear food-photo types automatically and immediately show a read-only preview.
**Architecture:** Use one typed Gemini response in food/menu_photo_advisor.py. Validate with the same validators as the manual flows and pass the resulting payload into existing Telegram routes in app.py rather than reading again.
**Tech Stack:** Python, Gemini, Pydantic, Flask, Telegram, unittest.
**Spec:** docs/superpowers/specs/2026-12-20-automatic-photo-preview.md

## Global constraints
- No changes to config, model, data formats, service, billing plan, or setup.
- Explicit photo intentions and existing requested photos bypass automatic classification.
- Never save or log from automatic detection.

## Review focus
- Check one API invocation and fail closed on unknown type, multiple readings or incomplete payload.
- Check barcode validity, missing label values, and valid meal ranges before preview.
- Keep the same photo available to the manual chooser; do not guess.
- Keep existing review/confirmation before saves and logs; do not override a newer conversation.

### Task 1: One request, validated routes
- [ ] Add failing Telegram workflow and Gemini-reader tests to tests/test_automatic_photo_preview.py.
- [ ] Verify failures from the missing behavior and no external calls from tests.
- [ ] Implement analyze_automatic_food_photo and shared validators in food/menu_photo_advisor.py.
- [ ] Wire existing barcode/meal paths and preview-only label route in app.py; retain the chooser.
- [ ] Run targeted tests, the full unittest suite, and git diff --check. No commit, push or deploy without approval.
