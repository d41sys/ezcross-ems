from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class NotificationCreate(BaseModel):
    type: str = Field(max_length=50)
    title: str = Field(max_length=200)
    body: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    workspace_id: int | None = None


class NotificationOut(BaseModel):
    id: int
    user_id: int
    workspace_id: int | None
    type: str
    title: str
    body: str | None
    metadata: dict[str, Any]
    read: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class NotificationUpdate(BaseModel):
    read: bool | None = None


class UnreadCountOut(BaseModel):
    count: int
