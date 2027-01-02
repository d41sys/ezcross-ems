"""Read-only endpoints for engines and algorithms registry."""

import os
import sys
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi import Path as FastAPIPath
from pydantic import BaseModel

from app.core.config import settings
from app.core.deps import get_current_user
from app.models.user import User
from app.schemas.provider import ProviderDescriptor, ProviderServiceKind
from app.services.engine_registry import (
    AlgorithmInfo,
    EngineInfo,
    list_algorithms,
    list_engines,
)
from app.services.providers import ProviderRegistry, get_default_provider_registry
from app.services.run_limits import max_buildings

router = APIRouter(prefix="/engines", tags=["engines"])

CurrentUser = Annotated[User, Depends(get_current_user)]


# ── Response schemas ──────────────────────────────────────────────────────────


class EngineOut(BaseModel):
    id: str
    name: str
    description: str
    license_status: str | None = None

    @classmethod
    def from_info(cls, info: EngineInfo) -> "EngineOut":
        return cls(id=info.id, name=info.name, description=info.description)


class AlgorithmOut(BaseModel):
    id: str
    name: str
    description: str
    service: str
    engine_id: str
    # The most buildings that a run can have. None: it says nothing of that.
    max_buildings: int | None = None

    @classmethod
    def from_info(cls, info: AlgorithmInfo) -> "AlgorithmOut":
        return cls(
            id=info.id,
            name=info.name,
            description=info.description,
            service=info.service,
            engine_id=info.engine_id,
            max_buildings=(
                max_buildings(info.id) if info.service == "optimisation" else None
            ),
        )


def _default_license_locations() -> tuple[Path, ...]:
    """Gurobi's default license search paths for this platform:
    current working directory, user home, and platform install dir."""
    home = Path.home()
    if sys.platform == "darwin":
        platform_dir = Path("/Library/gurobi")
    elif sys.platform.startswith("win"):
        platform_dir = Path(os.environ.get("SystemDrive", "C:")) / "gurobi"
    else:
        platform_dir = Path("/opt/gurobi")
    return (Path.cwd() / "gurobi.lic", home / "gurobi.lic", platform_dir / "gurobi.lic")


@lru_cache(maxsize=1)
def _gurobi_license_configured() -> bool:
    """Lightweight license evidence check, cached for the process lifetime.
    Never imports gurobipy or constructs a Gurobi environment."""
    if settings.GRB_LICENSE_FILE:
        return True
    if settings.GRB_WLSACCESSID and settings.GRB_WLSSECRET and settings.GRB_LICENSEID:
        return True
    return any(p.is_file() for p in _default_license_locations())


# ── Endpoints ─────────────────────────────────────────────────────────────────


@router.get("", response_model=list[EngineOut])
async def get_engines(
    _current_user: CurrentUser,
) -> list[EngineOut]:
    """List all available engines."""
    engines = [EngineOut.from_info(e) for e in list_engines()]
    engines.append(
        EngineOut(
            id="metalearn",
            name="MetaLearn Aggregator (Gurobi)",
            description=(
                "Real research reference implementation — MetaLearnEnv + "
                "DayAheadAgent's Big-M KKT bilevel MILP, solved with Gurobi. "
                "Requires a Gurobi license for non-trivial scenarios."
            ),
            license_status="licensed" if _gurobi_license_configured() else "unlicensed",
        )
    )
    return engines


METALEARN_ALGORITHM = AlgorithmOut(
    id="metalearn_gurobi_aggregator",
    name="Bilevel Aggregator (Gurobi)",
    description="MetaLearn's Big-M KKT bilevel aggregator MILP.",
    service="optimisation",
    engine_id="metalearn",
)


@router.get("/providers", response_model=list[ProviderDescriptor])
async def get_providers(
    _current_user: CurrentUser,
    service_kind: ProviderServiceKind | None = Query(
        default=None, description="Filter by provider service kind"
    ),
    registry: ProviderRegistry = Depends(get_default_provider_registry),
) -> list[ProviderDescriptor]:
    """List registered local algorithm providers and their capabilities."""
    return registry.list_providers(service_kind=service_kind)


@router.get("/{engine_id}/algorithms", response_model=list[AlgorithmOut])
async def get_algorithms(
    engine_id: Annotated[
        str,
        FastAPIPath(min_length=1, max_length=64, pattern=r"^[a-z0-9_-]+$"),
    ],
    _current_user: CurrentUser,
    service: Literal["forecasting", "optimisation"] | None = Query(
        default=None, description="Filter by service type"
    ),
) -> list[AlgorithmOut]:
    """List algorithms for a given engine, optionally filtered by service."""
    if engine_id == "metalearn":
        if service and service != "optimisation":
            return []
        return [METALEARN_ALGORITHM]
    engines = list_engines()
    if not any(e.id == engine_id for e in engines):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Engine '{engine_id}' not found",
        )
    algorithms = list_algorithms(engine_id=engine_id, service=service)
    return [AlgorithmOut.from_info(a) for a in algorithms]
