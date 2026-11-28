"""Structured error responses for consistent API error handling."""

from fastapi import HTTPException, status
from pydantic import BaseModel


class ErrorResponse(BaseModel):
    """Standardized error response body."""

    error_code: str
    message: str
    details: dict[str, object] | None = None


# ── Error codes ──────────────────────────────────────────────
# Auth
AUTH_INVALID_CREDENTIALS = "AUTH_INVALID_CREDENTIALS"
AUTH_TOKEN_EXPIRED = "AUTH_TOKEN_EXPIRED"
AUTH_FORBIDDEN = "AUTH_FORBIDDEN"

# Projects
PROJECT_NOT_FOUND = "PROJECT_NOT_FOUND"
PROJECT_ACCESS_DENIED = "PROJECT_ACCESS_DENIED"

# Buildings
BUILDING_NOT_FOUND = "BUILDING_NOT_FOUND"

# Assets
ASSET_NOT_FOUND = "ASSET_NOT_FOUND"
INVALID_ASSET_TYPE = "INVALID_ASSET_TYPE"

# Scenarios
SCENARIO_NOT_FOUND = "SCENARIO_NOT_FOUND"
SCENARIO_NO_RESULTS = "SCENARIO_NO_RESULTS"

# General
VALIDATION_ERROR = "VALIDATION_ERROR"
NOT_FOUND = "NOT_FOUND"
INTERNAL_ERROR = "INTERNAL_ERROR"


def api_error(
    status_code: int,
    error_code: str,
    message: str,
    details: dict[str, object] | None = None,
) -> HTTPException:
    """Create an HTTPException with a structured error body."""
    return HTTPException(
        status_code=status_code,
        detail=ErrorResponse(
            error_code=error_code,
            message=message,
            details=details,
        ).model_dump(),
    )


def not_found(resource: str, resource_id: int | str) -> HTTPException:
    """Shortcut for 404 errors."""
    code_map: dict[str, str] = {
        "project": PROJECT_NOT_FOUND,
        "building": BUILDING_NOT_FOUND,
        "asset": ASSET_NOT_FOUND,
        "scenario": SCENARIO_NOT_FOUND,
    }
    return api_error(
        status_code=status.HTTP_404_NOT_FOUND,
        error_code=code_map.get(resource, NOT_FOUND),
        message=f"{resource.capitalize()} {resource_id} not found",
    )


def forbidden(message: str = "Access denied") -> HTTPException:
    """Shortcut for 403 errors."""
    return api_error(
        status_code=status.HTTP_403_FORBIDDEN,
        error_code=AUTH_FORBIDDEN,
        message=message,
    )
