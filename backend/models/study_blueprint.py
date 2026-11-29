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

    id_hint: Optional[str] = None

    min: Optional[int] = None
    max: Optional[int] = None
    hint_left: Optional[str] = None
    hint_right: Optional[str] = None

    options: Optional[List[str]] = None
    radio: Optional[bool] = True

    subtype: Optional[str] = None

    yes_text: Optional[str] = None
    no_text: Optional[str] = None


class BlueprintSchedule(BaseModel):
    scheduleMode: Literal["absolute", "relative"] = "relative"

    repeat: Literal["never", "daily", "weekly", "monthly", "yearly"] = "daily"
    interval: int = 1

    # Absolute scheduling
    startDateTime: Optional[str] = None
    until: Optional[str] = None

    # Relative scheduling
    expectedEnrollmentDate: Optional[str] = None
    offsetDays: Optional[int] = 0
    offsetTime: Optional[str] = "08:00"
    repeatCount: Optional[int] = 0

    times: List[str] = Field(default_factory=list)

    sticky: bool = False
    stickyLabel: Optional[str] = ""

    random: bool = False
    randomInterval: int = 0

    timeout: bool = False
    timeoutAfter: int = 0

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