from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel

from db import get_db


router = APIRouter(tags=["recovery"])


class RecoveryLookupRequest(BaseModel):
    study_id: str
    participant_id: str
    current_user_id: Optional[str] = None


class RecoveryCandidate(BaseModel):
    user_id: str
    start_date: datetime


class RecoveryLookupResponse(BaseModel):
    candidates: List[RecoveryCandidate]


class RecoveryRequest(BaseModel):
    study_id: str
    participant_id: str
    user_id: str


class CompletedOccurrence(BaseModel):
    module_id: str
    alert_time: datetime


class RecoveryResponse(BaseModel):
    user_id: str
    start_date: datetime
    completed_non_expiring_modules: List[str]
    completed_occurrences: List[CompletedOccurrence]


def parse_responses(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value

    if isinstance(value, str):
        try:
            parsed = json.loads(value)

            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    return {}


def parse_datetime(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value

    if isinstance(value, str):
        try:
            return datetime.fromisoformat(
                value.replace("Z", "+00:00")
            )
        except ValueError:
            return None

    return None


def find_participant_id_question(
    study: Dict[str, Any],
) -> Optional[tuple[str, str]]:
    for module in study.get("modules", []):
        params = module.get("params") or {}

        if params.get("type") != "survey":
            continue

        for section in params.get("sections", []):
            for question in section.get("questions", []):
                if question.get("role") != "participant_id":
                    continue

                module_id = module.get("id")
                question_id = question.get("id")

                if module_id and question_id:
                    return (
                        str(module_id),
                        str(question_id),
                    )

    return None


async def get_study(
    db: AsyncIOMotorDatabase,
    study_id: str,
) -> Dict[str, Any]:
    study = await db["studies"].find_one(
        {
            "properties.study_id": study_id,
        }
    )

    if not study:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Study not found.",
        )

    return study


async def find_matching_identifier_responses(
    db: AsyncIOMotorDatabase,
    study: Dict[str, Any],
    study_id: str,
    participant_id: str,
    exclude_user_id: Optional[str] = None,
) -> List[Dict[str, Any]]:
    participant_field = find_participant_id_question(
        study
    )

    if not participant_field:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "This study does not define a "
                "participant identifier for recovery."
            ),
        )

    participant_module_id, question_id = (
        participant_field
    )

    query: Dict[str, Any] = {
        "study_id": study_id,
        "data_type": "survey_response",
        "module_id": participant_module_id,
    }

    if exclude_user_id:
        query["user_id"] = {
            "$ne": exclude_user_id,
        }

    cursor = (
        db["responses"]
        .find(query)
        .sort("response_time_in_ms", 1)
    )

    matches: List[Dict[str, Any]] = []

    async for document in cursor:
        responses = parse_responses(
            document.get("responses")
        )

        value = responses.get(
            question_id
        )

        if value is None:
            continue

        if (
            str(value).strip()
            != participant_id
        ):
            continue

        matches.append(document)

    return matches


async def find_completed_non_expiring_modules(
    db: AsyncIOMotorDatabase,
    study: Dict[str, Any],
    study_id: str,
    user_id: str,
) -> List[str]:
    completed_modules: List[str] = []

    for module in study.get("modules", []):
        module_id = module.get("id")
        alerts = module.get("alerts") or {}

        if not module_id:
            continue

        if alerts.get("repeat") != "never":
            continue

        if alerts.get("timeout") is not False:
            continue

        existing_response = await db["responses"].find_one(
            {
                "study_id": study_id,
                "user_id": user_id,
                "module_id": str(module_id),
            },
            {
                "_id": 1,
            },
        )

        if existing_response:
            completed_modules.append(
                str(module_id)
            )

    return completed_modules


