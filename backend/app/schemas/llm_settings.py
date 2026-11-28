"""Pydantic schemas for LLM settings and analysis results."""

from pydantic import BaseModel, Field


class LLMSettingsUpdate(BaseModel):
    """Payload for updating a user's LLM configuration."""

    llm_provider: str = Field(
        ...,
        pattern=r"^(openai|ollama|none)$",
        description="One of: openai, ollama, none",
    )
    openai_api_key: str | None = None
    openai_model: str | None = "gpt-4o"
    ollama_endpoint: str | None = "http://localhost:11434"
    ollama_model: str | None = "llama3"


class LLMSettingsResponse(BaseModel):
    """Returned LLM settings — never exposes the raw API key."""

    model_config = {"from_attributes": True}

    llm_provider: str
    openai_model: str | None
    ollama_endpoint: str | None
    ollama_model: str | None
    has_openai_key: bool


class AnalysisRequest(BaseModel):
    """Optional body for the POST /simulations/{id}/analyze endpoint."""

    comparison_simulation_id: int | None = None


class AnalysisResult(BaseModel):
    """Structured LLM analysis of a simulation run."""

    simulation_id: int
    provider: str
    summary: str
    key_findings: list[str]
    recommendations: list[str]
    comparison_notes: str | None = None
    raw_response: str | None = None
