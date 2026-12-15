import logging
import math
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.api.v1.router import api_router
from app.core.config import settings
from app.core.rate_limit import limiter

try:
    import redis.asyncio as aioredis

    _REDIS_AVAILABLE = True
except ImportError:
    _REDIS_AVAILABLE = False

logger = logging.getLogger(__name__)


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
        request.state.request_id = request_id
        response: Response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        return response


_CSP_POLICY = "; ".join(
    [
        "default-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self,
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(), geolocation=()"
        )
        # JSON-only API — strict CSP; report-only until frontend proxy aligns
        response.headers["Content-Security-Policy-Report-Only"] = _CSP_POLICY
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self' 'unsafe-inline' 'unsafe-eval'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: https:; "
            "connect-src 'self'; "
            "font-src 'self'; "
            "frame-ancestors 'none'"
        )
        return response


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    # Setup structured logging first so subsequent warnings use JSON format
    from app.core.logging import setup_logging

    setup_logging(settings.LOG_LEVEL)

    # Configure PyTorch environment for CPU-only inference
    # This prevents MPS/CUDA errors during Darts model inference
    import os

    os.environ["PYTORCH_ENABLE_MPS_FALLBACK"] = "1"
    os.environ["PYTORCH_MPS_HIGH_WATERMARK_RATIO"] = "0.0"
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    logger.info("PyTorch environment configured for CPU-only inference")

    # Startup validation
    if settings.SECRET_KEY in (
        "",
        "changeme",
        "test-secret-key-do-not-use-in-production",
    ):
        logger.warning(
            "SECRET_KEY is set to a default/weak value — change for production!"
        )
    if settings.DEBUG:
        logger.warning("DEBUG mode is enabled — disable for production")

    yield


_API_DESCRIPTION = """
## DigiRES EneCross — Multi-Energy Flexibility Platform

EneCross is an EU-funded FaaS platform for planning and optimizing
multi-energy flexibility in districts and energy hubs.

### Key Features
- **PV & Demand Forecasting**: pvlib physics model with P10/P50/P90
- **Multi-Algorithm Optimization**: Rule-based, MILP, MPC rolling horizon
- **KPI Framework**: 12 KPIs across energy, economic, environmental dims
- **NGSI-LD Interoperability**: ETSI-compliant entity API for IoE platform
- **Scenario Comparison**: Side-by-side algorithm comparison + Excel export

### Authentication
All endpoints (except `/health`, `/ngsi-ld/*`, `/demos/*`) require Bearer JWT.

### DigiRES Project
CETP-2023-00493 · EU-funded EngD research project · TU/e & Innova
"""

_OPENAPI_TAGS = [
    {"name": "auth", "description": "Authentication and token management"},
    {"name": "projects", "description": "Project lifecycle management"},
    {
        "name": "buildings",
        "description": "Building configuration and demand profiles",
    },
    {"name": "assets", "description": "Energy asset management"},
    {
        "name": "forecast",
        "description": "PV and demand forecasting (P10/P50/P90)",
    },
    {"name": "optimize", "description": "Multi-algorithm optimization engine"},
    {"name": "kpis", "description": "KPI computation and comparison"},
    {
        "name": "validation",
        "description": "Simulation validation against measured data",
    },
    {"name": "ngsi-ld", "description": "NGSI-LD ETSI-compliant entity API"},
    {
        "name": "scenarios",
        "description": "Scenario management and comparison",
    },
    {
        "name": "flexibility",
        "description": "Flexibility calculation and market eligibility",
    },
    {
        "name": "markets",
        "description": "Energy market catalog (FCR, mFRR, DAM)",
    },
    {
        "name": "revenue",
        "description": "Revenue projection from flexibility services",
    },
    {"name": "costs", "description": "CAPEX/OPEX analysis and PDF reporting"},
    {
        "name": "sensitivity",
        "description": "Sensitivity analysis and risk matrix",
    },
    {"name": "demos", "description": "Demo site data and configurations"},
    {"name": "audit", "description": "Audit log for compliance tracking"},
    {
        "name": "agents",
        "description": "Agentic AI: planning, anomaly detection, scenario generation",
    },
]

app = FastAPI(
    title="DigiRES EneCross API",
    description=_API_DESCRIPTION,
    version="2.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
    openapi_tags=_OPENAPI_TAGS,
)

# Rate limiter — shared instance from core.rate_limit
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]


def _sanitize_non_finite(value: Any) -> Any:
    """Recursively replace non-finite floats so JSONResponse(allow_nan=False) never crashes."""
    if isinstance(value, float):
        if math.isnan(value):
            return "NaN"
        if math.isinf(value):
            return "Infinity" if value > 0 else "-Infinity"
        return value
    if isinstance(value, dict):
        return {k: _sanitize_non_finite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_non_finite(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_sanitize_non_finite(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return [_sanitize_non_finite(item) for item in value]
    return value


@app.exception_handler(RequestValidationError)
async def request_validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    """Return HTTP 422 even when validation errors echo non-finite floats (NaN/Inf)."""
    sanitized = _sanitize_non_finite(
        jsonable_encoder(_sanitize_non_finite(exc.errors()))
    )
    return JSONResponse(status_code=422, content={"detail": sanitized})


# RequestIDMiddleware must be added before SecurityHeadersMiddleware
app.add_middleware(RequestIDMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Accept", "X-Workspace-ID"],
)

app.include_router(api_router, prefix="/api/v1")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/health/deep")
async def health_deep() -> dict[str, str]:
    from fastapi import HTTPException
    from sqlalchemy import text

    from app.core.database import AsyncSessionLocal

    result: dict[str, str] = {"status": "ok", "db": "ok", "redis": "ok"}
    failures: list[str] = []

    # Database check
    try:
        async with AsyncSessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.warning("Deep health DB check failed: %s", exc)
        result["db"] = "unavailable"
        failures.append("db")

    # Redis check
    if _REDIS_AVAILABLE:
        try:
            client = aioredis.from_url(settings.REDIS_URL, socket_connect_timeout=2)  # type: ignore[no-untyped-call]
            await client.ping()
            await client.aclose()
        except Exception as exc:
            logger.warning("Deep health Redis check failed: %s", exc)
            result["redis"] = "unavailable"
            failures.append("redis")
    else:
        result["redis"] = "skipped (redis package not installed)"

    if failures:
        result["status"] = "degraded"
        raise HTTPException(status_code=503, detail=result)

    return result


@app.get("/api-catalog", include_in_schema=False)
async def api_catalog(request: Request) -> dict[str, Any]:
    """Machine-readable OpenAPI route catalog — G.5."""
    openapi = app.openapi()
    routes = []
    for path, methods in openapi.get("paths", {}).items():
        for method, op in methods.items():
            routes.append(
                {
                    "method": method.upper(),
                    "path": path,
                    "summary": op.get("summary", ""),
                    "tags": op.get("tags", []),
                    "auth_required": bool(op.get("security")),
                }
            )
    return {
        "routes": routes,
        "total": len(routes),
        "version": openapi["info"]["version"],
        "title": openapi["info"]["title"],
    }
