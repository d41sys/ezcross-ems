"""Community Markets API endpoints.

Provides authenticated endpoints for LEC Peer-to-Peer Double Auction clearing
and Network Tariff Fairness / Cooperative Shapley equity analysis, guarded by
a strict RFC-8259 JSON route handler that rejects raw NaN/Infinity with HTTP 422.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.routing import APIRoute

from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.community_markets import (
    P2PAuctionRequest,
    P2PAuctionResponse,
    TariffFairnessRequest,
    TariffFairnessResponse,
)
from app.services.community_markets_service import (
    CommunityMarketsService,
    get_community_markets_service,
)


class _StrictJsonRequest(Request):
    """Request subclass rejecting non-standard JSON constants (NaN/Infinity)."""

    async def json(self) -> Any:
        if not hasattr(self, "_json"):
            body = await self.body()
            text = body.decode("utf-8", errors="replace")

            def _reject_constant(token: str) -> Any:
                raise json.JSONDecodeError(
                    f"Non-standard JSON numeric constant {token!r} is not allowed",
                    text,
                    0,
                )

            self._json = json.loads(text, parse_constant=_reject_constant)
        return self._json


class _StrictJsonRoute(APIRoute):
    """APIRoute subclass converting strict JSON NaN/Infinity rejections into HTTP 422."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_route_handler = super().get_route_handler()

        async def strict_json_handler(request: Request) -> Response:
            strict_request = _StrictJsonRequest(request.scope, request.receive)
            try:
                return await original_route_handler(strict_request)
            except ValueError as exc:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=str(exc),
                ) from exc

        return strict_json_handler


router = APIRouter(
    prefix="/community-markets",
    tags=["community-markets"],
    route_class=_StrictJsonRoute,
)


@router.post("/p2p-auction", response_model=P2PAuctionResponse)
async def simulate_p2p_auction(
    request: P2PAuctionRequest,
    service: CommunityMarketsService = Depends(get_community_markets_service),
    current_user: User = Depends(get_current_user),
) -> P2PAuctionResponse:
    """Simulate a multi-period LEC peer-to-peer double auction against retail/FiT."""
    return await service.run_p2p_auction(request=request, user_id=current_user.id)


@router.post("/tariff-fairness", response_model=TariffFairnessResponse)
async def simulate_tariff_fairness(
    request: TariffFairnessRequest,
    service: CommunityMarketsService = Depends(get_community_markets_service),
    current_user: User = Depends(get_current_user),
) -> TariffFairnessResponse:
    """Compare revenue-adequate network tariffs with distributional and Shapley equity."""
    return await service.run_tariff_fairness(request=request, user_id=current_user.id)
