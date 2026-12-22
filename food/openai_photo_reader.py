"""Opt-in OpenAI transport for the automatic food-photo preview."""
from __future__ import annotations

import base64
import os
from typing import Any

import requests
from pydantic import BaseModel


def _strict_schema(value: Any) -> Any:
    """Adapt the Pydantic schema to OpenAI's strict subset.

    Constraints such as numerical bounds remain enforced by the same local
    Pydantic reader. Nullable fields must still be present in the API output.
    """
    if isinstance(value, list):
        return [_strict_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    allowed = ("type", "enum", "anyOf", "items", "$ref")
    result = {key: _strict_schema(value[key]) if key in ("anyOf", "items") else value[key]
              for key in allowed if key in value}
    if "const" in value:
        result["enum"] = [value["const"]]
    if "$defs" in value:
        result["$defs"] = {name: _strict_schema(schema) for name, schema in value["$defs"].items()}
    if "properties" in value:
        result["properties"] = {
            name: _strict_schema(schema) for name, schema in value["properties"].items()
        }
        result["required"] = list(result["properties"])
        result["additionalProperties"] = False
    return result


def read_openai_photo(
    image: bytes, mime_type: str, prompt: str, schema: type[BaseModel]
) -> str:
    """Make one bounded request; leave invalid/ambiguous output for the chooser."""
    key = os.getenv("HEALTH_OPENAI_PHOTO_API_KEY", "").strip()
    if not key:
        raise RuntimeError("HEALTH_OPENAI_PHOTO_API_KEY is not configured.")
    response = requests.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {key}"},
        json={
            "model": "gpt-5.4-mini",
            "store": False,
            "reasoning": {"effort": "low"},
            "max_output_tokens": 2000,
            "input": [{"role": "user", "content": [
                {"type": "input_text", "text": prompt},
                {"type": "input_image", "detail": "high",
                 "image_url": f"data:{mime_type};base64,{base64.b64encode(image).decode('ascii')}"},
            ]}],
            "text": {"format": {
                "type": "json_schema", "name": "automatic_food_photo", "strict": True,
                "schema": _strict_schema(schema.model_json_schema()),
            }},
        },
        timeout=(5, 40),
        allow_redirects=False,
    )
    response.raise_for_status()
    if response.status_code != 200:
        raise RuntimeError("OpenAI returned an unexpected photo response status.")
    document = response.json()
    if not isinstance(document, dict) or document.get("status") != "completed":
        return ""
    chunks = []
    for item in document.get("output", []):
        if item.get("type") != "message" or item.get("role") != "assistant":
            continue
        for content in item.get("content", []):
            if content.get("type") == "refusal":
                return ""
            if content.get("type") == "output_text" and isinstance(content.get("text"), str):
                chunks.append(content["text"])
    return "".join(chunks)
