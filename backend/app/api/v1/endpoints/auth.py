from fastapi import APIRouter, Depends, status
from starlette.requests import Request

from app.core.deps import get_current_user, get_session_user
from app.core.rate_limit import limiter as limiter
from app.core.rate_limit import rate_limit
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest,
    LoginRequest,
    RegisterRequest,
    RegisterResponse,
    TokenResponse,
    UpdateProfileRequest,
    UserResponse,
)
from app.services import workspace_service as workspace_service
from app.services.auth_service import AuthService, get_auth_service

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register", response_model=RegisterResponse, status_code=status.HTTP_201_CREATED
)
@rate_limit("10/minute")
async def register(
    request: Request,
    payload: RegisterRequest,
    service: AuthService = Depends(get_auth_service),
) -> RegisterResponse:
    return await service.register(payload)


@router.post("/login", response_model=TokenResponse)
@rate_limit("10/minute")
async def login(
    request: Request,
    payload: LoginRequest,
    service: AuthService = Depends(get_auth_service),
) -> TokenResponse:
    return await service.login(payload)


@router.get("/me", response_model=UserResponse)
async def me(current_user: User = Depends(get_current_user)) -> UserResponse:
    return AuthService.get_profile(current_user)


@router.patch("/me", response_model=UserResponse)
async def update_profile(
    payload: UpdateProfileRequest,
    service: AuthService = Depends(get_auth_service),
    current_user: User = Depends(get_current_user),
) -> UserResponse:
    return await service.update_profile(current_user, payload)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
@rate_limit("10/minute")
async def change_password(
    request: Request,
    payload: ChangePasswordRequest,
    service: AuthService = Depends(get_auth_service),
    current_user: User = Depends(get_session_user),
) -> None:
    await service.change_password(current_user, payload)
