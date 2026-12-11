"""EU AFIR (2023/1804) Megawatt EV Charging Corridor Hub & BESS Booster Sizing Engine.

Pure, deterministic, stdlib-only calculation module for highway LDV/HDV megawatt
charging hubs along EU TEN-T corridors under congested MV/HV grid connections:

1. EU AFIR (Regulation (EU) 2023/1804) Art. 3 & Art. 4 compliance evaluation across
   TEN-T core and comprehensive corridors for 2025, 2027, 2030, and 2035 milestones
   (LDV 400/600 kW pools with >=150 kW points; HDV 1,400/2,800/3,600 kW pools with
   >=350 kW and optional 1,000 kW MCS points; overnight safe-parking 100 kW bays).
2. Multi-class EV session fulfillment simulator (LDV, HDV CCS, HDV MCS, overnight HDV)
   with exact continuous-time piecewise CC-CV battery taper integration, best-fit
   stall allocation, queuing, and dynamic power sharing (fair, proportional, priority).
3. Exact O(T log T) two-heap convex piecewise-linear Bellman DP (Slope Trick with
   periodic renormalization) for co-located BESS booster dispatch against spot and
   negative electricity prices, canopy PV, hard MV grid import cap, peak demand charge,
   asymmetric efficiencies, standby loss, degradation cost, VoLL shortage penalty, and
   terminal SoC bounds — with exact grid-only baseline parity.
4. Exact binary-search minimum BESS booster sizing (kW, kWh) for zero unserved
   charging energy, plus grid-upgrade-avoidance and tariff-arbitrage NPV/payback.

Layer contract: pure calculation module (dict-in / dict-out, stdlib only, zero DB/IO/
network/env/time side effects, math.fsum exclusively, zero caller mutation).
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

# ---------------------------------------------------------------------------
# Constants & EU AFIR (2023/1804) Regulatory Tables
# ---------------------------------------------------------------------------

_VALID_CORRIDOR_TIERS: frozenset[str] = frozenset({"ten_t_core", "ten_t_comprehensive"})
_VALID_MILESTONES: tuple[int, ...] = (2025, 2027, 2030, 2035)
_VALID_POWER_SHARING_MODES: frozenset[str] = frozenset(
    {"fair", "proportional", "priority"}
)
_VALID_VEHICLE_CLASSES: frozenset[str] = frozenset(
    {"ldv", "hdv_ccs", "hdv_mcs", "hdv_overnight"}
)
_VALID_DISPENSER_TYPES: frozenset[str] = frozenset(
    {"ldv_fast", "hdv_ccs", "hdv_mcs", "overnight_hdv"}
)

_DEFAULT_DISPENSER_COMPATIBILITY: dict[str, tuple[str, ...]] = {
    "ldv_fast": ("ldv",),
    "hdv_ccs": ("hdv_ccs", "ldv"),
    "hdv_mcs": ("hdv_mcs", "hdv_ccs"),
    "overnight_hdv": ("hdv_overnight", "hdv_ccs"),
}

# Lower tier rank preferred first during best-fit stall matching so LDVs do not
# displace HDVs from megawatt stalls when LDV stalls are free.
_DISPENSER_TIER_RANK: dict[str, int] = {
    "overnight_hdv": 0,
    "ldv_fast": 1,
    "hdv_ccs": 2,
    "hdv_mcs": 3,
}

_DEFAULT_CLASS_PRIORITY: dict[str, float] = {
    "hdv_mcs": 3.0,
    "hdv_ccs": 2.0,
    "ldv": 1.0,
    "hdv_overnight": 0.5,
}


@dataclass(frozen=True, slots=True)
class _AfirRuleSpec:
    rule_id: str
    article: str
    vehicle_class: str
    min_pool_kw: float
    min_high_power_points: int
    min_point_kw: float


# EU Regulation (EU) 2023/1804 Art. 3(4) LDV corridor pool milestones
_AFIR_LDV_RULES: dict[tuple[str, int], _AfirRuleSpec] = {
    ("ten_t_core", 2025): _AfirRuleSpec(
        "afir_art3_ldv_core_2025", "Art. 3(4)(a)(i)", "ldv", 400.0, 1, 150.0
    ),
    ("ten_t_core", 2027): _AfirRuleSpec(
        "afir_art3_ldv_core_2027", "Art. 3(4)(a)(ii)", "ldv", 600.0, 2, 150.0
    ),
    ("ten_t_core", 2030): _AfirRuleSpec(
        "afir_art3_ldv_core_2030", "Art. 3(4)(a)(ii)", "ldv", 600.0, 2, 150.0
    ),
    ("ten_t_core", 2035): _AfirRuleSpec(
        "afir_art3_ldv_core_2035", "Art. 3(4)(a)(ii)", "ldv", 600.0, 2, 150.0
    ),
    ("ten_t_comprehensive", 2025): _AfirRuleSpec(
        "afir_art3_ldv_comp_2025", "Art. 3(4)(b) prep", "ldv", 400.0, 1, 150.0
    ),
    ("ten_t_comprehensive", 2027): _AfirRuleSpec(
        "afir_art3_ldv_comp_2027", "Art. 3(4)(b)(i)", "ldv", 400.0, 1, 150.0
    ),
    ("ten_t_comprehensive", 2030): _AfirRuleSpec(
        "afir_art3_ldv_comp_2030", "Art. 3(4)(b)(ii)", "ldv", 400.0, 1, 150.0
    ),
    ("ten_t_comprehensive", 2035): _AfirRuleSpec(
        "afir_art3_ldv_comp_2035", "Art. 3(4)(b)(iii)", "ldv", 600.0, 2, 150.0
    ),
}

# EU Regulation (EU) 2023/1804 Art. 4(1) HDV corridor pool milestones
_AFIR_HDV_RULES: dict[tuple[str, int], _AfirRuleSpec] = {
    ("ten_t_core", 2025): _AfirRuleSpec(
        "afir_art4_hdv_core_2025", "Art. 4(1)(a)", "hdv", 1400.0, 1, 350.0
    ),
    ("ten_t_core", 2027): _AfirRuleSpec(
        "afir_art4_hdv_core_2027", "Art. 4(1)(b)", "hdv", 2800.0, 2, 350.0
    ),
    ("ten_t_core", 2030): _AfirRuleSpec(
        "afir_art4_hdv_core_2030", "Art. 4(1)(c)", "hdv", 3600.0, 2, 350.0
    ),
    ("ten_t_core", 2035): _AfirRuleSpec(
        "afir_art4_hdv_core_2035", "Art. 4(1)(c)+MCS", "hdv", 3600.0, 2, 350.0
    ),
    ("ten_t_comprehensive", 2025): _AfirRuleSpec(
        "afir_art4_hdv_comp_2025", "Art. 4(1)(a)", "hdv", 1400.0, 1, 350.0
    ),
    ("ten_t_comprehensive", 2027): _AfirRuleSpec(
        "afir_art4_hdv_comp_2027", "Art. 4(1)(b)", "hdv", 1400.0, 1, 350.0
    ),
    ("ten_t_comprehensive", 2030): _AfirRuleSpec(
        "afir_art4_hdv_comp_2030", "Art. 4(1)(d)", "hdv", 1400.0, 1, 350.0
    ),
    ("ten_t_comprehensive", 2035): _AfirRuleSpec(
        "afir_art4_hdv_comp_2035", "Art. 4(1)(d) exp", "hdv", 2800.0, 2, 350.0
    ),
}

# EU Regulation (EU) 2023/1804 Art. 4(1)(e) safe & secure overnight parking areas
_AFIR_SAFE_PARKING_RULES: dict[int, _AfirRuleSpec] = {
    2025: _AfirRuleSpec(
        "afir_art4_parking_2025", "Art. 4(1)(e) prep", "hdv_overnight", 0.0, 0, 100.0
    ),
    2027: _AfirRuleSpec(
        "afir_art4_parking_2027", "Art. 4(1)(e)(i)", "hdv_overnight", 200.0, 2, 100.0
    ),
    2030: _AfirRuleSpec(
        "afir_art4_parking_2030", "Art. 4(1)(e)(ii)", "hdv_overnight", 400.0, 4, 100.0
    ),
    2035: _AfirRuleSpec(
        "afir_art4_parking_2035", "Art. 4(1)(e)(ii)", "hdv_overnight", 400.0, 4, 100.0
    ),
}

_MCS_MIN_POINT_KW: float = 1000.0
_RENORM_LOW: float = 1e-6
_RENORM_HIGH: float = 1e6
_EPS: float = 1e-12


# ---------------------------------------------------------------------------
# Strict Input Validation Helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number, got {type(value).__name__}")
    val = float(value)
    if not math.isfinite(val):
        raise ValueError(f"{name} must be finite, got {value!r}")
    if min_value is not None:
        if strict_min and val <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {val}")
        if not strict_min and val < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {val}")
    if max_value is not None:
        if strict_max and val >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {val}")
        if not strict_max and val > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {val}")
    return val


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}, got {value}")
    return value


def _require_float_series(
    value: Any,
    name: str,
    *,
    allow_empty: bool = False,
    expected_len: int | None = None,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
) -> list[float]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence of finite numbers")
    if not allow_empty and len(value) == 0:
        raise ValueError(f"{name} must be non-empty")
    if expected_len is not None and len(value) != expected_len:
        raise ValueError(f"{name} length must equal {expected_len}, got {len(value)}")
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _require_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
                strict_min=strict_min,
            )
        )
    return out


# ---------------------------------------------------------------------------
# 1. EU AFIR (2023/1804) Art. 3 & Art. 4 Compliance Engine
# ---------------------------------------------------------------------------


def _evaluate_single_afir_rule(
    spec: _AfirRuleSpec,
    chargers_kw: Sequence[float],
    effective_ceiling_kw: float | None,
) -> dict[str, Any]:
    installed_pool_kw = math.fsum(chargers_kw)
    effective_pool_kw = (
        min(installed_pool_kw, effective_ceiling_kw)
        if effective_ceiling_kw is not None
        else installed_pool_kw
    )
    pool_power_deficit_kw = max(0.0, spec.min_pool_kw - effective_pool_kw)
    nameplate_power_deficit_kw = max(0.0, spec.min_pool_kw - installed_pool_kw)
    qualifying_points = 0
    for p_kw in chargers_kw:
        if p_kw >= spec.min_point_kw - _EPS:
            qualifying_points += 1
    point_count_deficit = max(0, spec.min_high_power_points - qualifying_points)
    compliant = (
        pool_power_deficit_kw <= 1e-9
        and nameplate_power_deficit_kw <= 1e-9
        and point_count_deficit == 0
    )

    actions: list[str] = []
    recommended_new_points = point_count_deficit
    power_from_new_points_kw = recommended_new_points * spec.min_point_kw
    remaining_nameplate_kw = max(
        0.0, nameplate_power_deficit_kw - power_from_new_points_kw
    )
    if recommended_new_points > 0:
        actions.append(
            f"Install {recommended_new_points} additional >={spec.min_point_kw:.0f} kW "
            f"{spec.vehicle_class.upper()} charging point(s)"
        )
    if remaining_nameplate_kw > 1e-9:
        actions.append(
            f"Add {remaining_nameplate_kw:.1f} kW additional {spec.vehicle_class.upper()} "
            "pool dispenser capacity"
        )
    grid_or_bess_deficit_kw = max(
        0.0, pool_power_deficit_kw - nameplate_power_deficit_kw
    )
    if grid_or_bess_deficit_kw > 1e-9:
        actions.append(
            f"Add {grid_or_bess_deficit_kw:.1f} kW BESS booster discharge power "
            "or MV/HV grid connection capacity"
        )

    return {
        "rule_id": spec.rule_id,
        "article": spec.article,
        "vehicle_class": spec.vehicle_class,
        "required_pool_kw": spec.min_pool_kw,
        "installed_pool_kw": installed_pool_kw,
        "effective_pool_kw": effective_pool_kw,
        "nameplate_power_deficit_kw": nameplate_power_deficit_kw,
        "pool_power_deficit_kw": pool_power_deficit_kw,
        "required_high_power_points": spec.min_high_power_points,
        "min_point_kw": spec.min_point_kw,
        "installed_high_power_points": qualifying_points,
        "point_count_deficit": point_count_deficit,
        "compliant": compliant,
        "upgrade_recommendation": {
            "additional_qualifying_points": recommended_new_points,
            "min_point_kw": spec.min_point_kw,
            "additional_nameplate_kw": nameplate_power_deficit_kw,
            "additional_hub_power_kw": grid_or_bess_deficit_kw,
            "summary": "; ".join(actions) if actions else "Compliant",
        },
    }


def _evaluate_afir_for_milestone(
    *,
    corridor_tier: str,
    milestone_year: int,
    ldv_chargers_kw: Sequence[float],
    hdv_chargers_kw: Sequence[float],
    safe_parking_chargers_kw: Sequence[float],
    evaluate_ldv: bool,
    evaluate_hdv: bool,
    evaluate_safe_parking: bool,
    min_mcs_points: int,
    hub_simultaneous_power_kw: float | None,
) -> dict[str, Any]:
    rules: list[dict[str, Any]] = []
    if evaluate_ldv:
        ldv_spec = _AFIR_LDV_RULES[(corridor_tier, milestone_year)]
        rules.append(
            _evaluate_single_afir_rule(
                ldv_spec, ldv_chargers_kw, hub_simultaneous_power_kw
            )
        )
    if evaluate_hdv:
        hdv_spec = _AFIR_HDV_RULES[(corridor_tier, milestone_year)]
        rules.append(
            _evaluate_single_afir_rule(
                hdv_spec, hdv_chargers_kw, hub_simultaneous_power_kw
            )
        )
    if evaluate_safe_parking:
        park_spec = _AFIR_SAFE_PARKING_RULES[milestone_year]
        rules.append(
            _evaluate_single_afir_rule(
                park_spec, safe_parking_chargers_kw, hub_simultaneous_power_kw
            )
        )

    mcs_capable_points = 0
    for p_kw in hdv_chargers_kw:
        if p_kw >= _MCS_MIN_POINT_KW - _EPS:
            mcs_capable_points += 1
    mcs_pool_kw = min_mcs_points * _MCS_MIN_POINT_KW
    if min_mcs_points > 0:
        mcs_spec = _AfirRuleSpec(
            rule_id=f"afir_mcs_{corridor_tier}_{milestone_year}",
            article="Art. 4 / MCS 1 MW",
            vehicle_class="hdv_mcs",
            min_pool_kw=mcs_pool_kw,
            min_high_power_points=min_mcs_points,
            min_point_kw=_MCS_MIN_POINT_KW,
        )
        rules.append(
            _evaluate_single_afir_rule(
                mcs_spec, hdv_chargers_kw, hub_simultaneous_power_kw
            )
        )

    installed_components: list[float] = []
    required_components: list[float] = []
    if evaluate_ldv:
        installed_components.append(math.fsum(ldv_chargers_kw))
        required_components.append(
            _AFIR_LDV_RULES[(corridor_tier, milestone_year)].min_pool_kw
        )
    if evaluate_hdv or min_mcs_points > 0:
        installed_components.append(math.fsum(hdv_chargers_kw))
        hdv_pool_kw = (
            _AFIR_HDV_RULES[(corridor_tier, milestone_year)].min_pool_kw
            if evaluate_hdv
            else 0.0
        )
        required_components.append(max(hdv_pool_kw, mcs_pool_kw))
    if evaluate_safe_parking:
        installed_components.append(math.fsum(safe_parking_chargers_kw))
        required_components.append(_AFIR_SAFE_PARKING_RULES[milestone_year].min_pool_kw)

    total_installed_pool_kw = math.fsum(installed_components)
    total_required_pool_kw = math.fsum(required_components)
    hub_power_ceiling_deficit_kw = (
        max(0.0, total_required_pool_kw - hub_simultaneous_power_kw)
        if hub_simultaneous_power_kw is not None
        else 0.0
    )

    all_rules_compliant = all(bool(r["compliant"]) for r in rules)
    overall_compliant = all_rules_compliant and hub_power_ceiling_deficit_kw <= 1e-9

    upgrade_recommendations: list[dict[str, Any]] = []
    for r in rules:
        if not r["compliant"]:
            upgrade_recommendations.append(
                {
                    "rule_id": r["rule_id"],
                    "vehicle_class": r["vehicle_class"],
                    **r["upgrade_recommendation"],
                }
            )
    if hub_power_ceiling_deficit_kw > 1e-9:
        upgrade_recommendations.append(
            {
                "rule_id": "hub_simultaneous_power_ceiling",
                "vehicle_class": "hub_aggregate",
                "additional_qualifying_points": 0,
                "min_point_kw": 0.0,
                "additional_nameplate_kw": 0.0,
                "additional_hub_power_kw": hub_power_ceiling_deficit_kw,
                "summary": (
                    f"Add {hub_power_ceiling_deficit_kw:.1f} kW combined grid import "
                    "or BESS booster discharge power to meet simultaneous AFIR pool "
                    f"requirement ({total_required_pool_kw:.1f} kW)"
                ),
            }
        )

    return {
        "corridor_tier": corridor_tier,
        "milestone_year": milestone_year,
        "overall_compliant": overall_compliant,
        "rules": rules,
        "total_installed_pool_kw": total_installed_pool_kw,
        "total_required_pool_kw": total_required_pool_kw,
        "hub_simultaneous_power_kw": hub_simultaneous_power_kw,
        "hub_power_ceiling_deficit_kw": hub_power_ceiling_deficit_kw,
        "mcs_capable_points": mcs_capable_points,
        "mcs_ready": mcs_capable_points >= max(1, min_mcs_points),
        "upgrade_recommendations": upgrade_recommendations,
    }


def evaluate_afir_compliance(params: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate EU AFIR (2023/1804) Art. 3 & Art. 4 corridor pool compliance.

    Args:
        params: Input configuration dict with corridor_tier, milestone_year,
            charger power lists (ldv_chargers_kw, hdv_chargers_kw,
            safe_parking_chargers_kw), optional MCS requirement, and optional
            grid_import_cap_kw + bess_power_kw simultaneous hub power ceiling.

    Returns:
        Compliance report with per-rule status, power/point deficits, exact
        upgrade recommendations, and full 2025/2027/2030/2035 milestone roadmap.
    """
    cfg = _require_mapping(params, "params")
    corridor_tier = cfg.get("corridor_tier", "ten_t_core")
    if not isinstance(corridor_tier, str) or corridor_tier not in _VALID_CORRIDOR_TIERS:
        raise ValueError(
            f"corridor_tier must be one of {sorted(_VALID_CORRIDOR_TIERS)}"
        )
    milestone_year = _require_int(cfg.get("milestone_year", 2030), "milestone_year")
    if milestone_year not in _VALID_MILESTONES:
        raise ValueError(f"milestone_year must be one of {list(_VALID_MILESTONES)}")

    ldv_chargers_kw = _require_float_series(
        cfg.get("ldv_chargers_kw", ()),
        "ldv_chargers_kw",
        allow_empty=True,
        min_value=0.0,
        strict_min=True,
    )
    hdv_chargers_kw = _require_float_series(
        cfg.get("hdv_chargers_kw", ()),
        "hdv_chargers_kw",
        allow_empty=True,
        min_value=0.0,
        strict_min=True,
    )
    safe_parking_chargers_kw = _require_float_series(
        cfg.get("safe_parking_chargers_kw", ()),
        "safe_parking_chargers_kw",
        allow_empty=True,
        min_value=0.0,
        strict_min=True,
    )

    has_any_chargers = bool(
        ldv_chargers_kw or hdv_chargers_kw or safe_parking_chargers_kw
    )
    evaluate_ldv = _require_bool(
        cfg.get("evaluate_ldv", bool(ldv_chargers_kw) or not has_any_chargers),
        "evaluate_ldv",
    )
    evaluate_hdv = _require_bool(
        cfg.get("evaluate_hdv", bool(hdv_chargers_kw) or not has_any_chargers),
        "evaluate_hdv",
    )
    evaluate_safe_parking = _require_bool(
        cfg.get("evaluate_safe_parking", bool(safe_parking_chargers_kw)),
        "evaluate_safe_parking",
    )
    if not (evaluate_ldv or evaluate_hdv or evaluate_safe_parking):
        raise ValueError(
            "At least one of evaluate_ldv, evaluate_hdv, or evaluate_safe_parking "
            "must be True"
        )

    require_mcs = _require_bool(cfg.get("require_mcs", False), "require_mcs")
    default_mcs_points = 1 if require_mcs else 0
    min_mcs_points = _require_int(
        cfg.get("min_mcs_points", default_mcs_points),
        "min_mcs_points",
        min_value=0,
    )
    if require_mcs and min_mcs_points == 0:
        min_mcs_points = 1

    grid_cap_raw = cfg.get("grid_import_cap_kw")
    bess_power_kw = _require_finite_float(
        cfg.get("bess_power_kw", 0.0), "bess_power_kw", min_value=0.0
    )
    hub_simultaneous_power_kw: float | None = None
    if grid_cap_raw is not None:
        grid_cap_kw = _require_finite_float(
            grid_cap_raw, "grid_import_cap_kw", min_value=0.0
        )
        hub_simultaneous_power_kw = math.fsum((grid_cap_kw, bess_power_kw))

    result = _evaluate_afir_for_milestone(
        corridor_tier=corridor_tier,
        milestone_year=milestone_year,
        ldv_chargers_kw=ldv_chargers_kw,
        hdv_chargers_kw=hdv_chargers_kw,
        safe_parking_chargers_kw=safe_parking_chargers_kw,
        evaluate_ldv=evaluate_ldv,
        evaluate_hdv=evaluate_hdv,
        evaluate_safe_parking=evaluate_safe_parking,
        min_mcs_points=min_mcs_points,
        hub_simultaneous_power_kw=hub_simultaneous_power_kw,
    )

    roadmap: list[dict[str, Any]] = []
    for year in _VALID_MILESTONES:
        yr_eval = _evaluate_afir_for_milestone(
            corridor_tier=corridor_tier,
            milestone_year=year,
            ldv_chargers_kw=ldv_chargers_kw,
            hdv_chargers_kw=hdv_chargers_kw,
            safe_parking_chargers_kw=safe_parking_chargers_kw,
            evaluate_ldv=evaluate_ldv,
            evaluate_hdv=evaluate_hdv,
            evaluate_safe_parking=evaluate_safe_parking,
            min_mcs_points=min_mcs_points,
            hub_simultaneous_power_kw=hub_simultaneous_power_kw,
        )
        roadmap.append(
            {
                "milestone_year": year,
                "overall_compliant": yr_eval["overall_compliant"],
                "total_required_pool_kw": yr_eval["total_required_pool_kw"],
                "total_installed_pool_kw": yr_eval["total_installed_pool_kw"],
                "hub_power_ceiling_deficit_kw": yr_eval["hub_power_ceiling_deficit_kw"],
                "non_compliant_rules": [
                    r["rule_id"] for r in yr_eval["rules"] if not r["compliant"]
                ],
            }
        )

    result["milestone_roadmap"] = roadmap
    return result


