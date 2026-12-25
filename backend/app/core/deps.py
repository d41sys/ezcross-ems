"""FastAPI authentication, workspace membership, and role guard dependencies."""

from datetime import UTC, datetime
from typing import Final

from fastapi import Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.constants import WORKSPACE_ID_HEADER
from app.core.database import get_db
from app.core.security import (
    MAX_TOKEN_LENGTH,
    PAT_PREFIX,
    hash_pat_token,
    verify_token,
)
from app.models.enums import Role, WorkspaceRole
from app.models.integration import PersonalAccessToken
from app.models.user import User
from app.models.workspace import Workspace, WorkspaceMember

bearer: Final[HTTPBearer] = HTTPBearer()
optional_bearer: Final[HTTPBearer] = HTTPBearer(auto_error=False)
_BEARER_AUTH_HEADERS: Final[dict[str, str]] = {"WWW-Authenticate": "Bearer"}
_READ_METHODS: Final[frozenset[str]] = frozenset({"GET", "HEAD", "OPTIONS"})
_WORKSPACE_ADMIN_ROLES: Final[frozenset[WorkspaceRole]] = frozenset(
    {WorkspaceRole.OWNER, WorkspaceRole.ADMIN}
)


def _parse_user_id(raw_subject: str | None) -> int | None:
    """Parse a JWT subject claim into a strictly positive integer user ID."""
    if raw_subject is None or not raw_subject.isascii() or not raw_subject.isdigit():
        return None
    user_id = int(raw_subject)
    return user_id if user_id > 0 else None


async def _resolve_authenticated_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None,
    db: AsyncSession,
) -> User:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers=_BEARER_AUTH_HEADERS,
        )
    if credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication scheme",
            headers=_BEARER_AUTH_HEADERS,
        )
    token = credentials.credentials.strip()
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers=_BEARER_AUTH_HEADERS,
        )
    if token.startswith(PAT_PREFIX):
        if len(token) > MAX_TOKEN_LENGTH or any(
            ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in token
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token",
                headers=_BEARER_AUTH_HEADERS,
            )
        digest = hash_pat_token(token)
        pat_result = await db.execute(
            select(PersonalAccessToken).where(PersonalAccessToken.token_hash == digest)
        )
        pat = pat_result.scalar_one_or_none()
        if pat is None or pat.revoked_at is not None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token",
                headers=_BEARER_AUTH_HEADERS,
            )
        now = datetime.now(UTC)
        if pat.expires_at is not None:
            expires_at = (
                pat.expires_at
                if pat.expires_at.tzinfo is not None
                else pat.expires_at.replace(tzinfo=UTC)
            )
            if expires_at <= now:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Token expired",
                    headers=_BEARER_AUTH_HEADERS,
                )
        user_result = await db.execute(select(User).where(User.id == pat.user_id))
        pat_user = user_result.scalar_one_or_none()
        if pat_user is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="User not found",
                headers=_BEARER_AUTH_HEADERS,
            )
        await db.execute(
            update(PersonalAccessToken)
            .where(PersonalAccessToken.id == pat.id)
            .values(last_used_at=now)
        )
        await db.commit()
        if request.method not in _READ_METHODS and "write" not in pat.scopes:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="This access token is read-only; the request needs the write scope",
            )
        return pat_user

    raw_user_id = verify_token(token)
    user_id = _parse_user_id(raw_user_id)
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers=_BEARER_AUTH_HEADERS,
        )
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers=_BEARER_AUTH_HEADERS,
        )
    return user


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer),
    db: AsyncSession = Depends(get_db),
) -> User:
    """Return the user of a login session or a personal access token.

    An access token without the ``write`` scope is refused on methods that write.
    """
    return await _resolve_authenticated_user(request, credentials, db)


async def get_session_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer),
    current_user: User = Depends(get_current_user),
) -> User:
    """Return the user of a login session; personal access tokens are refused."""
    if credentials is not None and credentials.credentials.strip().startswith(
        PAT_PREFIX
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access tokens cannot be used here; sign in with your account",
        )
    return current_user


async def get_optional_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(optional_bearer),
    db: AsyncSession = Depends(get_db),
) -> User | None:
    """Return the authenticated user when Bearer credentials are present, else None.

    Fails closed with 401 when credentials are provided but invalid.
    """
    if credentials is None:
        return None
    return await _resolve_authenticated_user(request, credentials, db)


async def require_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """Ensure the authenticated user has the platform ADMIN role."""
    if current_user.role != Role.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return current_user


async def get_current_workspace(
    x_workspace_id: int | None = Header(default=None, alias=WORKSPACE_ID_HEADER),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> tuple[Workspace, WorkspaceMember]:
    """Read X-Workspace-ID header and validate workspace existence and membership.

    Returns (workspace, member).
    """
    if x_workspace_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{WORKSPACE_ID_HEADER} header required",
        )
    if isinstance(x_workspace_id, bool) or x_workspace_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{WORKSPACE_ID_HEADER} must be a positive integer",
        )
    result = await db.execute(select(Workspace).where(Workspace.id == x_workspace_id))
    workspace = result.scalar_one_or_none()
    if workspace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found"
        )
    member_result = await db.execute(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == x_workspace_id,
            WorkspaceMember.user_id == current_user.id,
        )
    )
    member = member_result.scalar_one_or_none()
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this workspace",
        )
    return workspace, member


async def require_workspace_admin(
    workspace_and_member: tuple[Workspace, WorkspaceMember] = Depends(
        get_current_workspace
    ),
) -> tuple[Workspace, WorkspaceMember]:
    """Ensure the current user is an OWNER or ADMIN of the active workspace."""
    workspace, member = workspace_and_member
    if member.role not in _WORKSPACE_ADMIN_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace admin privileges required",
        )
    return workspace, member


__all__ = [
    "bearer",
    "optional_bearer",
    "get_current_user",
    "get_session_user",
    "get_optional_current_user",
    "require_admin",
    "get_current_workspace",
    "require_workspace_admin",
]