async def find_completed_occurrences(
    db: AsyncIOMotorDatabase,
    study_id: str,
    user_id: str,
) -> List[CompletedOccurrence]:
    completed_occurrences: List[CompletedOccurrence] = []

    cursor = db["responses"].find(
        {
            "study_id": study_id,
            "user_id": user_id,
        },
        {
            "module_id": 1,
            "alert_time": 1,
        },
    )

    async for document in cursor:
        module_id = document.get(
            "module_id"
        )

        alert_time = parse_datetime(
            document.get("alert_time")
        )

        if (
            not module_id
            or alert_time is None
        ):
            continue

        completed_occurrences.append(
            CompletedOccurrence(
                module_id=str(module_id),
                alert_time=alert_time,
            )
        )

    return completed_occurrences


@router.post(
    "/study/recover/lookup",
    response_model=RecoveryLookupResponse,
    summary="Find previous study enrollments",
)
async def lookup_recovery(
    request: RecoveryLookupRequest,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    participant_id = (
        request.participant_id.strip()
    )

    if not participant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Participant ID cannot be empty.",
        )

    study = await get_study(
        db,
        request.study_id,
    )

    matches = (
        await find_matching_identifier_responses(
            db=db,
            study=study,
            study_id=request.study_id,
            participant_id=participant_id,
            exclude_user_id=request.current_user_id,
        )
    )

    if not matches:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "No previous study progress was found "
                "for this participant ID."
            ),
        )

    earliest_by_user: Dict[
        str,
        datetime,
    ] = {}

    for document in matches:
        user_id = document.get(
            "user_id"
        )

        if not user_id:
            continue

        start_date = parse_datetime(
            document.get("alert_time")
        )

        if start_date is None:
            continue

        user_id = str(user_id)

        existing = earliest_by_user.get(
            user_id
        )

        if (
            existing is None
            or start_date < existing
        ):
            earliest_by_user[
                user_id
            ] = start_date

    if not earliest_by_user:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Previous study progress was found, "
                "but no valid start date could be recovered."
            ),
        )

    candidates = [
        RecoveryCandidate(
            user_id=user_id,
            start_date=start_date,
        )
        for (
            user_id,
            start_date,
        ) in earliest_by_user.items()
    ]

    candidates.sort(
        key=lambda candidate:
            candidate.start_date,
        reverse=True,
    )

    return RecoveryLookupResponse(
        candidates=candidates,
    )


@router.post(
    "/study/recover",
    response_model=RecoveryResponse,
    summary="Recover selected previous study enrollment",
)
async def recover_study(
    request: RecoveryRequest,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    participant_id = (
        request.participant_id.strip()
    )

    if not participant_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Participant ID cannot be empty.",
        )

    study = await get_study(
        db,
        request.study_id,
    )

    matches = (
        await find_matching_identifier_responses(
            db=db,
            study=study,
            study_id=request.study_id,
            participant_id=participant_id,
        )
    )

    selected_matches = [
        document
        for document in matches
        if str(
            document.get(
                "user_id"
            )
        )
        == request.user_id
    ]

    if not selected_matches:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                "The selected previous enrollment "
                "does not match this participant ID."
            ),
        )

    selected_matches.sort(
        key=lambda document:
            document.get(
                "response_time_in_ms",
                0,
            )
    )

    identifying_response = (
        selected_matches[0]
    )

    start_date = parse_datetime(
        identifying_response.get(
            "alert_time"
        )
    )

    if start_date is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "The selected enrollment was found, "
                "but its start date could not be recovered."
            ),
        )

    completed_non_expiring_modules = (
        await find_completed_non_expiring_modules(
            db=db,
            study=study,
            study_id=request.study_id,
            user_id=request.user_id,
        )
    )

    completed_occurrences = (
        await find_completed_occurrences(
            db=db,
            study_id=request.study_id,
            user_id=request.user_id,
        )
    )

    return RecoveryResponse(
        user_id=request.user_id,
        start_date=start_date,
        completed_non_expiring_modules=(
            completed_non_expiring_modules
        ),
        completed_occurrences=(
            completed_occurrences
        ),
    )