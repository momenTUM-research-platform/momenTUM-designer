from datetime import datetime
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, status
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from db import get_db

router = APIRouter(tags=["events"])

class EventEntry(BaseModel):
    event_type: str
    user_id: str
    study_id: str
    timestamp: datetime

    task_id: Optional[str] = None
    module_id: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None

    created_at: datetime = Field(default_factory=datetime.utcnow)

@router.post(
    "/event",
    status_code=status.HTTP_201_CREATED,
    summary="Store a participant app event",
)
async def save_event(
    entry: EventEntry,
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    document = entry.dict()

    result = await db["events"].insert_one(document)

    return {
        "accepted": True,
        "id": str(result.inserted_id),
    }