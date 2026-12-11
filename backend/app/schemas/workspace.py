from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.models.enums import InviteStatus, WorkspaceRole
from app.schemas._validators import STRICT_REQUEST_CONFIG, NonBlankStr


class WorkspaceCreate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)
    slug: NonBlankStr | None = Field(default=None, min_length=1, max_length=255)


class WorkspaceRead(BaseModel):
    id: int
    name: str
    slug: str
    description: str | None
    owner_id: int
    created_at: datetime
    updated_at: datetime
    member_count: int | None = None

    model_config = {"from_attributes": True}


class WorkspaceUpdate(BaseModel):
    model_config = STRICT_REQUEST_CONFIG

    name: NonBlankStr | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)


class WorkspaceMemberRead(BaseModel):
    id: int
    workspace_id: int
    user_id: int
    role: WorkspaceRole
    joined_at: datetime
    user_email: str | None = None
    user_name: str | None = None

    model_config = {"from_attributes": True}


class WorkspaceMemberUpdate(BaseModel):
    role: WorkspaceRole


class WorkspaceInviteCreate(BaseModel):
    email: EmailStr
    role: WorkspaceRole = WorkspaceRole.MEMBER


class WorkspaceInviteRead(BaseModel):
    id: int
    workspace_id: int
    email: str
    role: WorkspaceRole
    status: InviteStatus
    expires_at: datetime
    created_at: datetime

    model_config = {"from_attributes": True}
