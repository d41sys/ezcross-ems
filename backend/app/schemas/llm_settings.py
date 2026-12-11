"""Pydantic schemas for LLM settings and analysis results."""

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LLMSettingsUpdate(BaseModel):
    """Payload for updating a user's LLM configuration."""

    model_config = ConfigDict(allow_inf_nan=False)

    llm_provider: str = Field(
        ...,
        pattern=r"^(openai|ollama|none)$",
        description="One of: openai, ollama, none",
    )
    openai_api_key: str | None = Field(default=None, min_length=1, max_length=512)
    openai_model: str | None = Field(default="gpt-4o", min_length=1, max_length=128)
    ollama_endpoint: str | None = Field(
        default="http://localhost:11434", min_length=1, max_length=512
    )
    ollama_model: str | None = Field(default="llama3", min_length=1, max_length=128)

    @field_validator("openai_api_key", "openai_model", "ollama_model")
    @classmethod
    def optional_string_not_blank(cls, v: str | None) -> str | None:
        if v is not None and not v.strip():
            raise ValueError("Value must not be blank")
        return v

    @field_validator("ollama_endpoint")
    @classmethod
    def validate_ollama_endpoint(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.strip()
        if not stripped:
            raise ValueError("ollama_endpoint must not be blank")
        if not (stripped.startswith("http://") or stripped.startswith("https://")):
            raise ValueError("ollama_endpoint must start with http:// or https://")
        return v


class LLMSettingsResponse(BaseModel):
    """Returned LLM settings — never exposes the raw API key."""

    model_config = ConfigDict(from_attributes=True, allow_inf_nan=False)

    llm_provider: str
    openai_model: str | None
    ollama_endpoint: str | None
    ollama_model: str | None
    has_openai_key: bool


class AnalysisRequest(BaseModel):
    """Optional body for the POST /simulations/{id}/analyze endpoint."""

    model_config = ConfigDict(allow_inf_nan=False)

    comparison_simulation_id: int | None = Field(default=None, ge=1)


class AnalysisResult(BaseModel):
    """Structured LLM analysis of a simulation run."""

    model_config = ConfigDict(allow_inf_nan=False)

    simulation_id: int
    provider: str
    summary: str
    key_findings: list[str]
    recommendations: list[str]
    comparison_notes: str | None = None
    raw_response: str | None = None
