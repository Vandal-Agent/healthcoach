import base64
import json
import os
import unittest
from unittest.mock import Mock, patch

from food import menu_photo_advisor as advisor
from test_photo_intent import FOOD_ESTIMATE
import test_automatic_photo_preview as telegram_tests

LABEL = {
    "readable": True, "serving_description": "1 package (28g)",
    "serving_amount": 28, "serving_unit": "g", "calories": 140,
    "protein_g": 2, "carbohydrates_g": 19, "fat_g": 5,
    "fiber_g": None, "fiber_less_than_g": 1, "sugar_g": 0, "sodium_mg": 260,
}


class OpenAIPhotoTests(unittest.TestCase):
    def setUp(self):
        settings = {
            "HEALTH_AUTO_PHOTO_PROVIDER": "openai",
            "HEALTH_OPENAI_PHOTO_API_KEY": "test-only-key",
        }
        env = patch.dict(os.environ, settings)
        env.start()
        self.addCleanup(env.stop)
        gemini = patch.object(advisor, "get_client", side_effect=AssertionError("Gemini called"))
        gemini.start()
        self.addCleanup(gemini.stop)

    def read(self, payload, *, status="completed", item_type="output_text"):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "status": status, "output": [
                {"type": "reasoning"},
                {"type": "message", "role": "assistant", "content": [
                    {"type": item_type, "text": json.dumps(payload)}
                ]},
            ],
        }
        with patch("requests.post", return_value=response) as post:
            result = advisor.analyze_automatic_food_photo(b"photo", mime_type="image/png")
        post.assert_called_once()
        args, kwargs = post.call_args
        self.assertEqual(args, ("https://api.openai.com/v1/responses",))
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-only-key")
        self.assertEqual(kwargs["json"]["model"], "gpt-5.4-mini")
        self.assertFalse(kwargs["allow_redirects"])
        self.assertFalse(kwargs["json"]["store"])
        self.assertNotIn("tools", kwargs["json"])
        self.assertEqual(kwargs["json"]["input"][0]["content"][1]["image_url"],
                         "data:image/png;base64," + base64.b64encode(b"photo").decode())
        output_format = kwargs["json"]["text"]["format"]
        self.assertTrue(output_format["strict"])
        schema = output_format["schema"]
        self.assertEqual(set(schema["required"]), set(schema["properties"]))
        for definition in schema["$defs"].values():
            self.assertEqual(set(definition["required"]), set(definition["properties"]))
            self.assertFalse(definition["additionalProperties"])
        return result

    def test_label_retains_printed_fiber_bound(self):
        result = self.read({"kind": "label", "label": LABEL})
        self.assertEqual(result["result"]["serving_amount"], 28)
        self.assertIsNone(result["result"]["fiber_g"])
        preview = advisor.format_nutrition_label_preview(result["result"])
        self.assertIn("Fiber: <1 g", preview)
        self.assertIn("Nothing was saved or logged", preview)

    def test_abbreviated_serving_uses_printed_metric_pair_from_openai(self):
        result = self.read({"kind": "label", "label": {
            **LABEL, "serving_description": "1 package",
        }})
        preview = advisor.format_nutrition_label_preview(result["result"])
        self.assertIn("Serving: 1 package (28 g)\n", preview)
        self.assertIn("Fiber: <1 g", preview)

    def test_does_not_invent_or_duplicate_metric_serving(self):
        for text, amount, unit in (
            ("1 package (28g)", 28, "g"),
            ("28 grams", 28, "g"),
            ("1 package", 1, "package"),
        ):
            with self.subTest(text=text):
                result = self.read({"kind": "label", "label": {
                    **LABEL, "serving_description": text,
                    "serving_amount": amount, "serving_unit": unit,
                }})
                preview = advisor.format_nutrition_label_preview(result["result"])
                self.assertIn(f"Serving: {text}\n", preview)

    def test_barcode_preserves_leading_zero(self):
        result = self.read({"kind": "barcode", "barcode": {
            "readable": True, "barcode": "036000291452",
        }})
        self.assertEqual(result["result"]["barcode"], "036000291452")

    def test_meal_retains_ranges_and_unknown_falls_back(self):
        result = self.read({"kind": "meal", "meal": FOOD_ESTIMATE})
        self.assertEqual(result["result"]["calories_low"], FOOD_ESTIMATE["calories_low"])
        self.assertIsNone(self.read({"kind": "unknown"}))

    def test_invalid_fiber_and_provider_incomplete_or_refusal_do_not_preview(self):
        for payload in (
            {**LABEL, "fiber_less_than_g": 0},
            {**LABEL, "fiber_g": 1},
            {**LABEL, "fiber_less_than_g": None},
        ):
            self.assertIsNone(self.read({"kind": "label", "label": payload}))
        self.assertIsNone(self.read({"kind": "label", "label": LABEL}, status="incomplete"))
        self.assertIsNone(self.read({"kind": "label", "label": LABEL}, item_type="refusal"))

    def test_missing_dedicated_key_does_not_call_api(self):
        with patch.dict(os.environ, {"HEALTH_OPENAI_PHOTO_API_KEY": "", "OPENAI_API_KEY": "unrelated"}), \
             patch("requests.post") as post:
            with self.assertRaisesRegex(RuntimeError, "HEALTH_OPENAI_PHOTO_API_KEY"):
                advisor.analyze_automatic_food_photo(b"photo", mime_type="image/png")
        post.assert_not_called()


class OpenAIPhotoTelegramReplay(unittest.TestCase):
    def test_real_reader_reaches_read_only_telegram_preview(self):
        case = telegram_tests.AutomaticPhotoTelegramTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.analyze.side_effect = advisor.analyze_automatic_food_photo
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "status": "completed", "output": [{"type": "message", "role": "assistant",
                "content": [{"type": "output_text", "text": json.dumps({
                    "kind": "label", "label": {**LABEL, "serving_description": "1 package"},
                })}]}],
        }
        with patch.dict(os.environ, {
            "HEALTH_AUTO_PHOTO_PROVIDER": "openai",
            "HEALTH_OPENAI_PHOTO_API_KEY": "test-only-key",
        }), patch("requests.post", return_value=response) as post:
            preview = case.send_photo()
        post.assert_called_once()
        case.manual_label.assert_not_called()
        self.assertIn("1 package (28 g)", preview)
        self.assertIn("Fiber: <1 g", preview)
        self.assertIn("Nothing was saved or logged", preview)
