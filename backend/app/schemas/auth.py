from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class UpdateProfileRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    name: str | None = Field(default=None, min_length=1, max_length=255)
    country: Literal["NL", "SE", "BE"] | None = None

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("Name must not be blank")
        return v


class ChangePasswordRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(max_length=128)

    @field_validator("new_password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if not v.strip():
            raise ValueError("Password must not be blank")
        return v


class RegisterRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    email: EmailStr
    password: str = Field(max_length=128)
    name: str = Field(min_length=1, max_length=255)

    @field_validator("name")
    @classmethod
    def name_not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Name must not be blank")
        return v

    @field_validator("password")
    @classmethod
    def password_min_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        if not v.strip():
            raise ValueError("Password must not be blank")
        return v


class LoginRequest(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class TokenResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    id: int
    email: str
    name: str
    role: str
    country: str


class RegisterResponse(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    id: int
    email: str
    name: str
    role: str
    country: str
    access_token: str
