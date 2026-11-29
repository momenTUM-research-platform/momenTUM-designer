from __future__ import annotations

import json
import re
from typing import Any

from openai import OpenAI
from config import settings

client = OpenAI(api_key=settings.openai_api_key)

MODEL_NAME = "gpt-5.4-mini"

def _chat(prompt: str, max_tokens: int) -> str:
    resp = client.chat.completions.create(
        model=MODEL_NAME,
        messages=[
            {
                "role": "system",
                "content": "Return ONLY valid JSON. No markdown. No commentary."
            },
            {"role": "user", "content": prompt},
        ],
        max_completion_tokens=max_tokens,
    )
    return resp.choices[0].message.content or ""


def generate_blueprint(prompt: str, max_tokens: int = 1600) -> str:
    return _chat(prompt, max_tokens=max_tokens)


def repair_json(
    bad_json: Any,
    error_message: str,
    schema_hint: str,
    max_tokens: int = 1600,
) -> str:
    if not isinstance(bad_json, str):
        bad_json = json.dumps(bad_json, ensure_ascii=False)

    repair_prompt = f"""
You must return ONLY a corrected JSON object.

Goal: Make the JSON pass validation.

Validation error:
{error_message}

Schema / rules (authoritative):
{schema_hint}

Current JSON (fix it; keep user intent; don't invent extra keys unless required):
{bad_json}
"""
    return _chat(repair_prompt, max_tokens=max_tokens)