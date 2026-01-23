from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, List

from models.study import StudyCreate
from models.study_blueprint import StudyBlueprint


_slug_re = re.compile(r"[^a-z0-9_]+")


def _slug(s: str) -> str:
    s = (s or "").strip().lower().replace(" ", "_")
    s = _slug_re.sub("_", s).strip("_")
    return s or f"id_{uuid.uuid4().hex[:8]}"


def _id(prefix: str) -> str:
    return f"{_slug(prefix)}_{uuid.uuid4().hex[:8]}"


def _parse_hhmmss(t: str) -> tuple[int, int, int]:
    parts = (t or "").strip().split(":")
    if len(parts) == 2:
        h, m = parts
        s = "00"
    elif len(parts) == 3:
        h, m, s = parts
    else:
        raise ValueError(f"Invalid time format: {t!r} (expected HH:MM or HH:MM:SS)")
    return int(h), int(m), int(s)


def _compute_start_datetime(
    expected_enrollment_date: str | None, offset_days: int, offset_time: str
) -> datetime:
    base = date.today()
    if expected_enrollment_date:
        base = date.fromisoformat(expected_enrollment_date)

    h, m, s = _parse_hhmmss(offset_time or "08:00:00")
    return datetime(base.year, base.month, base.day, h, m, s) + timedelta(days=int(offset_days or 0))


def _compute_until(start_dt: datetime, repeat: str, repeat_count: int) -> date | None:
    if repeat == "never":
        return None

    total_days = int(repeat_count or 0) + 1
    if total_days <= 1:
        return start_dt.date()
    return (start_dt + timedelta(days=total_days - 1)).date()


def compile_blueprint_to_study(bp: StudyBlueprint) -> StudyCreate:
    study_id = bp.study_id or _slug(bp.study_name)
    modules_out: List[Dict[str, Any]] = []

    for m in bp.modules:
        mid = _slug(m.id_hint or m.name)
        if any(x["id"] == mid for x in modules_out):
            mid = _id(mid)

        start_dt = _compute_start_datetime(
            expected_enrollment_date=m.schedule.expectedEnrollmentDate,
            offset_days=m.schedule.offsetDays,
            offset_time=m.schedule.offsetTime,
        )

        until_date = _compute_until(start_dt, m.schedule.repeat, m.schedule.repeatCount)

        alerts = {
            "title": m.name,
            "message": (m.schedule.message or m.name),
            "startDateTime": start_dt.isoformat(),
            "interval": int(m.schedule.interval or 1),
            "repeat": m.schedule.repeat,
            "until": (until_date.isoformat() if until_date else None),
            "random": bool(m.schedule.random),
            "randomInterval": int(m.schedule.randomInterval or 0),
            "sticky": bool(m.schedule.sticky),
            "stickyLabel": (m.schedule.stickyLabel or m.name),
            "timeout": bool(m.schedule.timeout),
            "timeoutAfter": int(m.schedule.timeoutAfter or 0),
        }

        questions: List[Dict[str, Any]] = []
        for q in m.questions:
            qid = _slug(q.id_hint) if q.id_hint else _id(f"{mid}_q")

            base = {
                "_type": "question",
                "type": q.type,
                "id": qid,
                "text": q.text,
                "required": bool(q.required),
                "rand_group": "",
                "hide_id": "none",
                "hide_value": "",
                "hide_if": False,
            }

            if q.type == "slider":
                questions.append(
                    {
                        **base,
                        "min": int(q.min if q.min is not None else 0),
                        "max": int(q.max if q.max is not None else 10),
                        "hint_left": q.hint_left or "0",
                        "hint_right": q.hint_right or "10",
                    }
                )
            elif q.type == "yesno":
                questions.append(
                    {**base, "yes_text": q.yes_text or "Yes", "no_text": q.no_text or "No"}
                )
            elif q.type == "multi":
                questions.append(
                    {
                        **base,
                        "radio": bool(q.radio if q.radio is not None else True),
                        "modal": False,
                        "options": list(q.options or ["Option 1", "Option 2"]),
                        "shuffle": False,
                    }
                )
            elif q.type == "text":
                questions.append({**base, "subtype": q.subtype or "short"})
            elif q.type == "datetime":
                questions.append({**base, "subtype": q.subtype or "date"})
            elif q.type == "instruction":
                questions.append(base)
            else:
                questions.append(base)

        section_id = _id(f"{mid}_sec")
        params_id = _id(f"{mid}_params")

        modules_out.append(
            {
                "_type": "module",
                "id": mid,
                "name": m.name,
                "condition": m.condition or "*",
                "alerts": alerts,
                "graph": {"display": False},
                "unlock_after": [],
                "params": {
                    "_type": "params",
                    "type": "survey",
                    "submit_text": m.submit_text or "Submit",
                    "id": params_id,
                    "sections": [
                        {
                            "_type": "section",
                            "id": section_id,
                            "name": m.section_name or m.name,
                            "shuffle": False,
                            "questions": questions,
                        }
                    ],
                    "shuffle": False,
                },
            }
        )

    data = {
        "_type": "study",
        "properties": {
            "_type": "properties",
            "study_name": bp.study_name,
            "study_id": study_id,
            "created_by": bp.created_by or "unknown",
            "instructions": bp.instructions or "Thank you for participating in our research study!",
            "post_url": bp.post_url or "http://example.com/placeholder",
            "empty_msg": bp.empty_msg or "You have completed all tasks.",
            "banner_url": bp.banner_url or "http://example.com/placeholder",
            "support_url": bp.support_url or "http://example.com/placeholder",
            "support_email": bp.support_email or "user@example.com",
            "cache": bool(bp.cache) if bp.cache is not None else False,
            "ethics": bp.ethics or "This study has been approved by the ethics committee.",
            "pls": bp.pls or "http://example.com/placeholder",
            "conditions": list(bp.conditions or []),
            "redcap_server_api_url": bp.redcap_server_api_url or "http://example.com/placeholder",
        },
        "modules": modules_out,
    }

    return StudyCreate.parse_obj(data)