# ---------------------------------------------------------------------------
# 2. Multi-Class EV Session Fulfillment & Dynamic Power Sharing
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _DispenserSpec:
    dispenser_id: str
    dispenser_type: str
    rated_kw: float
    compatible_classes: frozenset[str]
    tier_rank: int


@dataclass(slots=True)
class _SessionState:
    idx: int
    session_id: str
    vehicle_class: str
    arrival_step: int
    departure_step: int
    battery_capacity_kwh: float
    arrival_soc: float
    target_soc: float
    current_soc: float
    max_charge_kw: float
    taper_start_soc: float
    taper_end_power_fraction: float
    priority: float
    assigned_dispenser_idx: int | None = None
    first_assigned_dispenser_id: str | None = None
    delivered_kwh: float = 0.0
    curtailed_kwh: float = 0.0
    wait_steps: int = 0
    charging_steps: int = 0


def _cc_cv_max_deliverable_kwh(
    *,
    soc: float,
    target_soc: float,
    battery_capacity_kwh: float,
    vehicle_max_kw: float,
    power_cap_kw: float,
    taper_start_soc: float,
    taper_end_power_fraction: float,
    dt_hours: float,
) -> float:
    """Exact continuous-time integral of piecewise-linear CC-CV battery acceptance.

    For s <= taper_start_soc: P_accept(s) = vehicle_max_kw.
    For s > taper_start_soc:  P_accept(s) = vehicle_max_kw * (1 - m * (s - s_k))
    where m = (1 - alpha) / (1 - s_k).
    Actual power is min(power_cap_kw, P_accept(s)).
    """
    if soc >= target_soc - _EPS or power_cap_kw <= 0.0 or dt_hours <= 0.0:
        return 0.0

    p_flat = min(vehicle_max_kw, power_cap_kw)
    rem_t = dt_hours
    s = soc
    s_k = taper_start_soc
    alpha = taper_end_power_fraction
    e_pack = battery_capacity_kwh

    if alpha >= 1.0 - _EPS:
        s_next = min(target_soc, s + (p_flat * rem_t) / e_pack)
        return max(0.0, (s_next - soc) * e_pack)

    m = (1.0 - alpha) / (1.0 - s_k)
    # Plateau end where P_accept(s_plateau) == p_flat
    if p_flat < vehicle_max_kw:
        s_plateau = min(1.0, s_k + (1.0 - p_flat / vehicle_max_kw) / m)
    else:
        s_plateau = s_k

    # Phase 1: constant-power region up to s_plateau
    if s < s_plateau:
        t_to_plateau = ((s_plateau - s) * e_pack) / p_flat
        if rem_t <= t_to_plateau:
            s_next = min(target_soc, s + (p_flat * rem_t) / e_pack)
            return max(0.0, (s_next - soc) * e_pack)
        s = s_plateau
        rem_t -= t_to_plateau
        if s >= target_soc:
            return max(0.0, (target_soc - soc) * e_pack)

    # Phase 2: CV exponential taper ds/dt = (vehicle_max_kw / e_pack) * (1 - m * (s - s_k))
    u0 = 1.0 - m * (s - s_k)
    if u0 <= 0.0:
        return max(0.0, (min(s, target_soc) - soc) * e_pack)
    decay = math.exp(-(m * vehicle_max_kw / e_pack) * rem_t)
    u1 = u0 * decay
    s_next = s_k + (1.0 - u1) / m
    s_next = min(target_soc, s_next)
    return max(0.0, (s_next - soc) * e_pack)


def _waterfill_equal(requests: Sequence[float], cap: float) -> list[float]:
    """Max-min fair allocation of `cap` across `requests` (all >= 0)."""
    n = len(requests)
    if n == 0:
        return []
    total_req = math.fsum(requests)
    if total_req <= cap + _EPS:
        return list(requests)
    if cap <= 0.0:
        return [0.0] * n

    order = sorted(range(n), key=lambda i: requests[i])
    alloc = [0.0] * n
    rem_cap = cap
    rem_count = n
    for pos, idx in enumerate(order):
        fair_share = rem_cap / float(rem_count)
        req = requests[idx]
        if req <= fair_share:
            alloc[idx] = req
            rem_cap -= req
            rem_count -= 1
        else:
            for rem_pos in range(pos, n):
                alloc[order[rem_pos]] = fair_share
            break
    return alloc


def _allocate_shared_power(
    requests: Sequence[float],
    priorities: Sequence[float],
    cap: float,
    mode: str,
) -> list[float]:
    n = len(requests)
    if n == 0:
        return []
    total_req = math.fsum(requests)
    if total_req <= cap + _EPS:
        return list(requests)
    if cap <= 0.0:
        return [0.0] * n

    if mode == "proportional":
        scale = cap / total_req
        return [r * scale for r in requests]
    if mode == "fair":
        return _waterfill_equal(requests, cap)

    # Strict priority tiers with max-min fair water-filling inside each tier
    tier_map: dict[float, list[int]] = {}
    for idx, prio in enumerate(priorities):
        tier_map.setdefault(prio, []).append(idx)
    alloc = [0.0] * n
    rem_cap = cap
    for prio in sorted(tier_map.keys(), reverse=True):
        if rem_cap <= _EPS:
            break
        indices = tier_map[prio]
        tier_reqs = [requests[i] for i in indices]
        tier_sum = math.fsum(tier_reqs)
        if tier_sum <= rem_cap:
            for i, r in zip(indices, tier_reqs, strict=True):
                alloc[i] = r
            rem_cap -= tier_sum
        else:
            tier_alloc = _waterfill_equal(tier_reqs, rem_cap)
            for i, a in zip(indices, tier_alloc, strict=True):
                alloc[i] = a
            rem_cap = 0.0
    return alloc


