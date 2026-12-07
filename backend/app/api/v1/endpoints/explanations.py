"""XAI explanation endpoints for DigiRES EMS.

Thin HTTP adapter — ownership verification, SHAP orchestration, counterfactual
generation, EU AI Act overrides, hourly NL explanations, and algorithm
recommendation live in ``ExplanationEndpointService``.

Routes
------
POST   /simulations/{simulation_id}/explanations          201  trigger SHAP computation
GET    /simulations/{simulation_id}/explanations          200  get SHAP explanation
GET    /simulations/{simulation_id}/explanations/summary  200  feature importance
POST   /simulations/{simulation_id}/counterfactuals       201  generate what-if analysis
GET    /simulations/{simulation_id}/counterfactuals       200  list counterfactuals
POST   /simulations/{simulation_id}/decisions/override    201  human override
GET    /simulations/{simulation_id}/explain/{hour}        200  NL explanation
GET    /environments/{environment_id}/recommendation      200  algorithm rec
"""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.explanation import (
    AIDecisionOverrideRequest,
    AIDecisionResponse,
    CounterfactualRequest,
    CounterfactualResponse,
    HourlyExplanationResponse,
    ScenarioRecommendationResponse,
    ShapExplanationRequest,
    ShapExplanationResponse,
    ShapSummaryResponse,
)
from app.services.explanation_endpoint_service import (
    CounterfactualGenerationError,
    EnvironmentForbiddenError,
    EnvironmentNotFoundError,
    ExplanationEndpointError,
    ExplanationEndpointService,
    ExplanationNotFoundError,
    ExplanationValidationError,
    SimulationNotCompletedError,
    SimulationNotFoundError,
    get_explanation_endpoint_service,
)

router = APIRouter(tags=["explanations"])


def _raise_http_error(exc: ExplanationEndpointError) -> NoReturn:
    """Translate typed explanation domain exceptions into FastAPI HTTPExceptions."""
    if isinstance(
        exc,
        (SimulationNotFoundError, ExplanationNotFoundError, EnvironmentNotFoundError),
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    if isinstance(exc, EnvironmentForbiddenError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    if isinstance(exc, (SimulationNotCompletedError, ExplanationValidationError)):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    if isinstance(exc, CounterfactualGenerationError):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Explanation request failed",
    ) from exc


@router.post(
    "/simulations/{simulation_id}/explanations",
    status_code=status.HTTP_201_CREATED,
    response_model=dict,
)
async def trigger_shap_computation(
    simulation_id: int,
    request: ShapExplanationRequest,
    service: ExplanationEndpointService = Depends(get_explanation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Trigger background SHAP computation for a completed simulation."""
    try:
        return await service.trigger_shap_computation(
            simulation_id, current_user.id, request
        )
    except ExplanationEndpointError as exc:
        _raise_http_error(exc)


@router.get(
    "/simulations/{simulation_id}/explanations",
    response_model=ShapExplanationResponse,
)
async def get_shap_explanation(
    simulation_id: int,
    service: ExplanationEndpointService = Depends(get_explanation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> ShapExplanationResponse:
    """Get latest SHAP explanation for a simulation."""
    try:
        return await service.get_shap_explanation(simulation_id, current_user.id)
    except ExplanationEndpointError as exc:
        _raise_http_error(exc)


@router.get(
    "/simulations/{simulation_id}/explanations/summary",
    response_model=ShapSummaryResponse,
)
async def get_shap_summary(
    simulation_id: int,
    service: ExplanationEndpointService = Depends(get_explanation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> ShapSummaryResponse:
    """Get aggregated SHAP feature importance summary."""
    try:
        return await service.get_shap_summary(simulation_id, current_user.id)
    except ExplanationEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/simulations/{simulation_id}/counterfactuals",
    status_code=status.HTTP_201_CREATED,
    response_model=CounterfactualResponse,
)
async def generate_counterfactual(
    simulation_id: int,
    request: CounterfactualRequest,
    service: ExplanationEndpointService = Depends(get_explanation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> CounterfactualResponse:
    """Generate counterfactual 'what-if' analysis."""
    try:
        return await service.generate_counterfactual(
            simulation_id, current_user.id, request
        )
    except ExplanationEndpointError as exc:
        _raise_http_error(exc)


@router.get(
    "/simulations/{simulation_id}/counterfactuals",
    response_model=list[CounterfactualResponse],
)
async def list_counterfactuals(
    simulation_id: int,
    service: ExplanationEndpointService = Depends(get_explanation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> list[CounterfactualResponse]:
    """List all counterfactual analyses for a simulation."""
    try:
        return await service.list_counterfactuals(simulation_id, current_user.id)
    except ExplanationEndpointError as exc:
        _raise_http_error(exc)


@router.post(
    "/simulations/{simulation_id}/decisions/override",
    status_code=status.HTTP_201_CREATED,
    response_model=AIDecisionResponse,
)
async def override_ai_decision(
    simulation_id: int,
    request: AIDecisionOverrideRequest,
    service: ExplanationEndpointService = Depends(get_explanation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> AIDecisionResponse:
    """Record human override of AI decision (EU AI Act Article 14)."""
    try:
        return await service.override_ai_decision(
            simulation_id, current_user.id, request
        )
    except ExplanationEndpointError as exc:
        _raise_http_error(exc)


@router.get(
    "/simulations/{simulation_id}/explain/{hour}",
    response_model=HourlyExplanationResponse,
)
async def explain_hour(
    simulation_id: int,
    hour: int,
    level: str = "simple",
    service: ExplanationEndpointService = Depends(get_explanation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> HourlyExplanationResponse:
    """Generate natural language explanation for a specific hour."""
    try:
        return await service.explain_hour(
            simulation_id, current_user.id, hour=hour, level=level
        )
    except ExplanationEndpointError as exc:
        _raise_http_error(exc)


@router.get(
    "/environments/{environment_id}/recommendation",
    response_model=ScenarioRecommendationResponse,
)
async def get_algorithm_recommendation(
    environment_id: int,
    horizon_hours: int = 24,
    speed_preference: float = 0.5,
    service: ExplanationEndpointService = Depends(get_explanation_endpoint_service),
    current_user: User = Depends(get_current_user),
) -> ScenarioRecommendationResponse:
    """Get smart algorithm recommendation based on scenario characteristics."""
    try:
        return await service.get_algorithm_recommendation(
            environment_id,
            current_user.id,
            horizon_hours=horizon_hours,
            speed_preference=speed_preference,
        )
    except ExplanationEndpointError as exc:
        _raise_http_error(exc)
