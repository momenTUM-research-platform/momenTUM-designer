from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field


BlueprintQuestionType = Literal[
    "slider",
    "yesno",
    "multi",
    "text",
    "datetime",
    "instruction",
]


class BlueprintQuestion(BaseModel):
    type: BlueprintQuestionType
    text: str
    required: bool = True

    # Optional: allow semantic IDs like "current_mood_p2"
    id_hint: Optional[str] = None

    # slider
    min: Optional[int] = None
    max: Optional[int] = None
    hint_left: Optional[str] = None
    hint_right: Optional[str] = None

    # multi
    options: Optional[List[str]] = None
    radio: Optional[bool] = True

    # text / datetime
    subtype: Optional[str] = None  # e.g. "short"|"long"|"numeric" or "date"|"time"

    # yesno
    yes_text: Optional[str] = None
    no_text: Optional[str] = None


class BlueprintSchedule(BaseModel):
    # We keep your “relative” style because it’s easy to describe in natural language.
    repeat: Literal["daily", "never"] = "daily"

    offsetDays: int = 0
    offsetTime: str = "08:00:00"

    # Optional extra daily times; your current Alert model does NOT support these.
    # For now we'll keep them in blueprint, but compiler will only use offsetTime.
    times: List[str] = Field(default_factory=list)

    # Total days = repeatCount + 1 (same meaning as your comment)
    repeatCount: int = 6

    interval: int = 1

    sticky: bool = False
    stickyLabel: Optional[str] = None

    random: bool = False
    randomInterval: int = 0

    timeout: bool = False
    timeoutAfter: int = 0  # IMPORTANT: keep this in milliseconds (matches active study)

    # Used to compute startDateTime; if missing we’ll use "today"
    expectedEnrollmentDate: Optional[str] = None

    message: Optional[str] = None


class BlueprintModule(BaseModel):
    name: str
    id_hint: Optional[str] = None
    condition: str = "*"
    schedule: BlueprintSchedule
    questions: List[BlueprintQuestion]

    submit_text: Optional[str] = "Submit"
    section_name: Optional[str] = None


class StudyBlueprint(BaseModel):
    study_name: str
    study_id: Optional[str] = None

    created_by: Optional[str] = None
    instructions: Optional[str] = None
    post_url: Optional[str] = None
    empty_msg: Optional[str] = None
    banner_url: Optional[str] = None
    support_url: Optional[str] = None
    support_email: Optional[str] = None
    cache: Optional[bool] = None
    ethics: Optional[str] = None
    pls: Optional[str] = None
    conditions: Optional[List[str]] = None
    redcap_server_api_url: Optional[str] = None

    modules: List[BlueprintModule]