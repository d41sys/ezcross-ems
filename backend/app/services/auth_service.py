"""Authentication and user profile service."""

from __future__ import annotations

import logging

from fastapi import Depends, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import create_access_token, hash_password, verify_password
from app.models.enums import Country
from app.models.user import User
from app.repositories.user import create_user, get_user_by_email
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
    UpdateProfileRequest,
    UserResponse,
)
from app.services import workspace_service

logger = logging.getLogger(__name__)


class AuthService:
    """Handles user registration, authentication, profile updates, and passwords."""

    def __init__(self, db: AsyncSession) -> None:
        self._db = db

    async def register(self, payload: RegisterRequest) -> RegisterResponse:
        existing = await get_user_by_email(self._db, payload.email)
        if existing is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email already registered",
            )
        user = await create_user(
            self._db,
            payload.email,
            hash_password(payload.password),
            payload.name,
        )
        # Create personal workspace for new user; failures are logged without
        # blocking registration.
        try:
            await workspace_service.create_personal_workspace(
                self._db, user.id, user.name
            )
        except (SQLAlchemyError, RuntimeError, OSError, ValueError, HTTPException):
            logger.warning(
                "Failed to create personal workspace for user %s",
                user.id,
                exc_info=True,
            )
        token = create_access_token(user.id)
        return RegisterResponse(
            id=user.id,
            email=user.email,
            name=user.name,
            role=user.role.value,
            country=user.country.value,
            access_token=token,
        )

    async def login(self, payload: LoginRequest) -> TokenResponse:
        user = await get_user_by_email(self._db, payload.email)
        if user is None or not verify_password(payload.password, user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid credentials",
            )
        return TokenResponse(access_token=create_access_token(user.id))

    @staticmethod
    def get_profile(current_user: User) -> UserResponse:
        return UserResponse.model_validate(current_user)

    async def update_profile(
        self,
        current_user: User,
        payload: UpdateProfileRequest,
    ) -> UserResponse:
        if payload.name is not None:
            current_user.name = payload.name
        if payload.country is not None:
            try:
                current_user.country = Country(payload.country.upper())
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail=(
                        f"Invalid country: {payload.country}. "
                        "Must be one of NL, SE, BE."
                    ),
                ) from exc
        await self._db.commit()
        await self._db.refresh(current_user)
        return UserResponse.model_validate(current_user)

    async def change_password(
        self,
        current_user: User,
        payload: ChangePasswordRequest,
    ) -> None:
        if not verify_password(payload.current_password, current_user.password_hash):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is incorrect",
            )
        current_user.password_hash = hash_password(payload.new_password)
        await self._db.commit()


def get_auth_service(db: AsyncSession = Depends(get_db)) -> AuthService:
    """FastAPI dependency provider for AuthService."""
    return AuthService(db)