def simulate_ev_charging_sessions(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate multi-class EV session fulfillment with CC-CV taper & power sharing.

    Args:
        params: Configuration dict with horizon_steps, dt_hours, dispensers,
            sessions, optional hub_power_ceiling_kw or hub_power_ceiling_profile_kw,
            and power_sharing_mode ('fair', 'proportional', 'priority').

    Returns:
        Dict with time-series profiles, per-session fulfillment & dwell KPIs,
        and aggregate hub utilization / curtailment metrics.
    """
    cfg = _require_mapping(params, "params")
    horizon_steps = _require_int(cfg.get("horizon_steps"), "horizon_steps", min_value=1)
    dt_hours = _require_finite_float(
        cfg.get("dt_hours", 0.25), "dt_hours", min_value=0.0, strict_min=True
    )
    sharing_mode = cfg.get("power_sharing_mode", "fair")
    if (
        not isinstance(sharing_mode, str)
        or sharing_mode not in _VALID_POWER_SHARING_MODES
    ):
        raise ValueError(
            f"power_sharing_mode must be one of {sorted(_VALID_POWER_SHARING_MODES)}"
        )

    ceiling_profile: list[float] | None = None
    if cfg.get("hub_power_ceiling_profile_kw") is not None:
        ceiling_profile = _require_float_series(
            cfg["hub_power_ceiling_profile_kw"],
            "hub_power_ceiling_profile_kw",
            expected_len=horizon_steps,
            min_value=0.0,
        )
    elif cfg.get("hub_power_ceiling_kw") is not None:
        cap_val = _require_finite_float(
            cfg["hub_power_ceiling_kw"], "hub_power_ceiling_kw", min_value=0.0
        )
        ceiling_profile = [cap_val] * horizon_steps

    raw_dispensers = cfg.get("dispensers")
    if isinstance(raw_dispensers, (str, bytes)) or not isinstance(
        raw_dispensers, Sequence
    ):
        raise ValueError("dispensers must be a non-empty sequence of mappings")
    if len(raw_dispensers) == 0:
        raise ValueError("dispensers must be non-empty")

    dispensers: list[_DispenserSpec] = []
    seen_dispenser_ids: set[str] = set()
    for idx, raw_d in enumerate(raw_dispensers):
        d = _require_mapping(raw_d, f"dispensers[{idx}]")
        d_id = d.get("dispenser_id", f"stall_{idx}")
        if not isinstance(d_id, str) or not d_id:
            raise ValueError(f"dispensers[{idx}].dispenser_id must be a non-empty str")
        if d_id in seen_dispenser_ids:
            raise ValueError(f"Duplicate dispenser_id: {d_id!r}")
        seen_dispenser_ids.add(d_id)
        d_type = d.get("dispenser_type", "ldv_fast")
        if not isinstance(d_type, str) or d_type not in _VALID_DISPENSER_TYPES:
            raise ValueError(
                f"dispensers[{idx}].dispenser_type must be one of "
                f"{sorted(_VALID_DISPENSER_TYPES)}"
            )
        rated_kw = _require_finite_float(
            d.get("rated_kw"),
            f"dispensers[{idx}].rated_kw",
            min_value=0.0,
            strict_min=True,
        )
        raw_compat = d.get("compatible_classes")
        if raw_compat is None:
            compat = frozenset(_DEFAULT_DISPENSER_COMPATIBILITY[d_type])
        else:
            if isinstance(raw_compat, (str, bytes)) or not isinstance(
                raw_compat, Sequence
            ):
                raise ValueError(
                    f"dispensers[{idx}].compatible_classes must be a sequence"
                )
            compat_set: set[str] = set()
            for c in raw_compat:
                if not isinstance(c, str) or c not in _VALID_VEHICLE_CLASSES:
                    raise ValueError(
                        f"Invalid vehicle class in dispensers[{idx}].compatible_classes: {c!r}"
                    )
                compat_set.add(c)
            if not compat_set:
                raise ValueError(
                    f"dispensers[{idx}].compatible_classes must be non-empty"
                )
            compat = frozenset(compat_set)
        dispensers.append(
            _DispenserSpec(
                dispenser_id=d_id,
                dispenser_type=d_type,
                rated_kw=rated_kw,
                compatible_classes=compat,
                tier_rank=_DISPENSER_TIER_RANK[d_type],
            )
        )

    raw_sessions = cfg.get("sessions", ())
    if isinstance(raw_sessions, (str, bytes)) or not isinstance(raw_sessions, Sequence):
        raise ValueError("sessions must be a sequence of mappings")

    sessions: list[_SessionState] = []
    seen_session_ids: set[str] = set()
    for idx, raw_s in enumerate(raw_sessions):
        s = _require_mapping(raw_s, f"sessions[{idx}]")
        s_id = s.get("session_id", f"session_{idx}")
        if not isinstance(s_id, str) or not s_id:
            raise ValueError(f"sessions[{idx}].session_id must be a non-empty str")
        if s_id in seen_session_ids:
            raise ValueError(f"Duplicate session_id: {s_id!r}")
        seen_session_ids.add(s_id)
        v_class = s.get("vehicle_class", "ldv")
        if not isinstance(v_class, str) or v_class not in _VALID_VEHICLE_CLASSES:
            raise ValueError(
                f"sessions[{idx}].vehicle_class must be one of "
                f"{sorted(_VALID_VEHICLE_CLASSES)}"
            )
        arr = _require_int(
            s.get("arrival_step"),
            f"sessions[{idx}].arrival_step",
            min_value=0,
            max_value=horizon_steps - 1,
        )
        dep = _require_int(
            s.get("departure_step"),
            f"sessions[{idx}].departure_step",
            min_value=arr + 1,
            max_value=horizon_steps,
        )
        cap_kwh = _require_finite_float(
            s.get("battery_capacity_kwh"),
            f"sessions[{idx}].battery_capacity_kwh",
            min_value=0.0,
            strict_min=True,
        )
        arr_soc = _require_finite_float(
            s.get("arrival_soc"),
            f"sessions[{idx}].arrival_soc",
            min_value=0.0,
            max_value=1.0,
            strict_max=True,
        )
        tgt_soc = _require_finite_float(
            s.get("target_soc"),
            f"sessions[{idx}].target_soc",
            min_value=arr_soc,
            max_value=1.0,
            strict_min=True,
        )
        max_kw = _require_finite_float(
            s.get("max_charge_kw"),
            f"sessions[{idx}].max_charge_kw",
            min_value=0.0,
            strict_min=True,
        )
        taper_start = _require_finite_float(
            s.get("taper_start_soc", 0.80),
            f"sessions[{idx}].taper_start_soc",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
            strict_max=True,
        )
        taper_end_frac = _require_finite_float(
            s.get("taper_end_power_fraction", 0.20),
            f"sessions[{idx}].taper_end_power_fraction",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        )
        prio = _require_finite_float(
            s.get("priority", _DEFAULT_CLASS_PRIORITY[v_class]),
            f"sessions[{idx}].priority",
            min_value=0.0,
            strict_min=True,
        )
        sessions.append(
            _SessionState(
                idx=idx,
                session_id=s_id,
                vehicle_class=v_class,
                arrival_step=arr,
                departure_step=dep,
                battery_capacity_kwh=cap_kwh,
                arrival_soc=arr_soc,
                target_soc=tgt_soc,
                current_soc=arr_soc,
                max_charge_kw=max_kw,
                taper_start_soc=taper_start,
                taper_end_power_fraction=taper_end_frac,
                priority=prio,
            )
        )

    arrivals_by_step: list[list[_SessionState]] = [[] for _ in range(horizon_steps)]
    for sess in sessions:
        arrivals_by_step[sess.arrival_step].append(sess)

    stall_occupant: list[_SessionState | None] = [None] * len(dispensers)
    waiting: list[_SessionState] = []

    requested_power_kw: list[float] = [0.0] * horizon_steps
    delivered_power_kw: list[float] = [0.0] * horizon_steps
    curtailed_power_kw: list[float] = [0.0] * horizon_steps
    active_sessions_ts: list[int] = [0] * horizon_steps
    queued_sessions_ts: list[int] = [0] * horizon_steps
    occupied_stall_steps = 0

    for t in range(horizon_steps):
        # 1. Release completed or departed sessions from stalls
        for d_idx, occ in enumerate(stall_occupant):
            if occ is not None and (
                occ.departure_step <= t or occ.current_soc >= occ.target_soc - _EPS
            ):
                occ.assigned_dispenser_idx = None
                stall_occupant[d_idx] = None

        # 2. Drop departed sessions from queue and enqueue new arrivals
        if waiting:
            waiting = [
                s
                for s in waiting
                if s.departure_step > t and s.current_soc < s.target_soc - _EPS
            ]
        if arrivals_by_step[t]:
            waiting.extend(arrivals_by_step[t])

        # 3. Assign waiting sessions to best-fit compatible free stalls
        if waiting:
            waiting.sort(key=lambda s: (-s.priority, s.arrival_step, s.idx))
            still_waiting: list[_SessionState] = []
            for sess in waiting:
                best_d: int | None = None
                best_key: tuple[int, float, int] | None = None
                for d_idx, disp in enumerate(dispensers):
                    if (
                        stall_occupant[d_idx] is None
                        and sess.vehicle_class in disp.compatible_classes
                    ):
                        # Prefer lowest compatible tier first, then highest rated_kw within tier
                        key = (disp.tier_rank, -disp.rated_kw, d_idx)
                        if best_key is None or key < best_key:
                            best_key = key
                            best_d = d_idx
                if best_d is not None:
                    stall_occupant[best_d] = sess
                    sess.assigned_dispenser_idx = best_d
                    if sess.first_assigned_dispenser_id is None:
                        sess.first_assigned_dispenser_id = dispensers[
                            best_d
                        ].dispenser_id
                else:
                    sess.wait_steps += 1
                    still_waiting.append(sess)
            waiting = still_waiting

        # 4. Compute CC-CV requested power for all active plugged-in sessions
        active_list: list[_SessionState] = []
        step_requests: list[float] = []
        step_prios: list[float] = []
        for d_idx, occ in enumerate(stall_occupant):
            if occ is None:
                continue
            disp = dispensers[d_idx]
            max_e_kwh = _cc_cv_max_deliverable_kwh(
                soc=occ.current_soc,
                target_soc=occ.target_soc,
                battery_capacity_kwh=occ.battery_capacity_kwh,
                vehicle_max_kw=occ.max_charge_kw,
                power_cap_kw=disp.rated_kw,
                taper_start_soc=occ.taper_start_soc,
                taper_end_power_fraction=occ.taper_end_power_fraction,
                dt_hours=dt_hours,
            )
            req_kw = max_e_kwh / dt_hours
            if req_kw > _EPS:
                active_list.append(occ)
                step_requests.append(req_kw)
                step_prios.append(occ.priority)

        occupied_stall_steps += len(active_list)
        active_sessions_ts[t] = len(active_list)
        queued_sessions_ts[t] = len(waiting)

        total_req_kw = math.fsum(step_requests)
        requested_power_kw[t] = total_req_kw

        if active_list:
            if ceiling_profile is None:
                alloc_kw = step_requests
            else:
                alloc_kw = _allocate_shared_power(
                    step_requests, step_prios, ceiling_profile[t], sharing_mode
                )

            delivered_step_kw_parts: list[float] = []
            curtailed_step_kw_parts: list[float] = []
            for sess, req_kw, grant_kw in zip(
                active_list, step_requests, alloc_kw, strict=True
            ):
                # Enforce exact remaining energy cap
                rem_e = max(
                    0.0,
                    (sess.target_soc - sess.current_soc) * sess.battery_capacity_kwh,
                )
                deliv_e = min(rem_e, grant_kw * dt_hours)
                req_e = req_kw * dt_hours
                curt_e = max(0.0, req_e - deliv_e)
                sess.delivered_kwh = math.fsum((sess.delivered_kwh, deliv_e))
                sess.curtailed_kwh = math.fsum((sess.curtailed_kwh, curt_e))
                sess.current_soc = min(
                    sess.target_soc,
                    sess.current_soc + deliv_e / sess.battery_capacity_kwh,
                )
                if deliv_e > _EPS:
                    sess.charging_steps += 1
                delivered_step_kw_parts.append(deliv_e / dt_hours)
                curtailed_step_kw_parts.append(curt_e / dt_hours)

            delivered_power_kw[t] = math.fsum(delivered_step_kw_parts)
            curtailed_power_kw[t] = math.fsum(curtailed_step_kw_parts)

    # Build per-session and aggregate summaries
    session_reports: list[dict[str, Any]] = []
    class_totals: dict[str, dict[str, float]] = {}
    req_kwh_list: list[float] = []
    deliv_kwh_list: list[float] = []
    unserved_kwh_list: list[float] = []
    curt_kwh_list: list[float] = []
    wait_hours_list: list[float] = []
    completed_count = 0

    for sess in sessions:
        requested_kwh = (sess.target_soc - sess.arrival_soc) * sess.battery_capacity_kwh
        unserved_kwh = max(0.0, requested_kwh - sess.delivered_kwh)
        completed = unserved_kwh <= 1e-6
        if completed:
            completed_count += 1
        dwell_hours = float(sess.departure_step - sess.arrival_step) * dt_hours
        wait_hours = float(sess.wait_steps) * dt_hours
        charging_hours = float(sess.charging_steps) * dt_hours

        req_kwh_list.append(requested_kwh)
        deliv_kwh_list.append(sess.delivered_kwh)
        unserved_kwh_list.append(unserved_kwh)
        curt_kwh_list.append(sess.curtailed_kwh)
        wait_hours_list.append(wait_hours)

        bucket = class_totals.setdefault(
            sess.vehicle_class,
            {
                "sessions": 0.0,
                "completed_sessions": 0.0,
                "requested_kwh": 0.0,
                "delivered_kwh": 0.0,
                "unserved_kwh": 0.0,
                "curtailed_kwh": 0.0,
            },
        )
        bucket["sessions"] += 1.0
        bucket["completed_sessions"] += 1.0 if completed else 0.0
        bucket["requested_kwh"] = math.fsum((bucket["requested_kwh"], requested_kwh))
        bucket["delivered_kwh"] = math.fsum(
            (bucket["delivered_kwh"], sess.delivered_kwh)
        )
        bucket["unserved_kwh"] = math.fsum((bucket["unserved_kwh"], unserved_kwh))
        bucket["curtailed_kwh"] = math.fsum(
            (bucket["curtailed_kwh"], sess.curtailed_kwh)
        )

        session_reports.append(
            {
                "session_id": sess.session_id,
                "vehicle_class": sess.vehicle_class,
                "assigned_dispenser_id": sess.first_assigned_dispenser_id,
                "requested_kwh": requested_kwh,
                "delivered_kwh": sess.delivered_kwh,
                "unserved_kwh": unserved_kwh,
                "curtailed_kwh": sess.curtailed_kwh,
                "arrival_soc": sess.arrival_soc,
                "target_soc": sess.target_soc,
                "final_soc": sess.current_soc,
                "dwell_hours": dwell_hours,
                "wait_hours": wait_hours,
                "charging_hours": charging_hours,
                "completed": completed,
            }
        )

    total_requested_kwh = math.fsum(req_kwh_list)
    total_delivered_kwh = math.fsum(deliv_kwh_list)
    total_unserved_kwh = math.fsum(unserved_kwh_list)
    total_curtailed_kwh = math.fsum(curt_kwh_list)
    total_installed_kw = math.fsum(d.rated_kw for d in dispensers)
    horizon_hours = float(horizon_steps) * dt_hours
    energy_utilization = (
        total_delivered_kwh / (total_installed_kw * horizon_hours)
        if total_installed_kw > 0.0 and horizon_hours > 0.0
        else 0.0
    )
    stall_time_utilization = float(occupied_stall_steps) / float(
        len(dispensers) * horizon_steps
    )
    total_sessions = len(sessions)
    avg_wait_hours = (
        math.fsum(wait_hours_list) / float(total_sessions)
        if total_sessions > 0
        else 0.0
    )
    max_wait_hours = max(wait_hours_list) if wait_hours_list else 0.0

    class_breakdown: dict[str, dict[str, Any]] = {}
    for cls_name, stats in sorted(class_totals.items()):
        class_breakdown[cls_name] = {
            "sessions": int(stats["sessions"]),
            "completed_sessions": int(stats["completed_sessions"]),
            "requested_kwh": stats["requested_kwh"],
            "delivered_kwh": stats["delivered_kwh"],
            "unserved_kwh": stats["unserved_kwh"],
            "curtailed_kwh": stats["curtailed_kwh"],
        }

    return {
        "timeseries": {
            "requested_power_kw": requested_power_kw,
            "delivered_power_kw": delivered_power_kw,
            "curtailed_power_kw": curtailed_power_kw,
            "active_sessions": active_sessions_ts,
            "queued_sessions": queued_sessions_ts,
        },
        "sessions": session_reports,
        "summary": {
            "horizon_steps": horizon_steps,
            "dt_hours": dt_hours,
            "power_sharing_mode": sharing_mode,
            "total_dispensers": len(dispensers),
            "total_installed_kw": total_installed_kw,
            "total_sessions": total_sessions,
            "completed_sessions": completed_count,
            "completion_rate": (
                float(completed_count) / float(total_sessions)
                if total_sessions > 0
                else 1.0
            ),
            "total_requested_kwh": total_requested_kwh,
            "total_delivered_kwh": total_delivered_kwh,
            "total_unserved_kwh": total_unserved_kwh,
            "total_curtailed_kwh": total_curtailed_kwh,
            "peak_requested_kw": max(requested_power_kw) if requested_power_kw else 0.0,
            "peak_delivered_kw": max(delivered_power_kw) if delivered_power_kw else 0.0,
            "avg_wait_hours": avg_wait_hours,
            "max_wait_hours": max_wait_hours,
            "energy_utilization": energy_utilization,
            "stall_time_utilization": stall_time_utilization,
            "class_breakdown": class_breakdown,
        },
    }


# ---------------------------------------------------------------------------
# 3. Exact O(T log T) Two-Heap Convex Bellman DP (Slope Trick + Renorm)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _StepCostModel:
    """Exact piecewise-linear convex single-step cost g_t(z) for z = E_{t+1} - gamma*E_t."""

    z_min: float
    z_max: float
    g_at_z_min: float
    # Sorted non-decreasing slopes: list of (slope_eur_per_kwh, width_kwh)
    segments: tuple[tuple[float, float], ...]
    # Underlying step data for exact primal recovery from z_t
    demand_kwh: float
    pv_kwh: float
    grid_cap_kwh: float
    export_cap_kwh: float
    spot_price: float
    export_price: float
    voll: float
    curt_cost: float
    charge_cap_kwh: float
    discharge_cap_kwh: float
    eta_c: float
    eta_d: float
    deg_c: float
    deg_d: float
    u_dump: float
    # Sorted bus segments: (cost_eur_per_kwh, width_kwh, tag)
    # tag in ('curt', 'exp', 'imp', 'short')
    bus_segments: tuple[tuple[float, float, str], ...]
    u_min: float
    u_max: float
    base_bus_cost: float


@dataclass(frozen=True, slots=True)
class _DispatchInputs:
    charging_demand_kw: list[float]
    pv_generation_kw: list[float]
    spot_price: list[float]
    export_price: list[float]
    grid_import_cap_kw: list[float]
    grid_export_cap_kw: float
    dt_hours: float
    peak_demand_charge_eur_per_kw: float
    voll_eur_per_kwh: float
    curtailment_cost_eur_per_kwh: float
    bess_capacity_kwh: float
    bess_charge_power_kw: float
    bess_discharge_power_kw: float
    soc_min_fraction: float
    soc_max_fraction: float
    initial_soc_fraction: float
    terminal_soc_min_fraction: float
    terminal_soc_max_fraction: float
    charge_efficiency: float
    discharge_efficiency: float
    self_discharge_rate_per_hour: float
    retention_factor: float
    degradation_cost_eur_per_kwh: float
    include_timeseries: bool
    allow_shortage: bool = True


@dataclass(slots=True)
class _SolvedDispatch:
    grid_import_kw: list[float]
    grid_export_kw: list[float]
    bess_charge_kw: list[float]
    bess_discharge_kw: list[float]
    soc_kwh: list[float]
    unserved_kw: list[float]
    pv_curtailed_kw: list[float]
    shadow_price: list[float]
    energy_cost_eur: float
    export_revenue_eur: float
    degradation_cost_eur: float
    shortage_cost_eur: float
    curtailment_cost_eur: float
    operational_cost_eur: float
    peak_grid_import_kw: float
    peak_demand_cost_eur: float
    total_cost_eur: float
    renormalization_count: int
    max_power_balance_residual_kw: float
    max_soc_balance_residual_kwh: float


def _eval_phi_and_slope(
    u: float,
    u_min: float,
    base_bus_cost: float,
    bus_segments: Sequence[tuple[float, float, str]],
) -> tuple[float, float]:
    """Evaluate convex piecewise-linear AC bus cost phi(u) and right slope phi'(u)."""
    rem = u - u_min
    cost_terms: list[float] = [base_bus_cost]
    slope = bus_segments[0][0] if bus_segments else 0.0
    for seg_cost, seg_w, _ in bus_segments:
        if rem <= 0.0:
            slope = seg_cost
            break
        if rem < seg_w:
            cost_terms.append(seg_cost * rem)
            slope = seg_cost
            rem = 0.0
            break
        cost_terms.append(seg_cost * seg_w)
        rem -= seg_w
        slope = seg_cost
    return math.fsum(cost_terms), slope


def _build_step_cost_model(
    *,
    demand_kwh: float,
    pv_kwh: float,
    grid_cap_kwh: float,
    export_cap_kwh: float,
    spot_price: float,
    export_price: float,
    voll: float,
    curt_cost: float,
    charge_cap_kwh: float,
    discharge_cap_kwh: float,
    eta_c: float,
    eta_d: float,
    deg_c: float,
    deg_d: float,
    allow_shortage: bool = True,
) -> _StepCostModel:
    """Build exact convex piecewise-linear single-step cost g_t(z) in O(1)."""
    raw_bus: list[tuple[float, float, str]] = []
    if pv_kwh > 0.0:
        raw_bus.append((-curt_cost, pv_kwh, "curt"))
    if export_cap_kwh > 0.0:
        raw_bus.append((export_price, export_cap_kwh, "exp"))
    if grid_cap_kwh > 0.0:
        raw_bus.append((spot_price, grid_cap_kwh, "imp"))
    if allow_shortage and demand_kwh > 0.0:
        raw_bus.append((voll, demand_kwh, "short"))
    raw_bus.sort(key=lambda item: item[0])
    bus_segments = tuple(raw_bus)

    u_min = -(demand_kwh + export_cap_kwh)
    u_max = (
        grid_cap_kwh + pv_kwh if allow_shortage else grid_cap_kwh + pv_kwh - demand_kwh
    )
    base_bus_cost = curt_cost * pv_kwh - export_price * export_cap_kwh

    a_cap = charge_cap_kwh
    b_cap = discharge_cap_kwh
    theta = (1.0 / (eta_c * eta_d)) - 1.0

    # Critical bus slope below which simultaneous charge/discharge is LP-profitable
    if theta > 0.0:
        tau_star = -(deg_c + eta_c * eta_d * deg_d) / (1.0 - eta_c * eta_d)
    else:
        tau_star = -math.inf

    u_dump = -math.inf
    u_cur = u_min
    u_breaks: list[float] = [u_min]
    for seg_cost, seg_w, _ in bus_segments:
        u_next = u_cur + seg_w
        u_breaks.append(u_next)
        if seg_cost < tau_star - 1e-15:
            u_dump = u_next
        u_cur = u_next

    z_sat = eta_c * a_cap - b_cap / eta_d

    def u_lo_of_z(z: float) -> float:
        return eta_d * z if z <= 0.0 else z / eta_c

    def u_hi_of_z(z: float) -> float:
        if z <= z_sat:
            return z / eta_c + theta * b_cap
        return (1.0 - eta_c * eta_d) * a_cap + eta_d * z

    def inv_u_lo(u: float) -> float:
        return u / eta_d if u <= 0.0 else eta_c * u

    def inv_u_hi(u: float) -> float:
        u_at_sat = z_sat / eta_c + theta * b_cap
        if u <= u_at_sat:
            return eta_c * (u - theta * b_cap)
        return (u - (1.0 - eta_c * eta_d) * a_cap) / eta_d

    z_min_raw = -b_cap / eta_d
    z_max_raw = eta_c * a_cap
    z_min = max(z_min_raw, inv_u_hi(u_min))
    z_max = min(z_max_raw, inv_u_lo(u_max))
    if z_min > z_max + 1e-12:
        raise ValueError(
            "Infeasible BESS step: discharge capacity cannot cover net demand "
            "without unserved charging energy"
        )
    if z_min > z_max:
        mid_z = 0.5 * (z_min + z_max)
        z_min = mid_z
        z_max = mid_z

    def eval_g_at(z: float) -> float:
        b_lo = max(0.0, -eta_d * z)
        b_hi = min(b_cap, eta_d * (eta_c * a_cap - z))
        if theta > 0.0:
            b_lo = max(b_lo, (u_min - z / eta_c) / theta)
            b_hi = min(b_hi, (u_max - z / eta_c) / theta)
        if b_hi < b_lo:
            b_hi = b_lo
        if theta > 0.0 and math.isfinite(u_dump):
            b_target = (u_dump - z / eta_c) / theta
            b_val = min(b_hi, max(b_lo, b_target))
        else:
            b_val = b_lo
        a_val = max(0.0, (z + b_val / eta_d) / eta_c)
        u_val = min(u_max, max(u_min, a_val - b_val))
        phi_val, _ = _eval_phi_and_slope(u_val, u_min, base_bus_cost, bus_segments)
        return math.fsum((phi_val, deg_c * a_val, deg_d * b_val))

    g_at_z_min = eval_g_at(z_min)

    if z_max - z_min <= 1e-15:
        return _StepCostModel(
            z_min=z_min,
            z_max=z_min,
            g_at_z_min=g_at_z_min,
            segments=(),
            demand_kwh=demand_kwh,
            pv_kwh=pv_kwh,
            grid_cap_kwh=grid_cap_kwh,
            export_cap_kwh=export_cap_kwh,
            spot_price=spot_price,
            export_price=export_price,
            voll=voll,
            curt_cost=curt_cost,
            charge_cap_kwh=a_cap,
            discharge_cap_kwh=b_cap,
            eta_c=eta_c,
            eta_d=eta_d,
            deg_c=deg_c,
            deg_d=deg_d,
            u_dump=u_dump,
            bus_segments=bus_segments,
            u_min=u_min,
            u_max=u_max,
            base_bus_cost=base_bus_cost,
        )

    # Gather all candidate z breakpoints inside [z_min, z_max]
    cand: list[float] = [z_min, z_max]
    for special in (0.0, z_sat):
        if z_min < special < z_max:
            cand.append(special)
    u_points = list(u_breaks)
    if math.isfinite(u_dump):
        u_points.append(u_dump)
    for u_pt in u_points:
        z_a = inv_u_lo(u_pt)
        if z_min < z_a < z_max:
            cand.append(z_a)
        z_b = inv_u_hi(u_pt)
        if z_min < z_b < z_max:
            cand.append(z_b)

    cand.sort()
    dedup: list[float] = [cand[0]]
    for z_val in cand[1:]:
        if z_val - dedup[-1] > 1e-13:
            dedup.append(z_val)
    if dedup[-1] < z_max:
        dedup[-1] = z_max

    raw_segs: list[tuple[float, float]] = []
    tau_slope = (tau_star + deg_c) / eta_c if math.isfinite(tau_star) else -math.inf
    for idx in range(len(dedup) - 1):
        za = dedup[idx]
        zb = dedup[idx + 1]
        w = zb - za
        if w <= 1e-14:
            continue
        zm = 0.5 * (za + zb)
        ulo = u_lo_of_z(zm)
        uhi = u_hi_of_z(zm)
        ulo_eff = max(u_min, ulo)
        uhi_eff = min(u_max, uhi)
        if not math.isfinite(u_dump) or u_dump <= ulo_eff:
            if ulo < u_min:
                slope = tau_slope
            else:
                _, phi_p = _eval_phi_and_slope(
                    min(u_max, max(u_min, ulo)), u_min, base_bus_cost, bus_segments
                )
                slope = eta_d * (phi_p - deg_d) if zm < 0.0 else (phi_p + deg_c) / eta_c
        elif u_dump >= uhi_eff:
            if uhi > u_max:
                slope = tau_slope
            else:
                _, phi_p = _eval_phi_and_slope(
                    min(u_max, max(u_min, uhi)), u_min, base_bus_cost, bus_segments
                )
                slope = (
                    (phi_p + deg_c) / eta_c if zm < z_sat else eta_d * (phi_p - deg_d)
                )
        else:
            slope = tau_slope

        if raw_segs and abs(slope - raw_segs[-1][0]) <= 1e-13:
            prev_s, prev_w = raw_segs[-1]
            raw_segs[-1] = (prev_s, prev_w + w)
        else:
            raw_segs.append((slope, w))

    # Enforce strict non-decreasing slope ordering defensively against fp jitter
    for idx in range(1, len(raw_segs)):
        if raw_segs[idx][0] < raw_segs[idx - 1][0]:
            raw_segs[idx] = (raw_segs[idx - 1][0], raw_segs[idx][1])

    return _StepCostModel(
        z_min=z_min,
        z_max=z_max,
        g_at_z_min=g_at_z_min,
        segments=tuple(raw_segs),
        demand_kwh=demand_kwh,
        pv_kwh=pv_kwh,
        grid_cap_kwh=grid_cap_kwh,
        export_cap_kwh=export_cap_kwh,
        spot_price=spot_price,
        export_price=export_price,
        voll=voll,
        curt_cost=curt_cost,
        charge_cap_kwh=a_cap,
        discharge_cap_kwh=b_cap,
        eta_c=eta_c,
        eta_d=eta_d,
        deg_c=deg_c,
        deg_d=deg_d,
        u_dump=u_dump,
        bus_segments=bus_segments,
        u_min=u_min,
        u_max=u_max,
        base_bus_cost=base_bus_cost,
    )


def _subdifferential_z_interval(
    model: _StepCostModel, mu: float
) -> tuple[float, float]:
    """Return [z_lo, z_hi] = argmin_z { g_t(z) - mu * z }."""
    tol = 1e-11 * max(1.0, abs(mu))
    z_lo = model.z_min
    z_hi = model.z_min
    for slope, width in model.segments:
        if slope < mu - tol:
            z_lo += width
            z_hi += width
        elif slope <= mu + tol:
            z_hi += width
        else:
            break
    return min(z_lo, model.z_max), min(z_hi, model.z_max)


def _recover_step_flows(
    model: _StepCostModel, z: float
) -> tuple[float, float, float, float, float, float]:
    """Recover exact (p_imp_kwh, p_exp_kwh, p_short_kwh, p_curt_kwh, a_kwh, b_kwh) for z."""
    eta_c = model.eta_c
    eta_d = model.eta_d
    a_cap = model.charge_cap_kwh
    b_cap = model.discharge_cap_kwh
    theta = (1.0 / (eta_c * eta_d)) - 1.0

    b_lo = max(0.0, -eta_d * z)
    b_hi = min(b_cap, eta_d * (eta_c * a_cap - z))
    u_max = model.u_max
    if theta > 0.0:
        b_lo = max(b_lo, (model.u_min - z / eta_c) / theta)
        b_hi = min(b_hi, (u_max - z / eta_c) / theta)
    if b_hi < b_lo:
        b_hi = b_lo
    if theta > 0.0 and math.isfinite(model.u_dump):
        b_target = (model.u_dump - z / eta_c) / theta
        b_kwh = min(b_hi, max(b_lo, b_target))
    else:
        b_kwh = b_lo
    a_kwh = max(0.0, min(a_cap, (z + b_kwh / eta_d) / eta_c))

    u = a_kwh - b_kwh
    rem = max(0.0, u - model.u_min)

    x_curt = 0.0
    x_exp = 0.0
    x_imp = 0.0
    x_short = 0.0
    for _, seg_w, tag in model.bus_segments:
        take = min(seg_w, rem)
        rem -= take
        if tag == "curt":
            x_curt = take
        elif tag == "exp":
            x_exp = take
        elif tag == "imp":
            x_imp = take
        else:
            x_short = take

    p_curt_kwh = max(0.0, model.pv_kwh - x_curt)
    p_exp_kwh = max(0.0, model.export_cap_kwh - x_exp)
    p_imp_kwh = max(0.0, x_imp)
    p_short_kwh = max(0.0, x_short)
    return p_imp_kwh, p_exp_kwh, p_short_kwh, p_curt_kwh, a_kwh, b_kwh


def _solve_fixed_cap_slope_trick(
    inp: _DispatchInputs,
    peak_cap_override_kw: float | None,
) -> _SolvedDispatch:
    """Exact O(T log T) two-heap Slope Trick Bellman DP with periodic renormalization."""
    horizon = len(inp.charging_demand_kw)
    dt = inp.dt_hours
    gamma = inp.retention_factor
    e_cap = inp.bess_capacity_kwh
    e_min = inp.soc_min_fraction * e_cap
    e_max = inp.soc_max_fraction * e_cap
    e_0 = inp.initial_soc_fraction * e_cap
    e_t_min = inp.terminal_soc_min_fraction * e_cap
    e_t_max = inp.terminal_soc_max_fraction * e_cap
    deg_half = 0.5 * inp.degradation_cost_eur_per_kwh

    a_cap = inp.bess_charge_power_kw * dt if e_cap > 0.0 else 0.0
    b_cap = inp.bess_discharge_power_kw * dt if e_cap > 0.0 else 0.0

    # Build O(1) exact piecewise-linear step models
    models: list[_StepCostModel] = []
    for t in range(horizon):
        eff_grid_kw = inp.grid_import_cap_kw[t]
        if peak_cap_override_kw is not None and peak_cap_override_kw < eff_grid_kw:
            eff_grid_kw = peak_cap_override_kw
        models.append(
            _build_step_cost_model(
                demand_kwh=inp.charging_demand_kw[t] * dt,
                pv_kwh=inp.pv_generation_kw[t] * dt,
                grid_cap_kwh=eff_grid_kw * dt,
                export_cap_kwh=inp.grid_export_cap_kw * dt,
                spot_price=inp.spot_price[t],
                export_price=inp.export_price[t],
                voll=inp.voll_eur_per_kwh,
                curt_cost=inp.curtailment_cost_eur_per_kwh,
                charge_cap_kwh=a_cap,
                discharge_cap_kwh=b_cap,
                eta_c=inp.charge_efficiency,
                eta_d=inp.discharge_efficiency,
                deg_c=deg_half,
                deg_d=deg_half,
                allow_shortage=inp.allow_shortage,
            )
        )

    feas_tol = 1e-14 * max(1.0, e_cap)
    renorm_count = 0
    mu = [0.0] * horizon
    soc_kwh = [0.0] * (horizon + 1)
    soc_kwh[0] = e_0

    if gamma <= 1e-100:
        # Exact decoupled step dynamics when retention factor underflows to ~0:
        # E_{t+1} = gamma * E_t + z_t with z_t in [m.z_min, m.z_max] and E_{t+1} in [box_lo, box_hi].
        for t in range(horizon):
            m = models[t]
            box_lo = e_t_min if t == horizon - 1 else e_min
            box_hi = e_t_max if t == horizon - 1 else e_max
            base_e = gamma * soc_kwh[t]
            z_lo_f = max(m.z_min, box_lo - base_e)
            z_hi_f = min(m.z_max, box_hi - base_e)
            if z_lo_f > z_hi_f + feas_tol:
                raise ValueError(
                    f"Infeasible BESS trajectory at step {t}: reachable "
                    f"[{base_e + m.z_min:.6f}, {base_e + m.z_max:.6f}] kWh does not "
                    f"intersect [{box_lo:.6f}, {box_hi:.6f}] kWh"
                )
            if z_lo_f > z_hi_f:
                z_lo_f = 0.5 * (z_lo_f + z_hi_f)
                z_hi_f = z_lo_f
            # Minimize convex piecewise-linear g_t(z) on [z_lo_f, z_hi_f]
            z_pos = m.z_min
            z_opt = z_lo_f
            mu_t = 0.0
            for slope, width in m.segments:
                z_next = z_pos + width
                if z_next <= z_lo_f:
                    z_pos = z_next
                    continue
                if z_pos >= z_hi_f:
                    break
                seg_lo = max(z_pos, z_lo_f)
                seg_hi = min(z_next, z_hi_f)
                if slope < 0.0:
                    z_opt = seg_hi
                    mu_t = slope
                else:
                    if z_opt <= seg_lo + 1e-15:
                        mu_t = slope if z_opt <= z_lo_f + 1e-15 else 0.0
                    else:
                        mu_t = 0.0
                    break
                z_pos = z_next
            soc_kwh[t + 1] = min(box_hi, max(box_lo, base_e + z_opt))
            mu[t] = mu_t
    else:
        # Two-heap double-ended priority queue with lazy deletion and renormalization
        dom_lo = e_0
        dom_hi = e_0
        width_scale = 1.0
        slope_scale = 1.0

        raw_width: list[float] = []
        raw_slope: list[float] = []
        min_heap: list[tuple[float, int]] = []
        max_heap: list[tuple[float, int]] = []

        left_cut_slope: list[float] = [-math.inf] * horizon
        right_cut_slope: list[float] = [math.inf] * horizon

        for t in range(horizon):
            # 1. Standby loss scaling with periodic renormalization
            if gamma < 1.0:
                dom_lo *= gamma
                dom_hi *= gamma
                width_scale *= gamma
                slope_scale /= gamma
                if width_scale < _RENORM_LOW or width_scale > _RENORM_HIGH:
                    renorm_count += 1
                    new_min: list[tuple[float, int]] = []
                    new_max: list[tuple[float, int]] = []
                    for sid, rw in enumerate(raw_width):
                        if rw > 0.0:
                            true_w = rw * width_scale
                            true_s = raw_slope[sid] * slope_scale
                            raw_width[sid] = true_w
                            raw_slope[sid] = true_s
                            new_min.append((true_s, sid))
                            new_max.append((-true_s, sid))
                    heapq.heapify(new_min)
                    heapq.heapify(new_max)
                    min_heap = new_min
                    max_heap = new_max
                    width_scale = 1.0
                    slope_scale = 1.0

            # 2. Infimal convolution with g_t(z)
            m = models[t]
            dom_lo += m.z_min
            dom_hi += m.z_max
            inv_ws = 1.0 / width_scale
            inv_ss = 1.0 / slope_scale
            for slope, width in m.segments:
                if width <= 0.0:
                    continue
                sid = len(raw_width)
                rs = slope * inv_ss
                raw_width.append(width * inv_ws)
                raw_slope.append(rs)
                heapq.heappush(min_heap, (rs, sid))
                heapq.heappush(max_heap, (-rs, sid))

            # 3. Clamp domain to [box_lo, box_hi]
            box_lo = e_t_min if t == horizon - 1 else e_min
            box_hi = e_t_max if t == horizon - 1 else e_max

            if dom_lo > box_hi + feas_tol or dom_hi < box_lo - feas_tol:
                raise ValueError(
                    f"Infeasible BESS trajectory at step {t}: reachable "
                    f"[{dom_lo:.6f}, {dom_hi:.6f}] kWh does not intersect "
                    f"[{box_lo:.6f}, {box_hi:.6f}] kWh"
                )

            if dom_lo < box_lo:
                need_raw = (box_lo - dom_lo) * inv_ws
                last_s = -math.inf
                while need_raw > 1e-15 and min_heap:
                    rs, sid = min_heap[0]
                    rw = raw_width[sid]
                    if rw <= 0.0:
                        heapq.heappop(min_heap)
                        continue
                    last_s = rs * slope_scale
                    if rw <= need_raw:
                        raw_width[sid] = 0.0
                        heapq.heappop(min_heap)
                        need_raw -= rw
                    else:
                        raw_width[sid] = rw - need_raw
                        need_raw = 0.0
                dom_lo = box_lo
                left_cut_slope[t] = last_s

            if dom_hi > box_hi:
                need_raw = (dom_hi - box_hi) * inv_ws
                last_s = math.inf
                while need_raw > 1e-15 and max_heap:
                    neg_rs, sid = max_heap[0]
                    rw = raw_width[sid]
                    if rw <= 0.0:
                        heapq.heappop(max_heap)
                        continue
                    last_s = (-neg_rs) * slope_scale
                    if rw <= need_raw:
                        raw_width[sid] = 0.0
                        heapq.heappop(max_heap)
                        need_raw -= rw
                    else:
                        raw_width[sid] = rw - need_raw
                        need_raw = 0.0
                dom_hi = box_hi
                right_cut_slope[t] = last_s

            if dom_lo > dom_hi:
                mid = min(box_hi, max(box_lo, 0.5 * (dom_lo + dom_hi)))
                dom_lo = mid
                dom_hi = mid

        # 4. Exact O(T) backward dual recovery
        cs_box_lo = [0.0] * (horizon + 1)
        cs_box_hi = [0.0] * (horizon + 1)
        cs_box_lo[0] = e_0
        cs_box_hi[0] = e_0

        nu = 0.0
        for t in range(horizon - 1, -1, -1):
            box_lo = e_t_min if t == horizon - 1 else e_min
            box_hi = e_t_max if t == horizon - 1 else e_max
            lo_s = left_cut_slope[t]
            hi_s = right_cut_slope[t]
            mu_t = nu
            if mu_t < lo_s:
                mu_t = lo_s
            if mu_t > hi_s:
                mu_t = hi_s
            mu[t] = mu_t
            dual_tol = 1e-11 * max(1.0, abs(mu_t))
            if nu < mu_t - dual_tol:
                cs_box_lo[t + 1] = box_lo
                cs_box_hi[t + 1] = box_lo
            elif nu > mu_t + dual_tol:
                cs_box_lo[t + 1] = box_hi
                cs_box_hi[t + 1] = box_hi
            else:
                cs_box_lo[t + 1] = box_lo
                cs_box_hi[t + 1] = box_hi
            nu = gamma * mu_t

        # 5. Exact O(T) primal forward-reachability & backward-selection pass
        z_lo_list = [0.0] * horizon
        z_hi_list = [0.0] * horizon
        reach_lo = [0.0] * (horizon + 1)
        reach_hi = [0.0] * (horizon + 1)
        reach_lo[0] = e_0
        reach_hi[0] = e_0

        for t in range(horizon):
            zlo, zhi = _subdifferential_z_interval(models[t], mu[t])
            z_lo_list[t] = zlo
            z_hi_list[t] = zhi
            rlo = max(cs_box_lo[t + 1], gamma * reach_lo[t] + zlo)
            rhi = min(cs_box_hi[t + 1], gamma * reach_hi[t] + zhi)
            if rlo > rhi:
                mid = min(cs_box_hi[t + 1], max(cs_box_lo[t + 1], 0.5 * (rlo + rhi)))
                rlo = mid
                rhi = mid
            reach_lo[t + 1] = rlo
            reach_hi[t + 1] = rhi

        soc_kwh[horizon] = 0.5 * (reach_lo[horizon] + reach_hi[horizon])
        for t in range(horizon - 1, -1, -1):
            e_next = soc_kwh[t + 1]
            cand_lo = max(reach_lo[t], (e_next - z_hi_list[t]) / gamma)
            cand_hi = min(reach_hi[t], (e_next - z_lo_list[t]) / gamma)
            if cand_lo > cand_hi:
                soc_kwh[t] = min(
                    reach_hi[t], max(reach_lo[t], 0.5 * (cand_lo + cand_hi))
                )
            else:
                soc_kwh[t] = 0.5 * (cand_lo + cand_hi)
        soc_kwh[0] = e_0

    # 6. Recover per-step physical flows and exact fsum cost breakdown
    grid_imp_kw = [0.0] * horizon
    grid_exp_kw = [0.0] * horizon
    bess_ch_kw = [0.0] * horizon
    bess_dis_kw = [0.0] * horizon
    unserved_kw = [0.0] * horizon
    pv_curt_kw = [0.0] * horizon

    energy_cost_terms: list[float] = []
    export_rev_terms: list[float] = []
    deg_cost_terms: list[float] = []
    short_cost_terms: list[float] = []
    curt_cost_terms: list[float] = []

    max_p_res = 0.0
    max_soc_res = 0.0
    peak_imp = 0.0
    inv_dt = 1.0 / dt

    for t in range(horizon):
        m = models[t]
        z_t = soc_kwh[t + 1] - gamma * soc_kwh[t]
        z_clamped = min(m.z_max, max(m.z_min, z_t))
        p_imp_e, p_exp_e, p_short_e, p_curt_e, a_e, b_e = _recover_step_flows(
            m, z_clamped
        )

        p_imp = p_imp_e * inv_dt
        p_exp = p_exp_e * inv_dt
        p_short = p_short_e * inv_dt
        p_curt = p_curt_e * inv_dt
        p_ch = a_e * inv_dt
        p_dis = b_e * inv_dt

        grid_imp_kw[t] = p_imp
        grid_exp_kw[t] = p_exp
        bess_ch_kw[t] = p_ch
        bess_dis_kw[t] = p_dis
        unserved_kw[t] = p_short
        pv_curt_kw[t] = p_curt

        if p_imp > peak_imp:
            peak_imp = p_imp

        # Exact residual verification
        p_res = abs(
            (p_imp - p_exp + p_dis - p_ch + p_short - p_curt)
            - (inp.charging_demand_kw[t] - inp.pv_generation_kw[t])
        )
        if p_res > max_p_res:
            max_p_res = p_res
        soc_res = abs(
            soc_kwh[t + 1]
            - (
                gamma * soc_kwh[t]
                + inp.charge_efficiency * a_e
                - b_e / inp.discharge_efficiency
            )
        )
        if soc_res > max_soc_res:
            max_soc_res = soc_res

        energy_cost_terms.append(inp.spot_price[t] * p_imp_e)
        export_rev_terms.append(inp.export_price[t] * p_exp_e)
        deg_cost_terms.append(deg_half * (a_e + b_e))
        short_cost_terms.append(inp.voll_eur_per_kwh * p_short_e)
        curt_cost_terms.append(inp.curtailment_cost_eur_per_kwh * p_curt_e)

    energy_cost = math.fsum(energy_cost_terms)
    export_rev = math.fsum(export_rev_terms)
    deg_cost = math.fsum(deg_cost_terms)
    short_cost = math.fsum(short_cost_terms)
    curt_cost_total = math.fsum(curt_cost_terms)
    op_cost = math.fsum(
        (energy_cost, -export_rev, deg_cost, short_cost, curt_cost_total)
    )
    peak_cost = inp.peak_demand_charge_eur_per_kw * peak_imp
    total_cost = math.fsum((op_cost, peak_cost))

    return _SolvedDispatch(
        grid_import_kw=grid_imp_kw,
        grid_export_kw=grid_exp_kw,
        bess_charge_kw=bess_ch_kw,
        bess_discharge_kw=bess_dis_kw,
        soc_kwh=soc_kwh,
        unserved_kw=unserved_kw,
        pv_curtailed_kw=pv_curt_kw,
        shadow_price=mu,
        energy_cost_eur=energy_cost,
        export_revenue_eur=export_rev,
        degradation_cost_eur=deg_cost,
        shortage_cost_eur=short_cost,
        curtailment_cost_eur=curt_cost_total,
        operational_cost_eur=op_cost,
        peak_grid_import_kw=peak_imp,
        peak_demand_cost_eur=peak_cost,
        total_cost_eur=total_cost,
        renormalization_count=renorm_count,
        max_power_balance_residual_kw=max_p_res,
        max_soc_balance_residual_kwh=max_soc_res,
    )


def _solve_dispatch_with_peak_charge(
    inp: _DispatchInputs,
) -> tuple[_SolvedDispatch, int]:
    """Exact global minimization of J(P_cap) + c_peak * P_cap over P_cap in [0, P_max].

    Because J(P_cap) is convex and piecewise-linear in the scalar peak cap P_cap,
    a secant-accelerated 1D convex search with golden-section fallback finds the
    exact optimal kink to machine precision (< 1e-11 EUR).
    """
    c_peak = inp.peak_demand_charge_eur_per_kw
    base_sol = _solve_fixed_cap_slope_trick(inp, peak_cap_override_kw=None)
    if c_peak <= 0.0 or base_sol.peak_grid_import_kw <= _EPS:
        return base_sol, 1

    p_hi = base_sol.peak_grid_import_kw
    best_sol = base_sol
    best_phi = base_sol.operational_cost_eur + c_peak * p_hi
    evals = 1

    # Maintain sorted evaluated points (p, phi(p)) for exact cutting-plane lower bounds
    pts: list[tuple[float, float]] = []

    res_tol_soc = 1e-12 * max(1.0, inp.bess_capacity_kwh)
    # The bus balance can cancel large demand and PV even at a small grid peak.
    res_tol_p = 1e-12 * max(
        1.0,
        p_hi,
        max(inp.charging_demand_kw),
        max(inp.pv_generation_kw),
        inp.bess_charge_power_kw,
        inp.bess_discharge_power_kw,
        inp.grid_export_cap_kw,
    )

    def _try_solve(p_cap: float) -> _SolvedDispatch:
        sol = _solve_fixed_cap_slope_trick(inp, peak_cap_override_kw=p_cap)
        if (
            sol.max_soc_balance_residual_kwh > res_tol_soc
            or sol.max_power_balance_residual_kw > res_tol_p
        ):
            raise ValueError("Infeasible peak cap: balance residual exceeded tolerance")
        return sol

    def evaluate(p_cap: float) -> tuple[float, _SolvedDispatch]:
        nonlocal best_sol, best_phi, evals
        sol = _try_solve(p_cap)
        evals += 1
        phi = sol.operational_cost_eur + c_peak * p_cap
        # True cost uses actual achieved peak <= p_cap
        if sol.total_cost_eur < best_sol.total_cost_eur:
            best_sol = sol
        if phi < best_phi:
            best_phi = phi
        pts.append((p_cap, phi))
        pts.sort(key=lambda item: item[0])
        return phi, sol

    pts.append((p_hi, best_phi))

    # Find lowest feasible peak cap (0.0 may be infeasible if terminal SoC or
    # zero-shortage constraints require grid import)
    p_lo = 0.0
    try:
        evaluate(0.0)
    except ValueError:
        # Exact 60-step binary search for minimum feasible P_cap in (0, p_hi]
        lo_f = 0.0
        hi_f = p_hi
        for _ in range(60):
            if hi_f - lo_f <= 1e-13 * max(1.0, p_hi):
                break
            mid_f = 0.5 * (lo_f + hi_f)
            try:
                _try_solve(mid_f)
                evals += 1
                hi_f = mid_f
            except ValueError:
                lo_f = mid_f
        p_lo = hi_f
        if p_hi - p_lo > 1e-13 * max(1.0, p_hi):
            evaluate(p_lo)

    if p_hi - p_lo <= 1e-13 * max(1.0, p_hi):
        return best_sol, evals

    inv_phi_gold = 0.5 * (math.sqrt(5.0) - 1.0)
    a = p_lo
    b = p_hi
    # Ensure at least one interior point
    m = a + (1.0 - inv_phi_gold) * (b - a)
    evaluate(m)

    for _ in range(80):
        # Find index of current best evaluated point
        best_idx = 0
        for idx in range(1, len(pts)):
            if pts[idx][1] < pts[best_idx][1]:
                best_idx = idx
        p_best, phi_best = pts[best_idx]

        # Update tight bracket [left_p, right_p] around best_idx
        left_p = pts[best_idx - 1][0] if best_idx > 0 else p_best
        right_p = pts[best_idx + 1][0] if best_idx + 1 < len(pts) else p_best
        if right_p - left_p <= 1e-13 * max(1.0, p_hi):
            break

        # Try exact piecewise-linear secant lower-bound intersection if 2 points exist on each side
        cand_p: float | None = None
        bracket_span = right_p - left_p
        if best_idx >= 2 and best_idx + 2 < len(pts):
            p0, f0 = pts[best_idx - 2]
            p1, f1 = pts[best_idx - 1]
            p2, f2 = pts[best_idx + 1]
            p3, f3 = pts[best_idx + 2]
            d_left = p1 - p0
            d_right = p3 - p2
            if d_left > 1e-9 * max(1.0, p_hi) and d_right > 1e-9 * max(1.0, p_hi):
                s_left = (f1 - f0) / d_left
                s_right = (f3 - f2) / d_right
                if s_left < -1e-15 and s_right > 1e-15:
                    # Intersection of left and right lower-bound lines
                    p_int = ((f2 - s_right * p2) - (f1 - s_left * p1)) / (
                        s_left - s_right
                    )
                    lb_val = f1 + s_left * (p_int - p1)
                    well_conditioned = (
                        d_left >= 0.05 * bracket_span
                        and d_right >= 0.05 * bracket_span
                        and lb_val <= phi_best + 1e-12 * max(1.0, abs(phi_best))
                    )
                    if well_conditioned and (
                        phi_best - lb_val <= 1e-13 * max(1.0, abs(phi_best))
                    ):
                        break
                    if left_p + 1e-13 < p_int < right_p - 1e-13 and (
                        abs(p_int - p_best) > 1e-13 * max(1.0, p_hi)
                    ):
                        cand_p = p_int

        # Also check 1-sided exact kink intersection using (p1, f1) -> (p_best, phi_best)
        if cand_p is None and best_idx >= 1 and best_idx + 2 < len(pts):
            p0, f0 = pts[best_idx - 1]
            p1, f1 = p_best, phi_best
            p2, f2 = pts[best_idx + 1]
            p3, f3 = pts[best_idx + 2]
            if p1 - p0 > 1e-9 * max(1.0, p_hi) and p3 - p2 > 1e-9 * max(1.0, p_hi):
                s_left = (f1 - f0) / (p1 - p0)
                s_right = (f3 - f2) / (p3 - p2)
                if s_left < -1e-15 and s_right > 1e-15:
                    p_int = ((f2 - s_right * p2) - (f1 - s_left * p1)) / (
                        s_left - s_right
                    )
                    lb_val = f1 + s_left * (p_int - p1)
                    if p1 + 1e-12 < p_int < p2 - 1e-12 and (
                        phi_best - lb_val > 1e-12 * max(1.0, abs(phi_best))
                    ):
                        cand_p = p_int

        if cand_p is None and best_idx >= 2 and best_idx + 1 < len(pts):
            p0, f0 = pts[best_idx - 2]
            p1, f1 = pts[best_idx - 1]
            p2, f2 = p_best, phi_best
            p3, f3 = pts[best_idx + 1]
            if p1 - p0 > 1e-9 * max(1.0, p_hi) and p3 - p2 > 1e-9 * max(1.0, p_hi):
                s_left = (f1 - f0) / (p1 - p0)
                s_right = (f3 - f2) / (p3 - p2)
                if s_left < -1e-15 and s_right > 1e-15:
                    p_int = ((f2 - s_right * p2) - (f1 - s_left * p1)) / (
                        s_left - s_right
                    )
                    lb_val = f1 + s_left * (p_int - p1)
                    if p1 + 1e-12 < p_int < p2 - 1e-12 and (
                        phi_best - lb_val > 1e-12 * max(1.0, abs(phi_best))
                    ):
                        cand_p = p_int

        dup_tol = 1e-13 * max(1.0, p_hi)
        if cand_p is not None and any(abs(cand_p - p_ex) <= dup_tol for p_ex, _ in pts):
            cand_p = None

        if cand_p is None:
            # Golden-section step into the wider side of [left_p, p_best, right_p]
            left_span = p_best - left_p
            right_span = right_p - p_best
            if right_span >= left_span:
                cand_p = p_best + (1.0 - inv_phi_gold) * right_span
            else:
                cand_p = p_best - (1.0 - inv_phi_gold) * left_span

        # Only terminate on duplicate after golden-section fallback cannot shrink bracket
        if any(abs(cand_p - p_ex) <= dup_tol for p_ex, _ in pts):
            break
        evaluate(cand_p)

    return best_sol, evals


def _parse_dispatch_inputs(params: Mapping[str, Any]) -> _DispatchInputs:
    cfg = _require_mapping(params, "params")
    demand_kw = _require_float_series(
        cfg.get("charging_demand_kw"),
        "charging_demand_kw",
        min_value=0.0,
    )
    horizon = len(demand_kw)
    spot_price = _require_float_series(
        cfg.get("spot_price_eur_per_kwh"),
        "spot_price_eur_per_kwh",
        expected_len=horizon,
    )

    if cfg.get("pv_generation_kw") is None:
        pv_kw = [0.0] * horizon
    else:
        pv_kw = _require_float_series(
            cfg["pv_generation_kw"],
            "pv_generation_kw",
            expected_len=horizon,
            min_value=0.0,
        )

    if cfg.get("export_price_eur_per_kwh") is None:
        export_price = [0.0] * horizon
    else:
        export_price = _require_float_series(
            cfg["export_price_eur_per_kwh"],
            "export_price_eur_per_kwh",
            expected_len=horizon,
        )

    dt_hours = _require_finite_float(
        cfg.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )

    if cfg.get("grid_import_cap_profile_kw") is not None:
        grid_cap_profile = _require_float_series(
            cfg["grid_import_cap_profile_kw"],
            "grid_import_cap_profile_kw",
            expected_len=horizon,
            min_value=0.0,
        )
    else:
        grid_cap_scalar = _require_finite_float(
            cfg.get("grid_import_cap_kw"), "grid_import_cap_kw", min_value=0.0
        )
        grid_cap_profile = [grid_cap_scalar] * horizon

    grid_export_cap_kw = _require_finite_float(
        cfg.get("grid_export_cap_kw", 0.0), "grid_export_cap_kw", min_value=0.0
    )
    peak_demand_charge = _require_finite_float(
        cfg.get("peak_demand_charge_eur_per_kw", 0.0),
        "peak_demand_charge_eur_per_kw",
        min_value=0.0,
    )
    voll = _require_finite_float(
        cfg.get("voll_eur_per_kwh", 5.0), "voll_eur_per_kwh", min_value=0.0
    )
    curt_cost = _require_finite_float(
        cfg.get("curtailment_cost_eur_per_kwh", 0.0),
        "curtailment_cost_eur_per_kwh",
        min_value=0.0,
    )

    bess_cap = _require_finite_float(
        cfg.get("bess_capacity_kwh", 0.0), "bess_capacity_kwh", min_value=0.0
    )
    default_power = cfg.get("bess_power_kw", 0.0)
    bess_ch_kw = _require_finite_float(
        cfg.get("bess_charge_power_kw", default_power),
        "bess_charge_power_kw",
        min_value=0.0,
    )
    bess_dis_kw = _require_finite_float(
        cfg.get("bess_discharge_power_kw", default_power),
        "bess_discharge_power_kw",
        min_value=0.0,
    )

    soc_min = _require_finite_float(
        cfg.get("soc_min_fraction", 0.10),
        "soc_min_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    soc_max = _require_finite_float(
        cfg.get("soc_max_fraction", 0.90),
        "soc_max_fraction",
        min_value=soc_min,
        max_value=1.0,
    )
    default_init = min(soc_max, max(soc_min, 0.50))
    init_soc = _require_finite_float(
        cfg.get("initial_soc_fraction", default_init),
        "initial_soc_fraction",
        min_value=soc_min,
        max_value=soc_max,
    )

    eta_c = _require_finite_float(
        cfg.get("charge_efficiency", 0.95),
        "charge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    eta_d = _require_finite_float(
        cfg.get("discharge_efficiency", 0.95),
        "discharge_efficiency",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    # Use the same lossless limit in sizing, dispatch bounds and flow recovery.
    if 1.0 - eta_c * eta_d <= 1e-15:
        eta_c = eta_d = 1.0
    sd_per_hour = _require_finite_float(
        cfg.get("self_discharge_rate_per_hour", 0.0),
        "self_discharge_rate_per_hour",
        min_value=0.0,
        max_value=0.5,
        strict_max=True,
    )
    gamma = (1.0 - sd_per_hour) ** dt_hours

    # Default terminal floor equals passive decay floor clamped to [soc_min, soc_max],
    # guaranteeing idle BESS feasibility when caller does not tighten terminal_soc_min.
    passive_terminal = init_soc * (gamma**horizon)
    default_term_min = max(soc_min, min(soc_max, passive_terminal))
    term_min_raw = cfg.get("terminal_soc_min_fraction")
    term_min = (
        default_term_min
        if term_min_raw is None
        else _require_finite_float(
            term_min_raw,
            "terminal_soc_min_fraction",
            min_value=soc_min,
            max_value=soc_max,
        )
    )
    term_max_raw = cfg.get("terminal_soc_max_fraction")
    term_max = (
        soc_max
        if term_max_raw is None
        else _require_finite_float(
            term_max_raw,
            "terminal_soc_max_fraction",
            min_value=term_min,
            max_value=soc_max,
        )
    )

    deg_cost = _require_finite_float(
        cfg.get("degradation_cost_eur_per_kwh", 0.02),
        "degradation_cost_eur_per_kwh",
        min_value=0.0,
    )
    include_ts = _require_bool(
        cfg.get("include_timeseries", True), "include_timeseries"
    )

    return _DispatchInputs(
        charging_demand_kw=demand_kw,
        pv_generation_kw=pv_kw,
        spot_price=spot_price,
        export_price=export_price,
        grid_import_cap_kw=grid_cap_profile,
        grid_export_cap_kw=grid_export_cap_kw,
        dt_hours=dt_hours,
        peak_demand_charge_eur_per_kw=peak_demand_charge,
        voll_eur_per_kwh=voll,
        curtailment_cost_eur_per_kwh=curt_cost,
        bess_capacity_kwh=bess_cap,
        bess_charge_power_kw=bess_ch_kw,
        bess_discharge_power_kw=bess_dis_kw,
        soc_min_fraction=soc_min,
        soc_max_fraction=soc_max,
        initial_soc_fraction=init_soc,
        terminal_soc_min_fraction=term_min,
        terminal_soc_max_fraction=term_max,
        charge_efficiency=eta_c,
        discharge_efficiency=eta_d,
        self_discharge_rate_per_hour=sd_per_hour,
        retention_factor=gamma,
        degradation_cost_eur_per_kwh=deg_cost,
        include_timeseries=include_ts,
    )


def _make_baseline_inputs(inp: _DispatchInputs) -> _DispatchInputs:
    """Identical grid/tariff/shortage problem with zero BESS capacity and power."""
    return _DispatchInputs(
        charging_demand_kw=inp.charging_demand_kw,
        pv_generation_kw=inp.pv_generation_kw,
        spot_price=inp.spot_price,
        export_price=inp.export_price,
        grid_import_cap_kw=inp.grid_import_cap_kw,
        grid_export_cap_kw=inp.grid_export_cap_kw,
        dt_hours=inp.dt_hours,
        peak_demand_charge_eur_per_kw=inp.peak_demand_charge_eur_per_kw,
        voll_eur_per_kwh=inp.voll_eur_per_kwh,
        curtailment_cost_eur_per_kwh=inp.curtailment_cost_eur_per_kwh,
        bess_capacity_kwh=0.0,
        bess_charge_power_kw=0.0,
        bess_discharge_power_kw=0.0,
        soc_min_fraction=0.0,
        soc_max_fraction=0.0,
        initial_soc_fraction=0.0,
        terminal_soc_min_fraction=0.0,
        terminal_soc_max_fraction=0.0,
        charge_efficiency=inp.charge_efficiency,
        discharge_efficiency=inp.discharge_efficiency,
        self_discharge_rate_per_hour=0.0,
        retention_factor=1.0,
        degradation_cost_eur_per_kwh=0.0,
        include_timeseries=False,
    )


def _format_dispatch_output(
    inp: _DispatchInputs,
    opt: _SolvedDispatch,
    base: _SolvedDispatch,
    peak_iters: int,
) -> dict[str, Any]:
    dt = inp.dt_hours
    horizon = len(inp.charging_demand_kw)
    e_cap = inp.bess_capacity_kwh
    passive_end = inp.initial_soc_fraction * (inp.retention_factor**horizon)
    idle_feasible = e_cap == 0.0 or (
        passive_end >= inp.soc_min_fraction - 1e-12
        and inp.terminal_soc_min_fraction - 1e-12
        <= passive_end
        <= inp.terminal_soc_max_fraction + 1e-12
    )

    total_demand_kwh = math.fsum(inp.charging_demand_kw) * dt
    total_pv_kwh = math.fsum(inp.pv_generation_kw) * dt
    total_pv_curt_kwh = math.fsum(opt.pv_curtailed_kw) * dt
    total_grid_imp_kwh = math.fsum(opt.grid_import_kw) * dt
    total_grid_exp_kwh = math.fsum(opt.grid_export_kw) * dt
    total_ch_kwh = math.fsum(opt.bess_charge_kw) * dt
    total_dis_kwh = math.fsum(opt.bess_discharge_kw) * dt
    total_unserved_kwh = math.fsum(opt.unserved_kw) * dt
    base_unserved_kwh = math.fsum(base.unserved_kw) * dt
    delta_stored_kwh = opt.soc_kwh[-1] - opt.soc_kwh[0]
    total_bess_losses_kwh = max(
        0.0, math.fsum((total_ch_kwh, -total_dis_kwh, -delta_stored_kwh))
    )
    eq_cycles = (
        0.5 * math.fsum((total_ch_kwh, total_dis_kwh)) / e_cap if e_cap > 0.0 else 0.0
    )

    soc_fraction = (
        [e / e_cap for e in opt.soc_kwh] if e_cap > 0.0 else [0.0] * (horizon + 1)
    )

    total_savings = math.fsum((base.total_cost_eur, -opt.total_cost_eur))
    energy_export_savings = math.fsum(
        (
            base.energy_cost_eur,
            -base.export_revenue_eur,
            -opt.energy_cost_eur,
            opt.export_revenue_eur,
        )
    )
    peak_savings = math.fsum((base.peak_demand_cost_eur, -opt.peak_demand_cost_eur))
    shortage_savings = math.fsum((base.shortage_cost_eur, -opt.shortage_cost_eur))

    result: dict[str, Any] = {
        "costs": {
            "energy_cost_eur": opt.energy_cost_eur,
            "export_revenue_eur": opt.export_revenue_eur,
            "peak_demand_cost_eur": opt.peak_demand_cost_eur,
            "degradation_cost_eur": opt.degradation_cost_eur,
            "shortage_cost_eur": opt.shortage_cost_eur,
            "curtailment_cost_eur": opt.curtailment_cost_eur,
            "total_cost_eur": opt.total_cost_eur,
        },
        "energy_summary": {
            "total_demand_kwh": total_demand_kwh,
            "total_pv_kwh": total_pv_kwh,
            "total_pv_curtailed_kwh": total_pv_curt_kwh,
            "total_grid_import_kwh": total_grid_imp_kwh,
            "total_grid_export_kwh": total_grid_exp_kwh,
            "total_bess_charge_kwh": total_ch_kwh,
            "total_bess_discharge_kwh": total_dis_kwh,
            "total_bess_losses_kwh": total_bess_losses_kwh,
            "total_unserved_kwh": total_unserved_kwh,
            "peak_grid_import_kw": opt.peak_grid_import_kw,
            "initial_soc_kwh": opt.soc_kwh[0],
            "terminal_soc_kwh": opt.soc_kwh[-1],
            "equivalent_full_cycles": eq_cycles,
        },
        "baseline": {
            "energy_cost_eur": base.energy_cost_eur,
            "export_revenue_eur": base.export_revenue_eur,
            "peak_demand_cost_eur": base.peak_demand_cost_eur,
            "shortage_cost_eur": base.shortage_cost_eur,
            "curtailment_cost_eur": base.curtailment_cost_eur,
            "total_cost_eur": base.total_cost_eur,
            "peak_grid_import_kw": base.peak_grid_import_kw,
            "total_unserved_kwh": base_unserved_kwh,
        },
        "savings": {
            "total_savings_eur": total_savings,
            "energy_and_export_savings_eur": energy_export_savings,
            "peak_demand_savings_eur": peak_savings,
            "shortage_savings_eur": shortage_savings,
            "idle_bess_feasible": idle_feasible,
        },
        "solver_diagnostics": {
            "horizon_steps": horizon,
            "dt_hours": dt,
            "renormalization_count": opt.renormalization_count,
            "peak_search_iterations": peak_iters,
            "max_power_balance_residual_kw": opt.max_power_balance_residual_kw,
            "max_soc_balance_residual_kwh": opt.max_soc_balance_residual_kwh,
        },
    }

    if inp.include_timeseries:
        result["timeseries"] = {
            "grid_import_kw": opt.grid_import_kw,
            "grid_export_kw": opt.grid_export_kw,
            "bess_charge_kw": opt.bess_charge_kw,
            "bess_discharge_kw": opt.bess_discharge_kw,
            "soc_kwh": opt.soc_kwh,
            "soc_fraction": soc_fraction,
            "unserved_charging_kw": opt.unserved_kw,
            "pv_curtailed_kw": opt.pv_curtailed_kw,
            "shadow_price_eur_per_kwh": opt.shadow_price,
        }
    return result


def optimize_bess_booster_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact optimal BESS booster dispatch via O(T log T) Slope Trick DP.

    Args:
        params: Dispatch configuration dict with charging_demand_kw,
            spot_price_eur_per_kwh, optional pv_generation_kw & export_price_eur_per_kwh,
            grid_import_cap_kw (or grid_import_cap_profile_kw), peak_demand_charge_eur_per_kw,
            voll_eur_per_kwh, and BESS sizing/efficiency/SoC/degradation parameters.

    Returns:
        Dict with exact optimal dispatch timeseries, cost breakdown, energy summary,
        exact grid-only baseline (identical grid cap & shortage accounting), savings,
        and solver diagnostics.
    """
    inp = _parse_dispatch_inputs(params)
    opt_sol, peak_iters = _solve_dispatch_with_peak_charge(inp)
    base_sol, _ = _solve_dispatch_with_peak_charge(_make_baseline_inputs(inp))
    return _format_dispatch_output(inp, opt_sol, base_sol, peak_iters)


# ---------------------------------------------------------------------------
# 4. Exact Binary-Search Minimum BESS Booster Sizing & Economics
# ---------------------------------------------------------------------------


def _zero_shortage_margin(
    *,
    demand_kw: Sequence[float],
    pv_kw: Sequence[float],
    grid_cap_kw: Sequence[float],
    grid_export_cap_kw: float,
    dt_hours: float,
    e_cap_kwh: float,
    p_charge_kw: float,
    p_discharge_kw: float,
    soc_min: float,
    soc_max: float,
    init_soc: float,
    term_min: float,
    term_max: float,
    eta_c: float,
    eta_d: float,
    gamma: float,
) -> float:
    """Exact concave O(T) feasibility margin M(e_cap) for zero unserved load.

    M(e_cap) >= 0 iff a feasible zero-shortage BESS trajectory exists under the
    given capacity, inverter limits, grid import/export limits, asymmetric
    efficiencies (including simultaneous round-trip dissipation when eta_c*eta_d < 1),
    standby retention gamma, and terminal SoC bounds.
    """
    e_min = soc_min * e_cap_kwh
    e_max = soc_max * e_cap_kwh
    e_t_min = term_min * e_cap_kwh
    e_t_max = term_max * e_cap_kwh
    e_hi = init_soc * e_cap_kwh
    e_lo = init_soc * e_cap_kwh

    a_cap = p_charge_kw * dt_hours
    b_cap = p_discharge_kw * dt_hours
    inv_eta_d = 1.0 / eta_d
    min_margin = math.inf

    for d_kw, g_kw, cap_kw in zip(demand_kw, pv_kw, grid_cap_kw, strict=True):
        net_load = d_kw - g_kw
        u_min_ns = -(d_kw + grid_export_cap_kw) * dt_hours
        u_max_ns = (cap_kw - net_load) * dt_hours

        if u_max_ns < 0.0:
            req_dis_e = -u_max_ns
            if req_dis_e > b_cap + 1e-12:
                return -(req_dis_e - b_cap)
            z_max = -req_dis_e * inv_eta_d
        else:
            z_max = eta_c * min(a_cap, u_max_ns)

        # Exact minimum stored energy change z_min = min(eta_c*a - b/eta_d)
        # over a in [0, a_cap], b in [0, b_cap], a - b >= u_min_ns.
        a_for_full_dis = max(0.0, b_cap + u_min_ns)
        if a_for_full_dis <= a_cap:
            z_min = eta_c * a_for_full_dis - b_cap * inv_eta_d
        else:
            z_min = eta_c * a_cap - (a_cap - u_min_ns) * inv_eta_d

        # Concave e_hi recurrence & convex e_lo recurrence (no artificial clamping)
        e_hi = min(e_max, gamma * e_hi + z_max)
        e_lo = max(e_min, gamma * e_lo + z_min)

        m_step = min(e_hi - e_min, e_max - e_lo, e_hi - e_lo)
        if m_step < min_margin:
            min_margin = m_step

    m_term = min(e_hi - e_t_min, e_t_max - e_lo)
    if m_term < min_margin:
        min_margin = m_term
    return min_margin


def _compute_booster_economics(
    *,
    bess_capacity_kwh: float,
    bess_power_kw: float,
    avoided_grid_upgrade_kw: float,
    horizon_operational_savings_eur: float,
    horizon_hours: float,
    cfg: Mapping[str, Any],
) -> dict[str, Any]:
    capex_per_kwh = _require_finite_float(
        cfg.get("bess_capex_eur_per_kwh", 250.0),
        "bess_capex_eur_per_kwh",
        min_value=0.0,
    )
    capex_per_kw = _require_finite_float(
        cfg.get("bess_power_capex_eur_per_kw", 120.0),
        "bess_power_capex_eur_per_kw",
        min_value=0.0,
    )
    opex_per_kw_yr = _require_finite_float(
        cfg.get("bess_fixed_opex_eur_per_kw_year", 10.0),
        "bess_fixed_opex_eur_per_kw_year",
        min_value=0.0,
    )
    if cfg.get("grid_upgrade_capex_eur") is not None:
        grid_upgrade_capex = _require_finite_float(
            cfg["grid_upgrade_capex_eur"], "grid_upgrade_capex_eur", min_value=0.0
        )
    elif cfg.get("grid_upgrade_capex_eur_per_kw") is not None:
        per_kw = _require_finite_float(
            cfg["grid_upgrade_capex_eur_per_kw"],
            "grid_upgrade_capex_eur_per_kw",
            min_value=0.0,
        )
        grid_upgrade_capex = per_kw * avoided_grid_upgrade_kw
    else:
        grid_upgrade_capex = 0.0

    lifetime_years = _require_int(
        cfg.get("project_lifetime_years", 10), "project_lifetime_years", min_value=1
    )
    discount_rate = _require_finite_float(
        cfg.get("discount_rate", 0.07), "discount_rate", min_value=0.0, max_value=1.0
    )
    deferral_raw = cfg.get("grid_upgrade_deferral_years")
    deferral_years: float | None = None
    if deferral_raw is not None:
        deferral_years = _require_finite_float(
            deferral_raw, "grid_upgrade_deferral_years", min_value=0.0
        )

    default_ann = 8760.0 / horizon_hours if horizon_hours > 0.0 else 1.0
    ann_factor = _require_finite_float(
        cfg.get("annualization_factor", default_ann),
        "annualization_factor",
        min_value=0.0,
        strict_min=True,
    )

    bess_capex = math.fsum(
        (bess_capacity_kwh * capex_per_kwh, bess_power_kw * capex_per_kw)
    )
    annual_opex = bess_power_kw * opex_per_kw_yr
    annual_op_savings = horizon_operational_savings_eur * ann_factor
    annual_net_cf = math.fsum((annual_op_savings, -annual_opex))

    if deferral_years is None or deferral_years >= float(lifetime_years):
        avoided_grid_pv = grid_upgrade_capex
    elif deferral_years == 0.0:
        avoided_grid_pv = 0.0
    else:
        avoided_grid_pv = grid_upgrade_capex * (
            1.0 - (1.0 + discount_rate) ** (-deferral_years)
        )

    pv_cashflows = [
        annual_net_cf / ((1.0 + discount_rate) ** yr)
        for yr in range(1, lifetime_years + 1)
    ]
    total_pv_cf = math.fsum(pv_cashflows)

    bess_only_npv = math.fsum((total_pv_cf, -bess_capex))
    net_initial_capex = math.fsum((bess_capex, -avoided_grid_pv))
    total_npv = math.fsum((total_pv_cf, -net_initial_capex))

    simple_payback: float | None
    if net_initial_capex <= 0.0:
        simple_payback = 0.0
    elif annual_net_cf > 0.0:
        simple_payback = net_initial_capex / annual_net_cf
    else:
        simple_payback = None

    discounted_payback: float | None
    if net_initial_capex <= 0.0:
        discounted_payback = 0.0
    elif annual_net_cf <= 0.0:
        discounted_payback = None
    else:
        cum = 0.0
        discounted_payback = None
        for yr_idx, disc_cf in enumerate(pv_cashflows, start=1):
            prev = cum
            cum = math.fsum((cum, disc_cf))
            if cum >= net_initial_capex - 1e-12:
                frac = (net_initial_capex - prev) / disc_cf if disc_cf > 0.0 else 0.0
                discounted_payback = float(yr_idx - 1) + min(1.0, max(0.0, frac))
                break

    return {
        "bess_capex_eur": bess_capex,
        "annual_opex_eur": annual_opex,
        "annual_operational_savings_eur": annual_op_savings,
        "annual_net_cashflow_eur": annual_net_cf,
        "avoided_grid_upgrade_pv_eur": avoided_grid_pv,
        "net_initial_capex_eur": net_initial_capex,
        "bess_only_npv_eur": bess_only_npv,
        "total_npv_eur": total_npv,
        "simple_payback_years": simple_payback,
        "discounted_payback_years": discounted_payback,
        "project_lifetime_years": lifetime_years,
        "discount_rate": discount_rate,
        "annualization_factor": ann_factor,
    }


def size_bess_booster(params: Mapping[str, Any]) -> dict[str, Any]:
    """Find exact minimum BESS booster (kW, kWh) for zero unserved charging energy.

    Uses exact O(T) zero-shortage feasibility oracle with exponential bracketing
    and 60-step binary search, verifies the sized booster with the full O(T log T)
    Slope Trick dispatch solver, and computes grid-upgrade-avoidance & arbitrage
    NPV/payback economics.
    """
    cfg = _require_mapping(params, "params")
    # Parse base dispatch inputs (bess_capacity_kwh/power default to 0 for parsing)
    base_inp = _parse_dispatch_inputs(cfg)
    horizon = len(base_inp.charging_demand_kw)
    dt = base_inp.dt_hours

    max_cap_kwh = _require_finite_float(
        cfg.get("max_bess_capacity_kwh", 1_000_000.0),
        "max_bess_capacity_kwh",
        min_value=0.0,
        strict_min=True,
    )
    ch_dis_ratio = _require_finite_float(
        cfg.get("charge_to_discharge_power_ratio", 1.0),
        "charge_to_discharge_power_ratio",
        min_value=0.0,
        strict_min=True,
    )
    min_c_rate_raw = cfg.get("min_c_rate")
    min_c_rate = (
        None
        if min_c_rate_raw is None
        else _require_finite_float(
            min_c_rate_raw, "min_c_rate", min_value=0.0, strict_min=True
        )
    )
    max_c_rate_raw = cfg.get("max_c_rate")
    max_c_rate = (
        None
        if max_c_rate_raw is None
        else _require_finite_float(
            max_c_rate_raw, "max_c_rate", min_value=0.0, strict_min=True
        )
    )
    if min_c_rate is not None and max_c_rate is not None and min_c_rate > max_c_rate:
        raise ValueError("min_c_rate must be <= max_c_rate")

    tol_kwh = _require_finite_float(
        cfg.get("sizing_tolerance_kwh", 1e-4),
        "sizing_tolerance_kwh",
        min_value=0.0,
        strict_min=True,
    )

    # Compute exact grid-only baseline first
    baseline_inp = _make_baseline_inputs(base_inp)
    base_sol, peak_iters = _solve_dispatch_with_peak_charge(baseline_inp)
    baseline_unserved_kwh = math.fsum(base_sol.unserved_kw) * dt

    deficits_kw = [
        max(0.0, d - g - cap)
        for d, g, cap in zip(
            base_inp.charging_demand_kw,
            base_inp.pv_generation_kw,
            base_inp.grid_import_cap_kw,
            strict=True,
        )
    ]
    min_discharge_kw = max(deficits_kw) if deficits_kw else 0.0
    total_deficit_kwh = math.fsum(deficits_kw) * dt

    if min_discharge_kw <= 1e-12:
        verification_inp = baseline_inp
        opt_sol = base_sol
        if baseline_unserved_kwh > 0.0:
            # Every deficit here is <= 1e-12 kW, so clamping only removes float noise.
            verification_inp = replace(
                baseline_inp,
                allow_shortage=False,
                charging_demand_kw=[
                    min(d, g + cap)
                    for d, g, cap in zip(
                        baseline_inp.charging_demand_kw,
                        baseline_inp.pv_generation_kw,
                        baseline_inp.grid_import_cap_kw,
                        strict=True,
                    )
                ],
            )
            opt_sol, peak_iters = _solve_dispatch_with_peak_charge(verification_inp)
        econ = _compute_booster_economics(
            bess_capacity_kwh=0.0,
            bess_power_kw=0.0,
            avoided_grid_upgrade_kw=0.0,
            horizon_operational_savings_eur=0.0,
            horizon_hours=float(horizon) * dt,
            cfg=cfg,
        )
        return {
            "feasible": True,
            "infeasibility_reason": None,
            "min_bess_power_kw": 0.0,
            "min_bess_charge_power_kw": 0.0,
            "min_bess_capacity_kwh": 0.0,
            "usable_bess_capacity_kwh": 0.0,
            "c_rate_at_peak": 0.0,
            "duration_hours": 0.0,
            "baseline_unserved_kwh": baseline_unserved_kwh,
            "sized_unserved_kwh": 0.0,
            "avoided_grid_upgrade_kw": 0.0,
            "binary_search_iterations": 0,
            "dispatch_verification": _format_dispatch_output(
                verification_inp, opt_sol, base_sol, peak_iters
            ),
            "economics": econ,
        }

    usable_frac = base_inp.soc_max_fraction - base_inp.soc_min_fraction
    if usable_frac <= 1e-12:
        econ = _compute_booster_economics(
            bess_capacity_kwh=0.0,
            bess_power_kw=0.0,
            avoided_grid_upgrade_kw=0.0,
            horizon_operational_savings_eur=0.0,
            horizon_hours=float(horizon) * dt,
            cfg=cfg,
        )
        return {
            "feasible": False,
            "infeasibility_reason": "zero_usable_soc_window",
            "min_bess_power_kw": min_discharge_kw,
            "min_bess_charge_power_kw": min_discharge_kw * ch_dis_ratio,
            "min_bess_capacity_kwh": None,
            "usable_bess_capacity_kwh": None,
            "c_rate_at_peak": None,
            "duration_hours": None,
            "baseline_unserved_kwh": baseline_unserved_kwh,
            "sized_unserved_kwh": baseline_unserved_kwh,
            "avoided_grid_upgrade_kw": 0.0,
            "binary_search_iterations": 0,
            "dispatch_verification": None,
            "economics": econ,
        }

    def power_for_cap(e_cap: float) -> tuple[float, float]:
        p_dis = min_discharge_kw
        if min_c_rate is not None:
            p_dis = max(p_dis, min_c_rate * e_cap)
        p_ch = p_dis * ch_dis_ratio
        return p_ch, p_dis

    def margin_of_cap(e_cap: float) -> float:
        p_ch, p_dis = power_for_cap(e_cap)
        return _zero_shortage_margin(
            demand_kw=base_inp.charging_demand_kw,
            pv_kw=base_inp.pv_generation_kw,
            grid_cap_kw=base_inp.grid_import_cap_kw,
            grid_export_cap_kw=base_inp.grid_export_cap_kw,
            dt_hours=dt,
            e_cap_kwh=e_cap,
            p_charge_kw=p_ch,
            p_discharge_kw=p_dis,
            soc_min=base_inp.soc_min_fraction,
            soc_max=base_inp.soc_max_fraction,
            init_soc=base_inp.initial_soc_fraction,
            term_min=base_inp.terminal_soc_min_fraction,
            term_max=base_inp.terminal_soc_max_fraction,
            eta_c=base_inp.charge_efficiency,
            eta_d=base_inp.discharge_efficiency,
            gamma=base_inp.retention_factor,
        )

    def check_cap(e_cap: float) -> bool:
        return margin_of_cap(e_cap) >= 0.0

    e_floor = min_discharge_kw / max_c_rate if max_c_rate is not None else 0.0
    if e_floor > max_cap_kwh:
        econ = _compute_booster_economics(
            bess_capacity_kwh=0.0,
            bess_power_kw=0.0,
            avoided_grid_upgrade_kw=0.0,
            horizon_operational_savings_eur=0.0,
            horizon_hours=float(horizon) * dt,
            cfg=cfg,
        )
        return {
            "feasible": False,
            "infeasibility_reason": "exceeds_max_bess_capacity_kwh",
            "min_bess_power_kw": min_discharge_kw,
            "min_bess_charge_power_kw": min_discharge_kw * ch_dis_ratio,
            "min_bess_capacity_kwh": None,
            "usable_bess_capacity_kwh": None,
            "c_rate_at_peak": None,
            "duration_hours": None,
            "baseline_unserved_kwh": baseline_unserved_kwh,
            "sized_unserved_kwh": baseline_unserved_kwh,
            "avoided_grid_upgrade_kw": 0.0,
            "binary_search_iterations": 0,
            "dispatch_verification": None,
            "economics": econ,
        }

    # Partition [e_floor, max_cap_kwh] at min_c_rate kink so margin_of_cap is
    # strictly concave on each sub-interval. Maximize concave margin to locate
    # ANY feasible point inside bounded feasible intervals (even when
    # terminal_soc_min > initial_soc or self_discharge > 0 caps large capacities),
    # then binary-search down to the exact minimum feasible capacity.
    pieces: list[tuple[float, float]] = []
    if min_c_rate is not None:
        e_kink = min_discharge_kw / min_c_rate
        if e_floor < e_kink < max_cap_kwh:
            pieces.append((e_floor, e_kink))
            pieces.append((e_kink, max_cap_kwh))
        else:
            pieces.append((e_floor, max_cap_kwh))
    else:
        pieces.append((e_floor, max_cap_kwh))

    iters = 0
    found_bracket: tuple[float, float] | None = None
    inv_phi = 0.5 * (math.sqrt(5.0) - 1.0)

    for seg_lo, seg_hi in pieces:
        iters += 1
        m_lo = margin_of_cap(seg_lo)
        if m_lo >= 0.0:
            found_bracket = (seg_lo, seg_lo)
            break

        # Fast probe at natural single-step / total-deficit scales before golden search
        probes = [
            min(
                seg_hi,
                max(
                    seg_lo,
                    (min_discharge_kw * dt)
                    / (base_inp.discharge_efficiency * usable_frac),
                ),
            ),
            min(
                seg_hi,
                max(
                    seg_lo,
                    total_deficit_kwh / (base_inp.discharge_efficiency * usable_frac),
                ),
            ),
            seg_hi,
        ]
        e_feas: float | None = None
        for p_cand in probes:
            if p_cand <= seg_lo:
                continue
            iters += 1
            if margin_of_cap(p_cand) >= 0.0:
                e_feas = p_cand
                break

        if e_feas is None:
            # Concave golden-section maximization of margin_of_cap on [seg_lo, seg_hi]
            a_g = seg_lo
            b_g = seg_hi
            c_g = b_g - inv_phi * (b_g - a_g)
            d_g = a_g + inv_phi * (b_g - a_g)
            fc = margin_of_cap(c_g)
            fd = margin_of_cap(d_g)
            iters += 2
            if fc >= 0.0:
                e_feas = c_g
            elif fd >= 0.0:
                e_feas = d_g
            else:
                for _ in range(90):
                    if b_g - a_g <= tol_kwh * 0.25:
                        break
                    if fc < fd:
                        a_g = c_g
                        c_g = d_g
                        fc = fd
                        d_g = a_g + inv_phi * (b_g - a_g)
                        fd = margin_of_cap(d_g)
                        iters += 1
                        if fd >= 0.0:
                            e_feas = d_g
                            break
                    else:
                        b_g = d_g
                        d_g = c_g
                        fd = fc
                        c_g = b_g - inv_phi * (b_g - a_g)
                        fc = margin_of_cap(c_g)
                        iters += 1
                        if fc >= 0.0:
                            e_feas = c_g
                            break
                if e_feas is None:
                    mid_g = 0.5 * (a_g + b_g)
                    iters += 1
                    if check_cap(mid_g):
                        e_feas = mid_g

        if e_feas is not None:
            found_bracket = (seg_lo, e_feas)
            break

    if found_bracket is None:
        econ = _compute_booster_economics(
            bess_capacity_kwh=0.0,
            bess_power_kw=0.0,
            avoided_grid_upgrade_kw=0.0,
            horizon_operational_savings_eur=0.0,
            horizon_hours=float(horizon) * dt,
            cfg=cfg,
        )
        return {
            "feasible": False,
            "infeasibility_reason": "insufficient_recharge_energy_or_cap",
            "min_bess_power_kw": min_discharge_kw,
            "min_bess_charge_power_kw": min_discharge_kw * ch_dis_ratio,
            "min_bess_capacity_kwh": None,
            "usable_bess_capacity_kwh": None,
            "c_rate_at_peak": None,
            "duration_hours": None,
            "baseline_unserved_kwh": baseline_unserved_kwh,
            "sized_unserved_kwh": baseline_unserved_kwh,
            "avoided_grid_upgrade_kw": 0.0,
            "binary_search_iterations": iters,
            "dispatch_verification": None,
            "economics": econ,
        }

    e_lo, e_hi = found_bracket
    for _ in range(60):
        if e_hi - e_lo <= tol_kwh:
            break
        mid = 0.5 * (e_lo + e_hi)
        iters += 1
        if check_cap(mid):
            e_hi = mid
        else:
            e_lo = mid

    sized_cap_kwh = e_hi
    sized_ch_kw, sized_dis_kw = power_for_cap(sized_cap_kwh)

    # Verify with exact O(T log T) Slope Trick dispatch solver enforcing hard
    # zero unserved charging energy (allow_shortage=False) even under high peak charges.
    sized_inp = _DispatchInputs(
        charging_demand_kw=base_inp.charging_demand_kw,
        pv_generation_kw=base_inp.pv_generation_kw,
        spot_price=base_inp.spot_price,
        export_price=base_inp.export_price,
        grid_import_cap_kw=base_inp.grid_import_cap_kw,
        grid_export_cap_kw=base_inp.grid_export_cap_kw,
        dt_hours=dt,
        peak_demand_charge_eur_per_kw=base_inp.peak_demand_charge_eur_per_kw,
        voll_eur_per_kwh=base_inp.voll_eur_per_kwh,
        curtailment_cost_eur_per_kwh=base_inp.curtailment_cost_eur_per_kwh,
        bess_capacity_kwh=sized_cap_kwh,
        bess_charge_power_kw=sized_ch_kw,
        bess_discharge_power_kw=sized_dis_kw,
        soc_min_fraction=base_inp.soc_min_fraction,
        soc_max_fraction=base_inp.soc_max_fraction,
        initial_soc_fraction=base_inp.initial_soc_fraction,
        terminal_soc_min_fraction=base_inp.terminal_soc_min_fraction,
        terminal_soc_max_fraction=base_inp.terminal_soc_max_fraction,
        charge_efficiency=base_inp.charge_efficiency,
        discharge_efficiency=base_inp.discharge_efficiency,
        self_discharge_rate_per_hour=base_inp.self_discharge_rate_per_hour,
        retention_factor=base_inp.retention_factor,
        degradation_cost_eur_per_kwh=base_inp.degradation_cost_eur_per_kwh,
        include_timeseries=base_inp.include_timeseries,
        allow_shortage=False,
    )
    opt_sol, peak_iters = _solve_dispatch_with_peak_charge(sized_inp)
    dispatch_report = _format_dispatch_output(sized_inp, opt_sol, base_sol, peak_iters)
    sized_unserved_kwh = math.fsum(opt_sol.unserved_kw) * dt

    econ = _compute_booster_economics(
        bess_capacity_kwh=sized_cap_kwh,
        bess_power_kw=sized_dis_kw,
        avoided_grid_upgrade_kw=min_discharge_kw,
        horizon_operational_savings_eur=math.fsum(
            (base_sol.total_cost_eur, -opt_sol.total_cost_eur)
        ),
        horizon_hours=float(horizon) * dt,
        cfg=cfg,
    )

    return {
        "feasible": True,
        "infeasibility_reason": None,
        "min_bess_power_kw": sized_dis_kw,
        "min_bess_charge_power_kw": sized_ch_kw,
        "min_bess_capacity_kwh": sized_cap_kwh,
        "usable_bess_capacity_kwh": sized_cap_kwh * usable_frac,
        "c_rate_at_peak": sized_dis_kw / sized_cap_kwh if sized_cap_kwh > 0.0 else 0.0,
        "duration_hours": sized_cap_kwh / sized_dis_kw if sized_dis_kw > 0.0 else 0.0,
        "baseline_unserved_kwh": baseline_unserved_kwh,
        "sized_unserved_kwh": sized_unserved_kwh,
        "avoided_grid_upgrade_kw": min_discharge_kw,
        "binary_search_iterations": iters,
        "dispatch_verification": dispatch_report,
        "economics": econ,
    }


# ---------------------------------------------------------------------------
# 5. End-to-End Integrated AFIR Corridor Hub Analysis
# ---------------------------------------------------------------------------


def analyze_afir_ev_charging_hub(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run integrated AFIR compliance, EV session simulation, and BESS booster sizing.

    Supports either:
    - Session-driven demand (`dispensers` + `sessions` -> simulates unconstrained
      demand profile, grid-only constrained fulfillment, and booster-supported
      fulfillment), OR
    - Direct time-series demand (`charging_demand_kw`).
    """
    cfg = _require_mapping(params, "params")
    auto_size = _require_bool(cfg.get("auto_size_bess", True), "auto_size_bess")

    session_unconstrained: dict[str, Any] | None = None
    session_grid_only: dict[str, Any] | None = None
    session_with_booster: dict[str, Any] | None = None

    dispatch_cfg: dict[str, Any] = dict(cfg)
    has_sessions = cfg.get("dispensers") is not None and cfg.get("sessions") is not None
    if has_sessions:
        spot_raw = cfg.get("spot_price_eur_per_kwh")
        default_horizon = (
            len(spot_raw)
            if isinstance(spot_raw, Sequence) and not isinstance(spot_raw, (str, bytes))
            else None
        )
        horizon_steps = _require_int(
            cfg.get("horizon_steps", default_horizon), "horizon_steps", min_value=1
        )
        dt_hours = _require_finite_float(
            cfg.get("dt_hours", 0.25), "dt_hours", min_value=0.0, strict_min=True
        )
        dispatch_cfg["dt_hours"] = dt_hours
        base_session_cfg: dict[str, Any] = {
            "horizon_steps": horizon_steps,
            "dt_hours": dt_hours,
            "dispensers": cfg["dispensers"],
            "sessions": cfg["sessions"],
            "power_sharing_mode": cfg.get("power_sharing_mode", "fair"),
        }
        session_unconstrained = simulate_ev_charging_sessions(base_session_cfg)
        demand_kw: Sequence[float] = session_unconstrained["timeseries"][
            "delivered_power_kw"
        ]
    else:
        demand_kw = _require_float_series(
            cfg.get("charging_demand_kw"), "charging_demand_kw", min_value=0.0
        )

    dispatch_cfg["charging_demand_kw"] = list(demand_kw)

    bess_sizing: dict[str, Any] | None = None
    bess_dispatch: dict[str, Any] | None = None
    booster_power_kw = 0.0

    if auto_size:
        bess_sizing = size_bess_booster(dispatch_cfg)
        bess_dispatch = bess_sizing["dispatch_verification"]
        if bess_sizing["feasible"]:
            booster_power_kw = float(bess_sizing["min_bess_power_kw"])
    else:
        bess_dispatch = optimize_bess_booster_dispatch(dispatch_cfg)
        if cfg.get("bess_capacity_kwh", 0.0) > 0.0:
            booster_power_kw = float(
                cfg.get("bess_discharge_power_kw", cfg.get("bess_power_kw", 0.0))
            )

    if has_sessions and session_unconstrained is not None:
        horizon_steps = int(session_unconstrained["summary"]["horizon_steps"])
        dt_hours = float(session_unconstrained["summary"]["dt_hours"])
        if cfg.get("grid_import_cap_profile_kw") is not None:
            grid_caps = _require_float_series(
                cfg["grid_import_cap_profile_kw"],
                "grid_import_cap_profile_kw",
                expected_len=horizon_steps,
                min_value=0.0,
            )
        else:
            g_val = _require_finite_float(
                cfg.get("grid_import_cap_kw"), "grid_import_cap_kw", min_value=0.0
            )
            grid_caps = [g_val] * horizon_steps
        pv_list = (
            _require_float_series(
                cfg["pv_generation_kw"],
                "pv_generation_kw",
                expected_len=horizon_steps,
                min_value=0.0,
            )
            if cfg.get("pv_generation_kw") is not None
            else [0.0] * horizon_steps
        )
        grid_only_ceiling = [
            math.fsum((gc, pv)) for gc, pv in zip(grid_caps, pv_list, strict=True)
        ]
        session_grid_only = simulate_ev_charging_sessions(
            {
                "horizon_steps": horizon_steps,
                "dt_hours": dt_hours,
                "dispensers": cfg["dispensers"],
                "sessions": cfg["sessions"],
                "power_sharing_mode": cfg.get("power_sharing_mode", "fair"),
                "hub_power_ceiling_profile_kw": grid_only_ceiling,
            }
        )
        booster_ceiling = [
            math.fsum((gc, pv, booster_power_kw))
            for gc, pv in zip(grid_caps, pv_list, strict=True)
        ]
        session_with_booster = simulate_ev_charging_sessions(
            {
                "horizon_steps": horizon_steps,
                "dt_hours": dt_hours,
                "dispensers": cfg["dispensers"],
                "sessions": cfg["sessions"],
                "power_sharing_mode": cfg.get("power_sharing_mode", "fair"),
                "hub_power_ceiling_profile_kw": booster_ceiling,
            }
        )

    # Derive AFIR charger lists from explicit lists or dispenser specs
    afir_cfg: dict[str, Any] = {
        "corridor_tier": cfg.get("corridor_tier", "ten_t_core"),
        "milestone_year": cfg.get("milestone_year", 2030),
        "require_mcs": cfg.get("require_mcs", False),
    }
    if cfg.get("min_mcs_points") is not None:
        afir_cfg["min_mcs_points"] = cfg["min_mcs_points"]
    if cfg.get("evaluate_ldv") is not None:
        afir_cfg["evaluate_ldv"] = cfg["evaluate_ldv"]
    if cfg.get("evaluate_hdv") is not None:
        afir_cfg["evaluate_hdv"] = cfg["evaluate_hdv"]
    if cfg.get("evaluate_safe_parking") is not None:
        afir_cfg["evaluate_safe_parking"] = cfg["evaluate_safe_parking"]

    if (
        cfg.get("ldv_chargers_kw") is not None
        or cfg.get("hdv_chargers_kw") is not None
        or cfg.get("safe_parking_chargers_kw") is not None
    ):
        afir_cfg["ldv_chargers_kw"] = cfg.get("ldv_chargers_kw", ())
        afir_cfg["hdv_chargers_kw"] = cfg.get("hdv_chargers_kw", ())
        afir_cfg["safe_parking_chargers_kw"] = cfg.get("safe_parking_chargers_kw", ())
    elif cfg.get("dispensers") is not None:
        ldv_kw: list[float] = []
        hdv_kw: list[float] = []
        park_kw: list[float] = []
        raw_disp = cfg["dispensers"]
        if isinstance(raw_disp, Sequence) and not isinstance(raw_disp, (str, bytes)):
            for idx, item in enumerate(raw_disp):
                d_map = _require_mapping(item, f"dispensers[{idx}]")
                d_type = d_map.get("dispenser_type", "ldv_fast")
                r_kw = _require_finite_float(
                    d_map.get("rated_kw"),
                    f"dispensers[{idx}].rated_kw",
                    min_value=0.0,
                    strict_min=True,
                )
                if d_type == "ldv_fast":
                    ldv_kw.append(r_kw)
                elif d_type in ("hdv_ccs", "hdv_mcs"):
                    hdv_kw.append(r_kw)
                elif d_type == "overnight_hdv":
                    park_kw.append(r_kw)
        afir_cfg["ldv_chargers_kw"] = ldv_kw
        afir_cfg["hdv_chargers_kw"] = hdv_kw
        afir_cfg["safe_parking_chargers_kw"] = park_kw

    if cfg.get("grid_import_cap_profile_kw") is not None:
        caps_tmp = _require_float_series(
            cfg["grid_import_cap_profile_kw"],
            "grid_import_cap_profile_kw",
            min_value=0.0,
        )
        afir_cfg["grid_import_cap_kw"] = min(caps_tmp)
    else:
        afir_cfg["grid_import_cap_kw"] = cfg["grid_import_cap_kw"]

    afir_without_booster = evaluate_afir_compliance({**afir_cfg, "bess_power_kw": 0.0})
    afir_with_booster = evaluate_afir_compliance(
        {**afir_cfg, "bess_power_kw": booster_power_kw}
    )

    return {
        "afir_compliance_without_booster": afir_without_booster,
        "afir_compliance_with_booster": afir_with_booster,
        "session_simulation": {
            "unconstrained": session_unconstrained,
            "grid_only": session_grid_only,
            "with_booster": session_with_booster,
        },
        "bess_sizing": bess_sizing,
        "bess_dispatch": bess_dispatch,
    }
