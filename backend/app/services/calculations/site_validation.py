"""Pure site-model validation engine shared across API and algorithm providers.

Implements the canonical DigiRES / ezcross-ems site validation rule catalog
defined in ``spec/site-validation-cases/README.md``.

This module is strictly pure: no database access, no I/O, dict in / dict out.
"""

from __future__ import annotations

import math
from typing import Any, Literal, TypeGuard

Severity = Literal["error", "warning"]

CANONICAL_ASSET_TYPES: frozenset[str] = frozenset(
    {
        "SOLAR_PV",
        "SOLAR_THERMAL",
        "BATTERY",
        "EV_CHARGER",
        "HEAT_PUMP",
        "THERMAL_STORAGE",
        "BOILER",
        "CHP",
        "P2X",
        "GRID",
        "ELECTRICITY_DEMAND",
        "HEAT_DEMAND",
        "BUS",
    }
)

VALID_CARRIERS: frozenset[str] = frozenset({"electricity", "heat"})

ASSET_CARRIERS: dict[str, frozenset[str]] = {
    "SOLAR_PV": frozenset({"electricity"}),
    "SOLAR_THERMAL": frozenset({"heat"}),
    "BATTERY": frozenset({"electricity"}),
    "EV_CHARGER": frozenset({"electricity"}),
    "HEAT_PUMP": frozenset({"electricity", "heat"}),
    "THERMAL_STORAGE": frozenset({"heat"}),
    "BOILER": frozenset({"heat"}),
    "CHP": frozenset({"electricity", "heat"}),
    "P2X": frozenset({"electricity", "heat"}),
    "GRID": frozenset({"electricity"}),
    "ELECTRICITY_DEMAND": frozenset({"electricity"}),
    "HEAT_DEMAND": frozenset({"heat"}),
    "BUS": frozenset({"electricity", "heat"}),
}

CAPACITY_REQUIRED_TYPES: frozenset[str] = frozenset(
    {
        "SOLAR_PV",
        "SOLAR_THERMAL",
        "BATTERY",
        "EV_CHARGER",
        "HEAT_PUMP",
        "THERMAL_STORAGE",
        "BOILER",
        "CHP",
        "P2X",
    }
)

STORAGE_REQUIRED_TYPES: frozenset[str] = frozenset({"BATTERY", "THERMAL_STORAGE"})

ELECTRIC_LOAD_TYPES: frozenset[str] = frozenset(
    {"ELECTRICITY_DEMAND", "EV_CHARGER", "HEAT_PUMP"}
)
ELECTRIC_SUPPLY_TYPES: frozenset[str] = frozenset(
    {"GRID", "SOLAR_PV", "CHP", "BATTERY"}
)

HEAT_LOAD_TYPES: frozenset[str] = frozenset({"HEAT_DEMAND"})
HEAT_SUPPLY_TYPES: frozenset[str] = frozenset(
    {"HEAT_PUMP", "BOILER", "CHP", "SOLAR_THERMAL", "THERMAL_STORAGE"}
)


def _is_finite_number(value: Any) -> TypeGuard[int | float]:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _as_str(value: Any) -> str:
    return "" if value is None else str(value)


def _make_issue(
    code: str,
    severity: Severity,
    target_id: str,
    message: str,
) -> dict[str, str]:
    return {
        "code": code,
        "severity": severity,
        "target_id": target_id,
        "message": message,
    }


def _supported_carriers(asset: dict[str, Any]) -> frozenset[str]:
    asset_type = asset.get("asset_type")
    if asset_type == "BUS":
        bus_carrier = asset.get("carrier")
        if bus_carrier is not None:
            if isinstance(bus_carrier, str) and bus_carrier in VALID_CARRIERS:
                return frozenset({bus_carrier})
            return frozenset()
        return ASSET_CARRIERS["BUS"]
    if isinstance(asset_type, str):
        return ASSET_CARRIERS.get(asset_type, frozenset())
    return frozenset()


