from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any, Optional

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import JSONResponse

from compiler.study_compiler import compile_blueprint_to_study
from models.study import StudyCreate
from models.study_blueprint import StudyBlueprint
from routers.nlp_local import generate_blueprint, repair_json

router = APIRouter(prefix="/nlp", tags=["nlp"])
logger = logging.getLogger("momentum.nlp")

BLUEPRINT_HINT = """
Return a JSON object that matches this shape:

{
  "study_name": "string",
  "study_id": "optional string",
  "created_by": "optional string",
  "instructions": "optional string",
  "post_url": "optional string",
  "empty_msg": "optional string",
  "banner_url": "optional string",
  "support_url": "optional string",
  "support_email": "optional string",
  "cache": "optional boolean",
  "ethics": "optional string",
  "pls": "optional string",
  "conditions": "optional list of strings",
  "redcap_server_api_url": "optional string",
  "modules": [
    {
      "name": "string",
      "id_hint": "optional string",
      "condition": "* or expression",
      "submit_text": "optional string",
      "section_name": "optional string",
      "schedule": {
        "scheduleMode": "relative or absolute",

        "repeat": "never|daily|weekly|monthly|yearly",
        "interval": int,

        "startDateTime": "optional ISO 8601 datetime (absolute mode)",
        "until": "optional YYYY-MM-DD string or null (absolute mode)",

        "expectedEnrollmentDate": "optional YYYY-MM-DD (relative mode)",
        "offsetDays": int,
        "offsetTime": "HH:MM (relative mode)",
        "repeatCount": int,

        "times": ["HH:MM", ...],

        "sticky": bool,
        "stickyLabel": "optional string",
        "random": bool,
        "randomInterval": int,
        "timeout": bool,
        "timeoutAfter": int,

        "message": "optional string"
      },
      "questions": [
        {
          "type": "slider|yesno|multi|text|datetime|instruction",
          "text": "string",
          "required": bool,
          "id_hint": "optional string",

          "min": int,
          "max": int,
          "hint_left": "string",
          "hint_right": "string",

          "options": ["string", ...],
          "radio": bool,

          "subtype": "short|long|numeric|date|time",

          "yes_text": "string",
          "no_text": "string"
        }
      ]
    }
  ]
}

Return ONLY JSON.
""".strip()


def _build_prompt(instructions: str) -> str:
    return f"""
Create a StudyBlueprint for these instructions:

{instructions}

Rules:
- Prefer scheduleMode="relative" unless a calendar date/time is explicitly required.
- Keep it simple: 1-4 modules unless instructions demand more.
- Use "daily" for repeated prompts; use "never" for one-off forms.
- In relative mode, use offsetTime as "HH:MM" and add extra daily times in "times".
- If unsure, choose reasonable defaults.
- Return ONLY JSON.

Schema:
{BLUEPRINT_HINT}
""".strip()


def _repair_input(payload: Any) -> str:
    if isinstance(payload, str):
        return payload
    return json.dumps(payload, ensure_ascii=False)


@router.post("/generate-study", response_model=StudyCreate)
async def generate_study(instructions: str = Body(..., embed=True)):
    request_id = uuid.uuid4().hex[:10]
    t_total_0 = time.perf_counter()

    logger.info("[nlp:%s] start len(instructions)=%d", request_id, len(instructions or ""))

    prompt = _build_prompt(instructions)

    # LLM call timing
    t_llm_0 = time.perf_counter()
    candidate_text = (generate_blueprint(prompt) or "").strip()
    t_llm = time.perf_counter() - t_llm_0

    logger.info("[nlp:%s] llm_done %.3fs chars=%d", request_id, t_llm, len(candidate_text))

    if not candidate_text:
        logger.error("[nlp:%s] empty_llm_response", request_id)
        raise HTTPException(status_code=500, detail="LLM returned empty response.")

    last_err: Optional[str] = None
    max_attempts = 4
    repairs_used = 0

    for attempt in range(1, max_attempts + 1):
        t_attempt_0 = time.perf_counter()

        # JSON parse
        t_parse_0 = time.perf_counter()
        try:
            data = json.loads(candidate_text)
        except json.JSONDecodeError as e:
            t_parse = time.perf_counter() - t_parse_0
            last_err = f"Invalid JSON: {e}"
            logger.warning("[nlp:%s] attempt=%d json_parse_fail %.3fs err=%s", request_id, attempt, t_parse, e)

            t_rep_0 = time.perf_counter()
            candidate_text = repair_json(candidate_text, last_err, BLUEPRINT_HINT).strip()
            t_rep = time.perf_counter() - t_rep_0
            repairs_used += 1

            logger.info("[nlp:%s] attempt=%d repair_json_done %.3fs chars=%d", request_id, attempt, t_rep, len(candidate_text))
            continue
        t_parse = time.perf_counter() - t_parse_0

        # Blueprint validate
        t_bp_0 = time.perf_counter()
        try:
            bp = StudyBlueprint.model_validate(data)
        except Exception as e:
            t_bp = time.perf_counter() - t_bp_0
            last_err = f"Blueprint validation error: {e}"
            logger.warning(
                "[nlp:%s] attempt=%d blueprint_validate_fail parse=%.3fs validate=%.3fs err=%s",
                request_id,
                attempt,
                t_parse,
                t_bp,
                e,
            )

            t_rep_0 = time.perf_counter()
            candidate_text = repair_json(_repair_input(data), last_err, BLUEPRINT_HINT).strip()
            t_rep = time.perf_counter() - t_rep_0
            repairs_used += 1

            logger.info("[nlp:%s] attempt=%d repair_json_done %.3fs chars=%d", request_id, attempt, t_rep, len(candidate_text))
            continue
        t_bp = time.perf_counter() - t_bp_0

        # Compile
        t_compile_0 = time.perf_counter()
        try:
            study = compile_blueprint_to_study(bp)
        except Exception as e:
            t_compile = time.perf_counter() - t_compile_0
            last_err = f"Compilation/StudyCreate validation error: {e}"
            logger.warning(
                "[nlp:%s] attempt=%d compile_fail parse=%.3fs validate=%.3fs compile=%.3fs err=%s",
                request_id,
                attempt,
                t_parse,
                t_bp,
                t_compile,
                e,
            )

            t_rep_0 = time.perf_counter()
            candidate_text = repair_json(_repair_input(data), last_err, BLUEPRINT_HINT).strip()
            t_rep = time.perf_counter() - t_rep_0
            repairs_used += 1

            logger.info("[nlp:%s] attempt=%d repair_json_done %.3fs chars=%d", request_id, attempt, t_rep, len(candidate_text))
            continue
        t_compile = time.perf_counter() - t_compile_0

        t_attempt = time.perf_counter() - t_attempt_0
        t_total = time.perf_counter() - t_total_0

        logger.info(
            "[nlp:%s] success attempt=%d parse=%.3fs validate=%.3fs compile=%.3fs attempt_total=%.3fs total=%.3fs repairs=%d",
            request_id,
            attempt,
            t_parse,
            t_bp,
            t_compile,
            t_attempt,
            t_total,
            repairs_used,
        )

        # IMPORTANT: Return EXACTLY the study JSON (no extra wrapper, no header mutations)
        return JSONResponse(content=study.model_dump(by_alias=True, mode="json", exclude_none=True))

    t_total = time.perf_counter() - t_total_0
    logger.warning("[nlp:%s] failed total=%.3fs attempts=%d repairs=%d last_err=%s", request_id, t_total, max_attempts, repairs_used, last_err)
    raise HTTPException(status_code=422, detail=f"Failed after retries. Last error: {last_err}")