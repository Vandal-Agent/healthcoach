import json
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from google import genai
from google.genai import types

from food import menu_photo_advisor as advisor

with patch("logging.basicConfig"):
    import app

from test_photo_intent import FOOD_ESTIMATE


LABEL = {
    "readable": True, "product_name": "Beans", "serving_description": "1/2 cup (130 g)",
    "serving_amount": 130, "serving_unit": "g", "calories": 110, "protein_g": 7,
    "carbohydrates_g": 20, "fat_g": 0, "fiber_g": 5, "sugar_g": 0, "sodium_mg": 140,
}


class AutomaticPhotoReaderTests(unittest.TestCase):
    def read(self, parsed):
        client = Mock()
        client.models.generate_content.return_value = SimpleNamespace(parsed=parsed)
        with patch.object(advisor, "get_client", return_value=client):
            result = advisor.analyze_automatic_food_photo(b"photo", mime_type="image/jpeg")
        client.models.generate_content.assert_called_once()
        client.close.assert_called_once()
        return result

    def test_real_sdk_encodes_the_request_and_parses_a_label(self):
        requests = []

        def handler(request):
            requests.append(request)
            return httpx.Response(200, json={"candidates": [{
                "content": {"role": "model", "parts": [{
                    "text": json.dumps({"kind": "label", "label": LABEL}),
                }]},
            }]})

        client = genai.Client(
            api_key="offline-test", vertexai=False,
            http_options=types.HttpOptions(client_args={
                "transport": httpx.MockTransport(handler), "trust_env": False,
            }, async_client_args={"trust_env": False}),
        )
        with patch.object(advisor, "get_client", return_value=client):
            result = advisor.analyze_automatic_food_photo(b"synthetic", mime_type="image/jpeg")
        self.assertEqual(len(requests), 1)
        self.assertEqual(result["kind"], "label")
        self.assertEqual(result["result"]["serving_amount"], 130)

    def test_complete_label_returns_one_validated_reading(self):
        result = self.read({"kind": "label", "label": LABEL})
        self.assertEqual(result["kind"], "label")
        self.assertEqual(result["result"]["fat_g"], 0)

    def test_ambiguous_or_missing_data_does_not_get_routed(self):
        for payload in (
            {"kind": "unknown"},
            {"kind": "label", "label": {**LABEL, "fat_g": None}},
            {"kind": "label", "label": {**LABEL, "serving_amount": 0}},
            {"kind": "label", "label": LABEL, "barcode": {"readable": True, "barcode": "012345678905"}},
            {"kind": "barcode", "barcode": {"readable": True, "barcode": "012345678900"}},
            {"kind": "meal", "meal": {**FOOD_ESTIMATE, "calories_low": 600}},
        ):
            with self.subTest(payload=payload):
                self.assertIsNone(self.read(payload))


class AutomaticPhotoTelegramTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.edit = lambda name, **kw: stack.enter_context(patch.object(app, name, **kw))
        self.edit("CHAT_ID", new=None)
        self.active = self.edit("get_active_conversation", return_value=None)
        self.started = self.edit("start_conversation")
        self.updated = self.edit("update_conversation")
        self.edit("cancel_conversation")
        self.send = self.edit("send_telegram_msg")
        self.download = self.edit("download_telegram_photo", return_value=(b"photo", "image/jpeg"))
        self.analyze = self.edit("analyze_automatic_food_photo", create=True)
        self.manual_barcode = self.edit("read_barcode_photo")
        self.manual_label = self.edit("read_nutrition_label_photo")
        self.manual_meal = self.edit("analyze_food_photo")
        self.add_food = self.edit("add_food_entry")
        self.save_barcode = self.edit("save_barcode_product_result")

    def send_photo(self, caption=""):
        app.process_telegram_update({"message": {
            "chat": {"id": 123}, "photo": [{"file_id": "photo-1"}], "caption": caption,
        }})
        self.add_food.assert_not_called()
        self.save_barcode.assert_not_called()
        self.download.assert_called_once()
        return self.send.call_args.args[0]

    def test_label_previews_serving_and_nutrition_without_second_read(self):
        self.analyze.return_value = {"kind": "label", "result": LABEL}
        response = self.send_photo()
        self.analyze.assert_called_once()
        self.manual_label.assert_not_called()
        self.assertIn("1/2 cup (130 g)", response)
        self.assertIn("110", response)
        self.assertIn("Nothing was saved or logged", response)

    def test_meal_reuses_standard_estimate_review(self):
        self.analyze.return_value = {"kind": "meal", "result": FOOD_ESTIMATE}
        self.assertIn("Test Meal", self.send_photo())
        self.analyze.assert_called_once()
        self.manual_meal.assert_not_called()
        self.assertEqual(self.started.call_args.kwargs["conversation_type"], "food_photo_estimate")

    def test_barcode_uses_existing_lookup_without_rereading(self):
        self.analyze.return_value = {
            "kind": "barcode", "result": {"readable": True, "barcode": "012345678905"},
        }
        lookup = self.edit("lookup_barcode_nutrition", return_value={"found": False, "notes": []})
        self.assertIn("012345678905", self.send_photo())
        self.analyze.assert_called_once()
        self.manual_barcode.assert_not_called()
        lookup.assert_called_once_with("012345678905")
        self.assertEqual(self.updated.call_args.kwargs["current_step"], "barcode_teach_offer")

    def test_unrecognized_image_keeps_photo_for_manual_chooser(self):
        self.analyze.return_value = None
        self.assertIn("Read Nutrition Facts label", self.send_photo())
        self.analyze.assert_called_once()
        self.assertEqual(self.started.call_args.kwargs["known_data"]["photo_file_id"], "photo-1")
        self.manual_meal.assert_not_called()

    def test_explicit_meal_bypasses_automatic_analysis(self):
        self.manual_meal.return_value = FOOD_ESTIMATE
        self.assertIn("Test Meal", self.send_photo("estimate this meal"))
        self.analyze.assert_not_called()
        self.manual_meal.assert_called_once()

    def test_analysis_failure_falls_back_without_automatic_retry(self):
        self.analyze.side_effect = RuntimeError("provider unavailable")
        self.assertIn("What should I do with this photo?", self.send_photo())
        self.analyze.assert_called_once()
        self.manual_label.assert_not_called()

    def test_manual_label_choice_reads_the_held_photo(self):
        fallback = {
            "conversation_type": "healthcoach_menu",
            "current_step": "photo_intent",
            "known_data": {"photo_file_id": "held-photo", "photo_caption": ""},
        }
        requested = {
            "conversation_type": "healthcoach_menu",
            "current_step": "await_label_preview_photo",
            "known_data": {},
        }
        self.active.side_effect = [fallback, requested]
        self.manual_label.return_value = LABEL
        app.process_telegram_update({"message": {
            "chat": {"id": 123}, "text": "Read Nutrition Facts label",
        }})
        self.assertIn("Nutrition Facts preview", self.send.call_args.args[0])
        self.assertEqual(self.download.call_args.kwargs["file_id"], "held-photo")
        self.analyze.assert_not_called()
        self.manual_label.assert_called_once()
        self.add_food.assert_not_called()

    def test_newer_conversation_is_not_overwritten(self):
        self.active.side_effect = [None, {
            "conversation_type": "healthcoach_menu", "current_step": "food",
        }]
        self.analyze.return_value = {"kind": "meal", "result": FOOD_ESTIMATE}
        self.assertIn("newer", self.send_photo())
        self.started.assert_not_called()
        self.updated.assert_not_called()
