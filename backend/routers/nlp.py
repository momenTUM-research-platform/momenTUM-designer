import json
import logging
from fastapi import APIRouter, HTTPException, Body

from compiler.study_compiler import compile_blueprint_to_study
from models.study import StudyCreate
from models.study_blueprint import StudyBlueprint
from routers.nlp_local import generate_blueprint, repair_json
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/nlp", tags=["nlp"])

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
        "repeat": "daily or never",
        "offsetDays": int,
        "offsetTime": "HH:MM:SS",
        "times": ["HH:MM:SS", ...],
        "repeatCount": int,
        "interval": int,
        "sticky": bool,
        "stickyLabel": "optional string",
        "random": bool,
        "randomInterval": int,
        "timeout": bool,
        "timeoutAfter": int,
        "expectedEnrollmentDate": "optional YYYY-MM-DD",
        "message": "optional string"
      },
      "questions": [
        {
          "type": "slider|yesno|multi|text|datetime|instruction",
          "text": "string",
          "required": bool,
          "id_hint": "optional string",

          "min": int, "max": int, "hint_left": "string", "hint_right": "string",        // slider
          "options": ["string", ...], "radio": bool,                                    // multi
          "subtype": "short|long|numeric|date|time",                                     // text/datetime
          "yes_text": "string", "no_text": "string"                                     // yesno
        }
      ]
    }
  ]
}

Return ONLY JSON.
"""


@router.post("/generate-study", response_model=StudyCreate)
async def generate_study(instructions: str = Body(..., embed=True)):
    prompt = f"""
Create a StudyBlueprint for these instructions:

{instructions}

Rules:
- Keep it simple: 1-4 modules unless instructions demand more.
- Use "daily" for repeated prompts; use "never" for one-off forms.
- Use offsetTime as the primary daily time (HH:MM:SS).
- If unsure, choose reasonable defaults.
- Return ONLY JSON.

Schema:
{BLUEPRINT_HINT}
"""

    candidate_text = generate_blueprint(prompt).strip()
    if not candidate_text:
        raise HTTPException(status_code=500, detail="LLM returned empty response.")

    last_err = None

    for attempt in range(1, 5):
        # 1) parse json
        try:
            data = json.loads(candidate_text)
        except json.JSONDecodeError as e:
            last_err = f"Invalid JSON: {e}"
            logging.warning(f"[nlp] attempt {attempt} JSON parse failed: {e}")
            candidate_text = repair_json(candidate_text, last_err, BLUEPRINT_HINT)
            continue

        # 2) validate blueprint
        try:
            bp = StudyBlueprint.parse_obj(data)
        except Exception as e:
            last_err = f"Blueprint validation error: {e}"
            logging.warning(f"[nlp] attempt {attempt} blueprint validation failed: {e}")
            candidate_text = repair_json(data, last_err, BLUEPRINT_HINT)
            continue

        # 3) compile deterministically -> StudyCreate
        try:
            study = compile_blueprint_to_study(bp)
            return JSONResponse(content=study.model_dump(by_alias=True, mode="json"))
        except Exception as e:
            # If compilation fails, it's still fixable by adjusting blueprint
            last_err = f"Compilation/StudyCreate validation error: {e}"
            logging.warning(f"[nlp] attempt {attempt} compile failed: {e}")
            candidate_text = repair_json(data, last_err, BLUEPRINT_HINT)
            continue

    raise HTTPException(status_code=422, detail=f"Failed after retries. Last error: {last_err}")