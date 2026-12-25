"""ConfigService: hierarchical scope resolution for calculation parameters.

Scopes (low → high priority):
    global → workspace → environment → lec → building → asset

Higher-priority scopes overwrite lower-priority entries with the same key.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, TypedDict

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.config_parameter import ConfigParameter
from app.models.enums import Role, WorkspaceRole
from app.models.user import User
from app.repositories import workspace_repository
from app.repositories.environment import get_environment
from app.services.workspace_service import check_permission


class CalculationConfig(TypedDict, total=False):
    """Nested config dict for pure calculation functions.

    Keys match the dot-separated DB key prefix.  For example the DB row with
    key ``costs.capex_eur_per_kw.solar_pv`` maps to
    ``config["costs"]["capex_eur_per_kw"]["solar_pv"]``.
    """

    costs: dict[str, Any]  # capex_eur_per_kw, opex_fraction, lifetime_years, dr
    sizing: dict[str, Any]  # solar_yield_kwh_kwp, roof_density_kwp_m2
    heating: dict[str, Any]  # specific_loss, t_set_default, t_design
    electricity: dict[str, Any]  # base_demand_w_m2
    kpi: dict[str, Any]  # emission_factor, npv_horizon_years
    forecast_pv: dict[str, Any]  # uncertainty, system_loss
    tariffs: dict[str, Any]  # flat_import_eur_kwh, flat_export_eur_kwh
    geo: dict[str, Any]  # country_lat, country_lon
    weather: dict[str, Any]  # station_names
    constants: dict[str, Any]  # hours_per_year


def _set_nested(d: dict[str, Any], key: str, value: Any) -> None:
    """Set *value* in nested dict *d* using a dot-separated *key*."""
    parts = key.split(".")
    node: dict[str, Any] = d
    for part in parts[:-1]:
        existing = node.get(part)
        if not isinstance(existing, dict):
            node[part] = {}
        node = node[part]
    node[parts[-1]] = value


_PRIORITY: dict[str, int] = {
    "global": 1,
    "workspace": 2,
    "environment": 3,
    "lec": 4,
    "building": 5,
    "asset": 6,
}

VALID_SCOPES: frozenset[str] = frozenset(_PRIORITY)
API_CONFIG_SCOPES: frozenset[str] = frozenset({"global", "workspace", "environment"})


def _validate_scope_invariants(scope: str, scope_id: int | None) -> None:
    """Validate internal ConfigService scope and scope_id invariants."""
    if scope not in VALID_SCOPES:
        raise ValueError(
            f"Unknown config scope {scope!r}; expected one of {sorted(VALID_SCOPES)}"
        )
    if scope == "global":
        if scope_id is not None:
            raise ValueError("scope_id must be None for global scope")
    elif scope_id is None:
        raise ValueError(f"scope_id is required for scope={scope!r}")


def _validate_api_scope(scope: str, scope_id: int | None) -> None:
    """Validate API-exposed config scope and scope_id invariants."""
    if scope not in API_CONFIG_SCOPES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                f"Invalid config scope {scope!r}; "
                f"expected one of {sorted(API_CONFIG_SCOPES)}"
            ),
        )
    if scope == "global":
        if scope_id is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="scope_id must be null for global scope",
            )
    elif scope_id is None or scope_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"scope_id must be a positive integer for {scope!r} scope",
        )


async def _authorize_workspace_access(
    db: AsyncSession,
    user: User,
    workspace_id: int,
    *,
    require_admin: bool,
) -> None:
    """Verify workspace exists and user is platform ADMIN or a member (optionally ADMIN+)."""
    workspace = await workspace_repository.get_by_id(db, workspace_id)
    if workspace is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found",
        )
    if user.role == Role.ADMIN:
        return
    member = await workspace_repository.get_member(db, workspace_id, user.id)
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You are not a member of this workspace",
        )
    if require_admin:
        check_permission(member, WorkspaceRole.ADMIN)


async def _authorize_environment_access(
    db: AsyncSession,
    user: User,
    environment_id: int,
) -> None:
    """Verify environment exists and is owned by *user* or platform ADMIN (404 otherwise)."""
    environment = await get_environment(db, environment_id)
    if environment is None or (
        environment.user_id != user.id and user.role != Role.ADMIN
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Environment not found",
        )


def _build_scope_conditions(
    *,
    workspace_id: int | None,
    environment_id: int | None,
    lec_id: int | None,
    building_id: int | None,
    asset_id: int | None,
) -> list[Any]:
    """Build the OR-ed scope filter list, including global by default."""
    conditions: list[Any] = [ConfigParameter.scope == "global"]
    if workspace_id is not None:
        conditions.append(
            (ConfigParameter.scope == "workspace")
            & (ConfigParameter.scope_id == workspace_id)
        )
    if environment_id is not None:
        conditions.append(
            (ConfigParameter.scope == "environment")
            & (ConfigParameter.scope_id == environment_id)
        )
    if lec_id is not None:
        conditions.append(
            (ConfigParameter.scope == "lec") & (ConfigParameter.scope_id == lec_id)
        )
    if building_id is not None:
        conditions.append(
            (ConfigParameter.scope == "building")
            & (ConfigParameter.scope_id == building_id)
        )
    if asset_id is not None:
        conditions.append(
            (ConfigParameter.scope == "asset") & (ConfigParameter.scope_id == asset_id)
        )
    return conditions


class ConfigService:
    @staticmethod
    async def get(
        db: AsyncSession,
        key: str,
        *,
        environment_id: int | None = None,
        workspace_id: int | None = None,
        lec_id: int | None = None,
        building_id: int | None = None,
        asset_id: int | None = None,
    ) -> Any:
        """Resolve a single key with full scope priority.

        Returns ``None`` if the key is not found in any scope.
        """
        conditions = _build_scope_conditions(
            workspace_id=workspace_id,
            environment_id=environment_id,
            lec_id=lec_id,
            building_id=building_id,
            asset_id=asset_id,
        )

        stmt = select(ConfigParameter).where(
            ConfigParameter.key == key,
            or_(*conditions),
        )
        result = await db.execute(stmt)
        rows = list(result.scalars().all())

        best: ConfigParameter | None = None
        best_priority = 0
        for row in rows:
            p = _PRIORITY.get(row.scope, 0)
            if p > best_priority:
                best_priority = p
                best = row

        return best.value_json if best is not None else None

    @staticmethod
    async def get_calculation_config(
        db: AsyncSession,
        *,
        environment_id: int | None = None,
        workspace_id: int | None = None,
        lec_id: int | None = None,
        building_id: int | None = None,
        asset_id: int | None = None,
    ) -> CalculationConfig:
        """Fetch all matching config params and resolve into a nested config dict.

        Resolution priority (highest wins):
            asset > building > lec > environment > workspace > global

        Any of the *_id parameters can be omitted; that scope is then skipped.
        """
        conditions = _build_scope_conditions(
            workspace_id=workspace_id,
            environment_id=environment_id,
            lec_id=lec_id,
            building_id=building_id,
            asset_id=asset_id,
        )

        stmt = select(ConfigParameter).where(or_(*conditions))
        result = await db.execute(stmt)
        rows = list(result.scalars().all())

        # Apply in priority order: global first, workspace second, environment last.
        # Higher-priority entries overwrite lower-priority ones for the same key.
        sorted_rows = sorted(rows, key=lambda r: _PRIORITY.get(r.scope, 0))

        config: dict[str, Any] = {}
        for row in sorted_rows:
            _set_nested(config, row.key, row.value_json)

        return config  # type: ignore[return-value]

    @staticmethod
    async def set_param(
        db: AsyncSession,
        key: str,
        value: Any,
        scope: str,
        scope_id: int | None,
        updated_by: int | None = None,
        description: str | None = None,
    ) -> ConfigParameter:
        """Upsert a config parameter (INSERT … ON CONFLICT DO UPDATE)."""
        _validate_scope_invariants(scope, scope_id)
        stmt = (
            pg_insert(ConfigParameter)
            .values(
                scope=scope,
                scope_id=scope_id,
                key=key,
                value_json=value,
                updated_by=updated_by,
                description=description,
            )
            .on_conflict_do_update(
                constraint="uq_config_scope_key",
                set_={
                    "value_json": value,
                    "updated_by": updated_by,
                    "description": description,
                },
            )
        )
        await db.execute(stmt)
        await db.flush()

        # Fetch the row back
        if scope_id is None:
            fetch_stmt = select(ConfigParameter).where(
                ConfigParameter.scope == scope,
                ConfigParameter.scope_id.is_(None),
                ConfigParameter.key == key,
            )
        else:
            fetch_stmt = select(ConfigParameter).where(
                ConfigParameter.scope == scope,
                ConfigParameter.scope_id == scope_id,
                ConfigParameter.key == key,
            )
        fetch_result = await db.execute(fetch_stmt)
        row = fetch_result.scalar_one()
        await db.commit()
        return row

    @staticmethod
    async def set_many(
        db: AsyncSession,
        *,
        scope: str,
        scope_id: int | None,
        parameters: dict[str, Any],
        updated_by: int | None = None,
    ) -> dict[str, Any]:
        """Upsert every key in *parameters* for the given scope in one transaction."""
        _validate_scope_invariants(scope, scope_id)
        if not parameters:
            return {}

        if scope_id is not None:
            rows = [
                {
                    "scope": scope,
                    "scope_id": scope_id,
                    "key": key,
                    "value_json": value,
                    "updated_by": updated_by,
                }
                for key, value in parameters.items()
            ]
            insert_stmt = pg_insert(ConfigParameter).values(rows)
            upsert_stmt = insert_stmt.on_conflict_do_update(
                constraint="uq_config_scope_key",
                set_={
                    "value_json": insert_stmt.excluded.value_json,
                    "updated_by": insert_stmt.excluded.updated_by,
                },
            )
            await db.execute(upsert_stmt)
            await db.commit()
            return parameters

        # Postgres UNIQUE (scope, scope_id, key) treats NULL scope_id values as
        # distinct, so global-scope batch upserts cannot rely on ON CONFLICT.
        keys = list(parameters.keys())
        existing_result = await db.execute(
            select(ConfigParameter).where(
                ConfigParameter.scope == scope,
                ConfigParameter.scope_id.is_(None),
                ConfigParameter.key.in_(keys),
            )
        )
        existing_by_key: dict[str, list[ConfigParameter]] = {}
        for row in existing_result.scalars().all():
            existing_by_key.setdefault(row.key, []).append(row)

        new_rows: list[ConfigParameter] = []
        for key, value in parameters.items():
            matched = existing_by_key.get(key)
            if matched:
                for row in matched:
                    row.value_json = value
                    row.updated_by = updated_by
            else:
                new_rows.append(
                    ConfigParameter(
                        scope=scope,
                        scope_id=None,
                        key=key,
                        value_json=value,
                        updated_by=updated_by,
                    )
                )

        if new_rows:
            db.add_all(new_rows)
        await db.commit()
        return parameters

    @staticmethod
    async def get_scope_map(
        db: AsyncSession,
        *,
        scope: str,
        scope_id: int | None,
    ) -> dict[str, Any]:
        """Return all params at this exact (scope, scope_id) as a flat key→value map."""
        rows = await ConfigService.list_params(db, scope=scope, scope_id=scope_id)
        return {row.key: row.value_json for row in rows}

    @staticmethod
    async def get_scope_maps(
        db: AsyncSession,
        *,
        scope: str,
        scope_ids: Sequence[int],
    ) -> dict[int, dict[str, Any]]:
        """Return ``get_scope_map`` for several scope ids with one query."""
        maps: dict[int, dict[str, Any]] = {scope_id: {} for scope_id in scope_ids}
        if not maps:
            return maps
        result = await db.execute(
            select(ConfigParameter).where(
                ConfigParameter.scope == scope,
                ConfigParameter.scope_id.in_(list(maps)),
            )
        )
        for row in result.scalars().all():
            if row.scope_id is not None:
                maps[row.scope_id][row.key] = row.value_json
        return maps

    @staticmethod
    async def list_params(
        db: AsyncSession,
        scope: str,
        scope_id: int | None = None,
    ) -> list[ConfigParameter]:
        """List all params for a given scope (and optional scope_id)."""
        stmt = select(ConfigParameter).where(ConfigParameter.scope == scope)
        if scope_id is not None:
            stmt = stmt.where(ConfigParameter.scope_id == scope_id)
        else:
            stmt = stmt.where(ConfigParameter.scope_id.is_(None))
        result = await db.execute(stmt)
        return list(result.scalars().all())

    @staticmethod
    async def authorize_read(
        db: AsyncSession,
        user: User,
        scope: str,
        scope_id: int | None,
    ) -> None:
        """Authorize reading config parameters for the requested API scope."""
        _validate_api_scope(scope, scope_id)

        if scope == "global":
            return

        if scope_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"scope_id must be a positive integer for {scope!r} scope",
            )

        if scope == "workspace":
            await _authorize_workspace_access(db, user, scope_id, require_admin=False)
            return

        if scope == "environment":
            await _authorize_environment_access(db, user, scope_id)
            return

    @staticmethod
    async def authorize_write(
        db: AsyncSession,
        user: User,
        scope: str,
        scope_id: int | None,
    ) -> None:
        """Authorize writing config parameters for the requested API scope."""
        _validate_api_scope(scope, scope_id)

        if scope == "global":
            if user.role != Role.ADMIN:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Only ADMIN users can modify global config parameters",
                )
            return

        if scope_id is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"scope_id must be a positive integer for {scope!r} scope",
            )

        if scope == "workspace":
            await _authorize_workspace_access(db, user, scope_id, require_admin=True)
            return

        if scope == "environment":
            await _authorize_environment_access(db, user, scope_id)
            return

    @staticmethod
    async def list_params_for_user(
        db: AsyncSession,
        user: User,
        *,
        scope: str,
        scope_id: int | None = None,
    ) -> list[ConfigParameter]:
        """Authorize and list config parameters for a user-accessible scope."""
        await ConfigService.authorize_read(db, user, scope, scope_id)
        return await ConfigService.list_params(db, scope=scope, scope_id=scope_id)

    @staticmethod
    async def set_param_for_user(
        db: AsyncSession,
        user: User,
        *,
        key: str,
        value: Any,
        scope: str,
        scope_id: int | None = None,
        description: str | None = None,
    ) -> ConfigParameter:
        """Authorize and upsert a config parameter for a user-accessible scope."""
        await ConfigService.authorize_write(db, user, scope, scope_id)
        return await ConfigService.set_param(
            db,
            key=key,
            value=value,
            scope=scope,
            scope_id=scope_id,
            updated_by=user.id,
            description=description,
        )