def _check_capacity(
    asset: dict[str, Any], asset_type: str, asset_id: str
) -> dict[str, str] | None:
    reasons: list[str] = []
    capacity_kw = asset.get("capacity_kw")
    if asset_type in CAPACITY_REQUIRED_TYPES:
        if not _is_finite_number(capacity_kw) or capacity_kw <= 0:
            reasons.append("capacity_kw must be > 0")
    elif capacity_kw is not None:
        if not _is_finite_number(capacity_kw) or capacity_kw <= 0:
            reasons.append("capacity_kw must be > 0")

    storage_kwh = asset.get("storage_kwh")
    if asset_type in STORAGE_REQUIRED_TYPES:
        if not _is_finite_number(storage_kwh) or storage_kwh <= 0:
            reasons.append("storage_kwh must be > 0")
    elif storage_kwh is not None:
        if not _is_finite_number(storage_kwh) or storage_kwh <= 0:
            reasons.append("storage_kwh must be > 0")

    if not reasons:
        return None
    return _make_issue(
        "INVALID_CAPACITY",
        "error",
        asset_id,
        f"Asset '{asset_id}' has invalid capacity: {'; '.join(reasons)}",
    )


def _check_efficiency(
    asset: dict[str, Any], asset_type: str, asset_id: str
) -> dict[str, str] | None:
    reasons: list[str] = []
    if asset_type == "HEAT_PUMP":
        cop = asset.get("cop")
        if cop is not None and (not _is_finite_number(cop) or cop <= 1 or cop > 8):
            reasons.append("HEAT_PUMP cop must be in (1, 8]")
    elif asset_type == "CHP":
        eff = asset.get("efficiency")
        if eff is not None and (not _is_finite_number(eff) or eff <= 0 or eff > 1):
            reasons.append("CHP efficiency must be in (0, 1]")

        el_eff = asset.get("electric_efficiency")
        th_eff = asset.get("thermal_efficiency")
        el_valid = _is_finite_number(el_eff) and 0 < el_eff <= 1
        th_valid = _is_finite_number(th_eff) and 0 < th_eff <= 1
        if el_eff is not None and not el_valid:
            reasons.append("CHP electric_efficiency must be in (0, 1]")
        if th_eff is not None and not th_valid:
            reasons.append("CHP thermal_efficiency must be in (0, 1]")
        if (
            _is_finite_number(el_eff)
            and _is_finite_number(th_eff)
            and el_valid
            and th_valid
            and el_eff + th_eff > 1.0
        ):
            reasons.append("CHP electric_efficiency + thermal_efficiency must be <= 1")
    else:
        eff = asset.get("efficiency")
        if eff is not None and (not _is_finite_number(eff) or eff <= 0 or eff > 1):
            reasons.append("efficiency must be in (0, 1]")

    if not reasons:
        return None
    return _make_issue(
        "INVALID_EFFICIENCY",
        "error",
        asset_id,
        f"Asset '{asset_id}' has invalid efficiency: {'; '.join(reasons)}",
    )


def _check_soc_bounds(asset: dict[str, Any], asset_id: str) -> dict[str, str] | None:
    min_soc = asset.get("min_soc")
    max_soc = asset.get("max_soc")
    initial_soc = asset.get("initial_soc")
    if min_soc is None and max_soc is None and initial_soc is None:
        return None

    reasons: list[str] = []
    min_valid = min_soc is None or (
        _is_finite_number(min_soc) and 0.0 <= min_soc <= 1.0
    )
    max_valid = max_soc is None or (
        _is_finite_number(max_soc) and 0.0 <= max_soc <= 1.0
    )
    init_valid = initial_soc is None or (
        _is_finite_number(initial_soc) and 0.0 <= initial_soc <= 1.0
    )

    if not min_valid:
        reasons.append("min_soc must be within [0, 1]")
    if not max_valid:
        reasons.append("max_soc must be within [0, 1]")
    if not init_valid:
        reasons.append("initial_soc must be within [0, 1]")

    eff_min = float(min_soc) if (_is_finite_number(min_soc) and min_valid) else 0.0
    eff_max = float(max_soc) if (_is_finite_number(max_soc) and max_valid) else 1.0

    if min_valid and max_valid and eff_min > eff_max:
        reasons.append("min_soc must be <= max_soc")
    elif (
        init_valid
        and _is_finite_number(initial_soc)
        and (float(initial_soc) < eff_min or float(initial_soc) > eff_max)
    ):
        reasons.append("initial_soc must be within [min_soc, max_soc]")

    if not reasons:
        return None
    return _make_issue(
        "CONFLICTING_SOC_BOUNDS",
        "error",
        asset_id,
        f"Asset '{asset_id}' has conflicting SoC bounds: {'; '.join(reasons)}",
    )


def validate_site_model(site: dict[str, Any]) -> dict[str, Any]:
    """Validate a canonical site model dictionary and return deterministic issues.

    Args:
        site: Dictionary with ``assets`` (list of asset dicts), ``connections``
            (list of connection dicts), optional ``id`` (str), and optional
            ``grid_export_limit_kw`` (float | None).

    Returns:
        Dictionary ``{"valid": bool, "issues": list[dict[str, str]]}`` where
        ``issues`` is sorted ascending by ``(code, target_id, severity)`` and
        ``valid`` is ``True`` iff no issue has ``severity == "error"``.
    """
    raw_site_id = site.get("id")
    site_id = raw_site_id if (isinstance(raw_site_id, str) and raw_site_id) else "site"

    assets: list[dict[str, Any]] = list(site.get("assets") or [])
    connections: list[dict[str, Any]] = list(site.get("connections") or [])

    issues: list[dict[str, str]] = []
    seen_asset_ids: set[str] = set()
    duplicate_asset_ids: set[str] = set()
    assets_by_id: dict[str, dict[str, Any]] = {}

    has_electric_load = False
    has_electric_supply = False
    has_heat_load = False
    has_heat_supply = False
    has_battery = False
    non_curtailable_pv_ids: list[str] = []

    for asset in assets:
        asset_id = _as_str(asset.get("id"))
        if asset_id in seen_asset_ids:
            if asset_id not in duplicate_asset_ids:
                duplicate_asset_ids.add(asset_id)
                issues.append(
                    _make_issue(
                        "DUPLICATE_ASSET_ID",
                        "error",
                        asset_id,
                        f"Duplicate asset id '{asset_id}'",
                    )
                )
            continue

        seen_asset_ids.add(asset_id)
        assets_by_id[asset_id] = asset

        raw_asset_type = asset.get("asset_type")
        asset_type = _as_str(raw_asset_type)
        if (
            not isinstance(raw_asset_type, str)
            or asset_type not in CANONICAL_ASSET_TYPES
        ):
            issues.append(
                _make_issue(
                    "INVALID_ASSET_TYPE",
                    "error",
                    asset_id,
                    f"Asset '{asset_id}' has unsupported asset_type '{asset_type}'",
                )
            )
            continue

        if asset_type in ELECTRIC_LOAD_TYPES:
            has_electric_load = True
        if asset_type in ELECTRIC_SUPPLY_TYPES:
            has_electric_supply = True
        if asset_type in HEAT_LOAD_TYPES:
            has_heat_load = True
        if asset_type in HEAT_SUPPLY_TYPES:
            has_heat_supply = True
        if asset_type == "BATTERY":
            has_battery = True
        if asset_type == "SOLAR_PV" and asset.get("curtailment_allowed") is False:
            non_curtailable_pv_ids.append(asset_id)

        cap_issue = _check_capacity(asset, asset_type, asset_id)
        if cap_issue is not None:
            issues.append(cap_issue)

        eff_issue = _check_efficiency(asset, asset_type, asset_id)
        if eff_issue is not None:
            issues.append(eff_issue)

        soc_issue = _check_soc_bounds(asset, asset_id)
        if soc_issue is not None:
            issues.append(soc_issue)

    seen_connections: set[tuple[str, str, str]] = set()
    for conn in connections:
        source_id = _as_str(conn.get("source_id"))
        target_id = _as_str(conn.get("target_id"))
        carrier = _as_str(conn.get("carrier"))
        raw_conn_id = conn.get("id")
        conn_id = (
            raw_conn_id
            if (isinstance(raw_conn_id, str) and raw_conn_id)
            else f"{source_id}->{target_id}:{carrier}"
        )

        if source_id == target_id:
            issues.append(
                _make_issue(
                    "SELF_LOOP_CONNECTION",
                    "error",
                    conn_id,
                    f"Connection '{conn_id}' connects asset '{source_id}' to itself",
                )
            )

        source_asset = assets_by_id.get(source_id)
        target_asset = assets_by_id.get(target_id)
        if source_asset is None or target_asset is None:
            issues.append(
                _make_issue(
                    "DANGLING_CONNECTION",
                    "error",
                    conn_id,
                    f"Connection '{conn_id}' references missing asset(s): "
                    f"source='{source_id}', target='{target_id}'",
                )
            )

        first_id, second_id = (
            (source_id, target_id) if source_id <= target_id else (target_id, source_id)
        )
        edge_key = (first_id, second_id, carrier)
        if edge_key in seen_connections:
            issues.append(
                _make_issue(
                    "DUPLICATE_CONNECTION",
                    "error",
                    conn_id,
                    f"Duplicate connection '{conn_id}' between '{source_id}' and "
                    f"'{target_id}' on carrier '{carrier}'",
                )
            )
        else:
            seen_connections.add(edge_key)

        if carrier not in VALID_CARRIERS:
            issues.append(
                _make_issue(
                    "CARRIER_MISMATCH",
                    "error",
                    conn_id,
                    f"Connection '{conn_id}' uses unsupported carrier '{carrier}'",
                )
            )
        elif source_asset is not None and target_asset is not None:
            src_type = source_asset.get("asset_type")
            dst_type = target_asset.get("asset_type")
            if (
                isinstance(src_type, str)
                and src_type in CANONICAL_ASSET_TYPES
                and isinstance(dst_type, str)
                and dst_type in CANONICAL_ASSET_TYPES
            ):
                src_carriers = _supported_carriers(source_asset)
                dst_carriers = _supported_carriers(target_asset)
                if carrier not in src_carriers or carrier not in dst_carriers:
                    issues.append(
                        _make_issue(
                            "CARRIER_MISMATCH",
                            "error",
                            conn_id,
                            f"Connection '{conn_id}' carrier '{carrier}' is incompatible "
                            f"with '{source_id}' ({src_type}) and '{target_id}' ({dst_type})",
                        )
                    )

    if has_electric_load and not has_electric_supply:
        issues.append(
            _make_issue(
                "MISSING_ELECTRIC_SUPPLY",
                "error",
                site_id,
                f"Site '{site_id}' has electrical demand without any electrical supply asset",
            )
        )

    if has_heat_load and not has_heat_supply:
        issues.append(
            _make_issue(
                "MISSING_HEAT_SUPPLY",
                "error",
                site_id,
                f"Site '{site_id}' has heat demand without any heat supply asset",
            )
        )

    grid_export_limit_kw = site.get("grid_export_limit_kw")
    if (
        _is_finite_number(grid_export_limit_kw)
        and grid_export_limit_kw == 0
        and not has_battery
    ):
        for pv_id in non_curtailable_pv_ids:
            issues.append(
                _make_issue(
                    "CONFLICTING_ZERO_EXPORT_PV",
                    "warning",
                    pv_id,
                    f"Zero-export site '{site_id}' has SOLAR_PV '{pv_id}' with "
                    f"curtailment_allowed=false and no BATTERY storage",
                )
            )

    issues.sort(key=lambda item: (item["code"], item["target_id"], item["severity"]))
    valid = not any(item["severity"] == "error" for item in issues)
    return {"valid": valid, "issues": issues}
