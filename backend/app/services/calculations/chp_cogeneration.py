"""EU EED (2023/1791) High-Efficiency CHP Cogeneration & Spark-Spread Dispatch Engine.

Pure stdlib-only calculation module (no DB access, no ORM, no I/O, no third-party
dependencies). All public entry points accept and return plain ``dict[str, Any]``
structures with strict input validation, ``math.fsum`` summation, and magnitude-scaled
``math.isclose`` First-Law and cost reconciliation.

Capabilities:
    1. CHP Operating Polytope & Part-Load Physics (``evaluate_chp_operating_point``):
       - ``"back_pressure"``: coupled power-to-heat ratio ``Cb = P_rated / Q_rated``
         with part-load electrical and thermal efficiency curves across
         ``[min_load_fraction, 1.0]`` and exact First-Law energy balance
         ``P_elec + Q_useful + Q_dump + Q_loss == Q_fuel``.
       - ``"extraction_condensing"``: 2D convex PQ operating polytope bounded by
         ``p_cond_max_kw``, ``p_cond_min_kw``, ``q_heat_max_kw``, power-loss slope
         ``beta = -dP/dQ_th > 0``, and back-pressure line ``P >= Cb * Q_th``.
    2. EU EED 2023/1791 (Directive 2012/27/EU Annex III & Commission Delegated
       Regulation (EU) 2015/2402) Primary Energy Savings
       (``compute_eed_primary_energy_savings``):
       - Exact Annex III PES formula with optional EU 2015/2402 ambient temperature
         and avoided grid-loss corrections on ``ref_e_eta``.
       - High-efficiency cogeneration qualification (``>= 10.0%`` for ``>= 1 MWe``,
         ``> 0.0%`` for ``< 1 MWe`` small-scale and ``< 50 kWe`` micro-CHP).
       - Separate-production reference fuel, primary energy saved, and CO2 reduction.
    3. Multi-Step CHP Dispatch & System Evaluation (``simulate_chp_dispatch``,
       ``evaluate_chp_system``):
       - ``"heat_led"``, ``"power_led"``, and ``"spark_spread"`` (economic dispatch
         with exact clean spark spread, avoided auxiliary boiler heat value,
         optional heat dump cooler, 2-state DP startup-cost commitment, and exact
         2D PQ polytope optimization for extraction-condensing units).
       - Exact multi-step First-Law fuel/energy and cost conservation across 24h,
         8,760h, and 35,040 15-min steps.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants & EU 2015/2402 harmonised efficiency reference values
# ---------------------------------------------------------------------------

_VALID_CHP_TYPES: frozenset[str] = frozenset({"back_pressure", "extraction_condensing"})
_VALID_DISPATCH_MODES: frozenset[str] = frozenset(
    {"heat_led", "power_led", "spark_spread"}
)

# EU 2015/2402 Annex I & II harmonised reference efficiencies (2016+ plants, LHV)
_EU_2015_2402_REF_EFFICIENCIES: dict[str, tuple[float, float]] = {
    "natural_gas": (0.530, 0.900),
    "biogas": (0.420, 0.700),
    "biomass_solid": (0.370, 0.860),
    "hydrogen": (0.530, 0.900),
    "hard_coal": (0.442, 0.880),
    "light_fuel_oil": (0.442, 0.890),
}

_ISO_AMBIENT_TEMP_C: float = 15.0
_EU_2015_2402_TEMP_CORRECTION_PER_C: float = 0.001  # 0.1 percentage points per deg C

_LARGE_SCALE_CHP_THRESHOLD_KW: float = 1000.0  # >= 1 MWe -> PES >= 10.0%
_MICRO_CHP_THRESHOLD_KW: float = 50.0  # < 50 kWe -> micro-CHP
_LARGE_SCALE_PES_THRESHOLD_PCT: float = 10.0

_DEFAULT_ETA_E_RATED: float = 0.38
_DEFAULT_ETA_TH_RATED: float = 0.47
_DEFAULT_ETA_COND_ELEC: float = 0.42
_DEFAULT_MIN_LOAD_FRACTION: float = 0.40
_DEFAULT_BETA: float = 0.15
_DEFAULT_CB: float = 0.50

_DEFAULT_PART_LOAD_E_SLOPE: float = 0.08
_DEFAULT_PART_LOAD_E_QUAD: float = 0.12
_DEFAULT_PART_LOAD_TH_SLOPE: float = 0.02
_DEFAULT_PART_LOAD_TH_QUAD: float = 0.05

_DEFAULT_ETA_BOILER: float = 0.90
_DEFAULT_FUEL_PRICE_EUR_PER_KWH: float = 0.04
_DEFAULT_FUEL_EF_KG_PER_KWH: float = 0.202  # Natural gas LHV (IPCC / EU ETS)
_DEFAULT_GRID_EF_KG_PER_KWH: float = 0.389  # NL grid emission factor (kg CO2/kWh)

_REL_TOL: float = 1e-9
_ABS_TOL_FLOOR: float = 1e-12
_BOUNDARY_REL_TOL: float = 1e-11
_BOUNDARY_ABS_TOL: float = 1e-12


# ---------------------------------------------------------------------------
# Numeric comparison & strict input validation helpers
# ---------------------------------------------------------------------------


def _is_close(a: float, b: float, *, scale: float | None = None) -> bool:
    """Magnitude-scaled floating-point equality check."""
    ref = max(abs(a), abs(b)) if scale is None else abs(scale)
    return math.isclose(
        a,
        b,
        rel_tol=_REL_TOL,
        abs_tol=max(_ABS_TOL_FLOOR, _REL_TOL * ref),
    )


def _boundary_tol(scale: float) -> float:
    """Tight tolerance for polytope inequality boundaries."""
    return max(_BOUNDARY_ABS_TOL, _BOUNDARY_REL_TOL * max(abs(scale), 1.0))


def _validate_mapping(value: Any, name: str) -> Mapping[str, Any]:
    """Ensure ``value`` is a mapping."""
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a dict/mapping, got {type(value).__name__}")
    return value


def _validate_bool(value: Any, name: str) -> bool:
    """Validate strict boolean input (never coerces int/str)."""
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool, got {type(value).__name__}")
    return value


def _validate_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    """Validate a finite numeric scalar, rejecting bool, NaN, and +/-Inf."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(
            f"{name} must be a finite real number, got {type(value).__name__}"
        )
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite (got {fval})")
    if min_value is not None:
        if strict_min:
            if fval <= min_value:
                raise ValueError(f"{name} must be > {min_value}, got {fval}")
        elif fval < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {fval}")
    if max_value is not None:
        if strict_max:
            if fval >= max_value:
                raise ValueError(f"{name} must be < {max_value}, got {fval}")
        elif fval > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {fval}")
    return fval


def _validate_float_series(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    expected_length: int | None = None,
) -> list[float]:
    """Validate a non-empty sequence of finite floats."""
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise ValueError(
            f"{name} must be a sequence of numbers, got {type(value).__name__}"
        )
    length = len(value)
    if length == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and length != expected_length:
        raise ValueError(
            f"{name} length ({length}) does not match expected length ({expected_length})"
        )
    out: list[float] = []
    for idx, item in enumerate(value):
        out.append(
            _validate_finite_float(
                item,
                f"{name}[{idx}]",
                min_value=min_value,
                max_value=max_value,
            )
        )
    return out


def _validate_series_or_scalar(
    value: Any,
    name: str,
    *,
    length: int,
    min_value: float | None = None,
    max_value: float | None = None,
) -> list[float]:
    """Accept either a scalar float (broadcast to ``length``) or a matching series."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a finite number or sequence, not bool")
    if isinstance(value, (int, float)):
        scalar = _validate_finite_float(
            value,
            name,
            min_value=min_value,
            max_value=max_value,
        )
        return [scalar] * length
    return _validate_float_series(
        value,
        name,
        min_value=min_value,
        max_value=max_value,
        expected_length=length,
    )


def _validate_choice(value: Any, name: str, allowed: frozenset[str]) -> str:
    """Validate that ``value`` is a string in ``allowed``."""
    if not isinstance(value, str) or value not in allowed:
        options = ", ".join(sorted(allowed))
        raise ValueError(f"{name} must be one of {{{options}}}, got {value!r}")
    return value


# ---------------------------------------------------------------------------
# Internal CHP specification & thermodynamic model helpers
# ---------------------------------------------------------------------------


def _part_load_multiplier(load_fraction: float, slope: float, quad: float) -> float:
    """Polynomial part-load efficiency multiplier normalized so f(1.0) == 1.0."""
    delta = 1.0 - load_fraction
    return 1.0 - slope * delta - quad * delta * delta


def _parse_back_pressure_spec(params: Mapping[str, Any]) -> dict[str, float]:
    """Validate and normalize parameters for a back-pressure CHP unit."""
    p_rated_kw = _validate_finite_float(
        params.get("p_rated_kw", 1000.0),
        "p_rated_kw",
        min_value=0.0,
        strict_min=True,
    )
    eta_e_rated = _validate_finite_float(
        params.get("eta_e_rated", _DEFAULT_ETA_E_RATED),
        "eta_e_rated",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )

    has_q_rated = "q_rated_kw" in params and params["q_rated_kw"] is not None
    has_eta_th = "eta_th_rated" in params and params["eta_th_rated"] is not None
    has_cb = "cb" in params and params["cb"] is not None

    if has_eta_th:
        eta_th_rated = _validate_finite_float(
            params["eta_th_rated"],
            "eta_th_rated",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
            strict_max=True,
        )
    elif has_q_rated:
        q_rated_in = _validate_finite_float(
            params["q_rated_kw"],
            "q_rated_kw",
            min_value=0.0,
            strict_min=True,
        )
        eta_th_rated = eta_e_rated * (q_rated_in / p_rated_kw)
    elif has_cb:
        cb_in = _validate_finite_float(
            params["cb"],
            "cb",
            min_value=0.0,
            strict_min=True,
        )
        eta_th_rated = eta_e_rated / cb_in
    else:
        eta_th_rated = _DEFAULT_ETA_TH_RATED

    if eta_th_rated <= 0.0 or eta_th_rated >= 1.0:
        raise ValueError(
            f"Derived or supplied eta_th_rated must be in (0, 1), got {eta_th_rated}"
        )
    if eta_e_rated + eta_th_rated > 1.0 + _BOUNDARY_ABS_TOL:
        raise ValueError(
            f"First-Law violation: eta_e_rated ({eta_e_rated}) + "
            f"eta_th_rated ({eta_th_rated}) = {eta_e_rated + eta_th_rated} > 1.0"
        )

    q_rated_kw = p_rated_kw * (eta_th_rated / eta_e_rated)
    cb = p_rated_kw / q_rated_kw

    if has_q_rated:
        q_rated_in = _validate_finite_float(
            params["q_rated_kw"],
            "q_rated_kw",
            min_value=0.0,
            strict_min=True,
        )
        if not _is_close(q_rated_in, q_rated_kw, scale=q_rated_kw):
            raise ValueError(
                f"Inconsistent q_rated_kw ({q_rated_in}) vs "
                f"p_rated_kw * eta_th_rated / eta_e_rated ({q_rated_kw})"
            )

    if has_cb:
        cb_in = _validate_finite_float(
            params["cb"],
            "cb",
            min_value=0.0,
            strict_min=True,
        )
        if not _is_close(cb_in, cb, scale=cb):
            raise ValueError(
                f"Inconsistent cb ({cb_in}) vs eta_e_rated / eta_th_rated ({cb})"
            )

    min_load_fraction = _validate_finite_float(
        params.get("min_load_fraction", _DEFAULT_MIN_LOAD_FRACTION),
        "min_load_fraction",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )

    e_slope = _validate_finite_float(
        params.get("part_load_e_slope", _DEFAULT_PART_LOAD_E_SLOPE),
        "part_load_e_slope",
    )
    e_quad = _validate_finite_float(
        params.get("part_load_e_quad", _DEFAULT_PART_LOAD_E_QUAD),
        "part_load_e_quad",
    )
    th_slope = _validate_finite_float(
        params.get("part_load_th_slope", _DEFAULT_PART_LOAD_TH_SLOPE),
        "part_load_th_slope",
    )
    th_quad = _validate_finite_float(
        params.get("part_load_th_quad", _DEFAULT_PART_LOAD_TH_QUAD),
        "part_load_th_quad",
    )

    # Validate part-load efficiency curves across [min_load_fraction, 1.0]
    for sample_idx in range(11):
        load_sample = min_load_fraction + (1.0 - min_load_fraction) * (
            sample_idx / 10.0
        )
        eta_e_s = eta_e_rated * _part_load_multiplier(load_sample, e_slope, e_quad)
        eta_th_s = eta_th_rated * _part_load_multiplier(load_sample, th_slope, th_quad)
        if eta_e_s <= 0.0 or eta_th_s <= 0.0:
            raise ValueError(
                f"Part-load efficiency becomes non-positive at load={load_sample:.3f} "
                f"(eta_e={eta_e_s}, eta_th={eta_th_s})"
            )
        if eta_e_s + eta_th_s > 1.0 + _BOUNDARY_ABS_TOL:
            raise ValueError(
                f"First-Law violation at part-load={load_sample:.3f}: "
                f"eta_e ({eta_e_s}) + eta_th ({eta_th_s}) > 1.0"
            )

    # Verify thermal output Q_th(L) is strictly increasing on [min_load_fraction, 1.0]
    prev_q = -1.0
    for sample_idx in range(21):
        load_sample = min_load_fraction + (1.0 - min_load_fraction) * (
            sample_idx / 20.0
        )
        eta_e_s = eta_e_rated * _part_load_multiplier(load_sample, e_slope, e_quad)
        eta_th_s = eta_th_rated * _part_load_multiplier(load_sample, th_slope, th_quad)
        q_s = (load_sample * p_rated_kw / eta_e_s) * eta_th_s
        if sample_idx > 0 and q_s <= prev_q:
            raise ValueError(
                "Part-load curves produce non-monotonic thermal output across "
                "[min_load_fraction, 1.0]"
            )
        prev_q = q_s

    return {
        "p_rated_kw": p_rated_kw,
        "q_rated_kw": q_rated_kw,
        "cb": cb,
        "eta_e_rated": eta_e_rated,
        "eta_th_rated": eta_th_rated,
        "min_load_fraction": min_load_fraction,
        "part_load_e_slope": e_slope,
        "part_load_e_quad": e_quad,
        "part_load_th_slope": th_slope,
        "part_load_th_quad": th_quad,
    }


def _bp_eval_load(
    spec: Mapping[str, float],
    load_fraction: float,
) -> tuple[float, float, float, float, float]:
    """Return (p_elec_kw, q_th_gen_kw, q_fuel_kw, eta_e, eta_th) for back-pressure load."""
    if load_fraction <= 0.0:
        return (0.0, 0.0, 0.0, 0.0, 0.0)
    eta_e = spec["eta_e_rated"] * _part_load_multiplier(
        load_fraction, spec["part_load_e_slope"], spec["part_load_e_quad"]
    )
    eta_th = spec["eta_th_rated"] * _part_load_multiplier(
        load_fraction, spec["part_load_th_slope"], spec["part_load_th_quad"]
    )
    p_elec_kw = load_fraction * spec["p_rated_kw"]
    q_fuel_kw = p_elec_kw / eta_e
    q_th_gen_kw = q_fuel_kw * eta_th
    return (p_elec_kw, q_th_gen_kw, q_fuel_kw, eta_e, eta_th)


def _bp_solve_load_for_heat(spec: Mapping[str, float], target_q_kw: float) -> float:
    """Solve Q_th_gen(L) == target_q_kw on [min_load_fraction, 1.0] via bisection."""
    lo = spec["min_load_fraction"]
    hi = 1.0
    _, q_lo, _, _, _ = _bp_eval_load(spec, lo)
    _, q_hi, _, _, _ = _bp_eval_load(spec, hi)
    if target_q_kw <= q_lo:
        return lo
    if target_q_kw >= q_hi:
        return hi
    for _ in range(64):
        mid = 0.5 * (lo + hi)
        _, q_mid, _, _, _ = _bp_eval_load(spec, mid)
        if q_mid < target_q_kw:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _ec_polytope_vertices(
    p_cond_max_kw: float,
    p_cond_min_kw: float,
    q_heat_max_kw: float,
    beta: float,
    cb: float,
) -> list[tuple[float, float]]:
    """Compute ordered (q_heat_kw, p_elec_kw) vertices of the 2D convex PQ polytope."""
    q_bp_max = p_cond_max_kw / (cb + beta)
    q_bp_min = p_cond_min_kw / (cb + beta)

    vertices: list[tuple[float, float]] = [
        (0.0, p_cond_min_kw),
        (0.0, p_cond_max_kw),
    ]
    if q_heat_max_kw >= q_bp_max - _boundary_tol(q_bp_max):
        vertices.append((q_bp_max, cb * q_bp_max))
        if p_cond_min_kw > 0.0:
            vertices.append((q_bp_min, cb * q_bp_min))
    elif q_heat_max_kw > q_bp_min + _boundary_tol(q_bp_max):
        vertices.append((q_heat_max_kw, p_cond_max_kw - beta * q_heat_max_kw))
        vertices.append((q_heat_max_kw, cb * q_heat_max_kw))
        if p_cond_min_kw > 0.0:
            vertices.append((q_bp_min, cb * q_bp_min))
    else:
        vertices.append((q_heat_max_kw, p_cond_max_kw - beta * q_heat_max_kw))
        vertices.append((q_heat_max_kw, p_cond_min_kw - beta * q_heat_max_kw))

    # Deduplicate near-identical vertices
    deduped: list[tuple[float, float]] = []
    scale = max(p_cond_max_kw, q_heat_max_kw, 1.0)
    for q_v, p_v in vertices:
        if not any(
            _is_close(q_v, q_prev, scale=scale) and _is_close(p_v, p_prev, scale=scale)
            for q_prev, p_prev in deduped
        ):
            deduped.append((q_v, p_v))
    return deduped


def _parse_extraction_condensing_spec(params: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize parameters for an extraction-condensing CHP unit."""
    if "p_cond_max_kw" in params and params["p_cond_max_kw"] is not None:
        p_cond_max_kw = _validate_finite_float(
            params["p_cond_max_kw"],
            "p_cond_max_kw",
            min_value=0.0,
            strict_min=True,
        )
    elif "p_rated_kw" in params and params["p_rated_kw"] is not None:
        p_cond_max_kw = _validate_finite_float(
            params["p_rated_kw"],
            "p_rated_kw",
            min_value=0.0,
            strict_min=True,
        )
    else:
        p_cond_max_kw = 1000.0

    if "p_cond_min_kw" in params and params["p_cond_min_kw"] is not None:
        p_cond_min_kw = _validate_finite_float(
            params["p_cond_min_kw"],
            "p_cond_min_kw",
            min_value=0.0,
            max_value=p_cond_max_kw,
        )
        min_load_fraction = p_cond_min_kw / p_cond_max_kw
        if "min_load_fraction" in params and params["min_load_fraction"] is not None:
            mlf_in = _validate_finite_float(
                params["min_load_fraction"],
                "min_load_fraction",
                min_value=0.0,
                max_value=1.0,
                strict_min=True,
            )
            if not _is_close(mlf_in, min_load_fraction, scale=1.0):
                raise ValueError(
                    f"Inconsistent min_load_fraction ({mlf_in}) vs "
                    f"p_cond_min_kw / p_cond_max_kw ({min_load_fraction})"
                )
    else:
        min_load_fraction = _validate_finite_float(
            params.get("min_load_fraction", _DEFAULT_MIN_LOAD_FRACTION),
            "min_load_fraction",
            min_value=0.0,
            max_value=1.0,
            strict_min=True,
        )
        p_cond_min_kw = min_load_fraction * p_cond_max_kw

    if p_cond_min_kw <= 0.0:
        raise ValueError(
            f"p_cond_min_kw must be > 0.0 for extraction_condensing, got {p_cond_min_kw}"
        )

    beta_raw = params.get("beta", params.get("power_loss_slope", _DEFAULT_BETA))
    beta = _validate_finite_float(
        beta_raw,
        "beta",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )

    cb_raw = params.get("cb", params.get("back_pressure_ratio", _DEFAULT_CB))
    cb = _validate_finite_float(
        cb_raw,
        "cb",
        min_value=0.0,
        strict_min=True,
    )

    q_bp_max = p_cond_max_kw / (cb + beta)
    if "q_heat_max_kw" in params and params["q_heat_max_kw"] is not None:
        q_heat_max_kw = _validate_finite_float(
            params["q_heat_max_kw"],
            "q_heat_max_kw",
            min_value=0.0,
            strict_min=True,
        )
    else:
        q_heat_max_kw = q_bp_max

    eta_cond_raw = params.get(
        "eta_cond_elec", params.get("eta_e_rated", _DEFAULT_ETA_COND_ELEC)
    )
    eta_cond_elec = _validate_finite_float(
        eta_cond_raw,
        "eta_cond_elec",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
        strict_max=True,
    )

    e_slope = _validate_finite_float(
        params.get("part_load_e_slope", _DEFAULT_PART_LOAD_E_SLOPE),
        "part_load_e_slope",
    )
    e_quad = _validate_finite_float(
        params.get("part_load_e_quad", _DEFAULT_PART_LOAD_E_QUAD),
        "part_load_e_quad",
    )

    vertices = _ec_polytope_vertices(
        p_cond_max_kw=p_cond_max_kw,
        p_cond_min_kw=p_cond_min_kw,
        q_heat_max_kw=q_heat_max_kw,
        beta=beta,
        cb=cb,
    )

    # Validate part-load condensing efficiency and First Law across all vertices
    for sample_idx in range(11):
        load_sample = min_load_fraction + (1.0 - min_load_fraction) * (
            sample_idx / 10.0
        )
        eta_c_s = eta_cond_elec * _part_load_multiplier(load_sample, e_slope, e_quad)
        if eta_c_s <= 0.0 or eta_c_s >= 1.0:
            raise ValueError(
                f"Condensing efficiency out of (0, 1) at load={load_sample:.3f}: {eta_c_s}"
            )

    for q_v, p_v in vertices:
        p_eq = p_v + beta * q_v
        load_v = p_eq / p_cond_max_kw
        eta_c_v = eta_cond_elec * _part_load_multiplier(load_v, e_slope, e_quad)
        q_fuel_v = p_eq / eta_c_v
        eta_overall_v = (p_v + q_v) / q_fuel_v
        if eta_overall_v > 1.0 + _BOUNDARY_ABS_TOL:
            raise ValueError(
                f"First-Law violation on extraction-condensing polytope vertex "
                f"(Q={q_v:.3f} kW, P={p_v:.3f} kW): overall efficiency "
                f"{eta_overall_v:.6f} > 1.0"
            )

    return {
        "p_rated_kw": p_cond_max_kw,
        "p_cond_max_kw": p_cond_max_kw,
        "p_cond_min_kw": p_cond_min_kw,
        "q_heat_max_kw": q_heat_max_kw,
        "q_bp_max_kw": q_bp_max,
        "q_bp_min_kw": p_cond_min_kw / (cb + beta),
        "q_effective_max_kw": min(q_heat_max_kw, q_bp_max),
        "beta": beta,
        "cb": cb,
        "eta_cond_elec": eta_cond_elec,
        "min_load_fraction": min_load_fraction,
        "part_load_e_slope": e_slope,
        "part_load_e_quad": e_quad,
        "vertices": vertices,
    }


def _ec_eval_point(
    spec: Mapping[str, Any],
    p_elec_kw: float,
    q_heat_kw: float,
) -> tuple[bool, list[str], float, float, float, float, float, float]:
    """Evaluate extraction-condensing feasibility and thermodynamics at (p_elec, q_heat).

    Returns:
        (feasible, violations, load_fraction, q_fuel_kw, eta_elec,
         eta_thermal, eta_overall, q_loss_kw)
    """
    p_cond_max = float(spec["p_cond_max_kw"])
    p_cond_min = float(spec["p_cond_min_kw"])
    q_heat_max = float(spec["q_heat_max_kw"])
    beta = float(spec["beta"])
    cb = float(spec["cb"])
    eta_cond_elec = float(spec["eta_cond_elec"])
    min_load = float(spec["min_load_fraction"])
    e_slope = float(spec["part_load_e_slope"])
    e_quad = float(spec["part_load_e_quad"])

    if _is_close(p_elec_kw, 0.0, scale=p_cond_max) and _is_close(
        q_heat_kw, 0.0, scale=q_heat_max
    ):
        return (True, [], 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    tol_p = _boundary_tol(p_cond_max)
    tol_q = _boundary_tol(q_heat_max)

    p_eq = p_elec_kw + beta * q_heat_kw
    violations: list[str] = []

    if q_heat_kw > q_heat_max + tol_q:
        violations.append(
            f"q_heat_kw ({q_heat_kw:.6f}) exceeds q_heat_max_kw ({q_heat_max:.6f})"
        )
    if p_elec_kw < cb * q_heat_kw - tol_p:
        violations.append(
            f"p_elec_kw ({p_elec_kw:.6f}) violates back-pressure line "
            f"cb * q_heat_kw ({cb * q_heat_kw:.6f})"
        )
    if p_eq > p_cond_max + tol_p:
        violations.append(
            f"p_elec + beta * q_heat ({p_eq:.6f}) exceeds max fuel input "
            f"p_cond_max_kw ({p_cond_max:.6f})"
        )
    if p_eq < p_cond_min - tol_p:
        violations.append(
            f"p_elec + beta * q_heat ({p_eq:.6f}) below min condensing load "
            f"p_cond_min_kw ({p_cond_min:.6f})"
        )

    load_fraction = p_eq / p_cond_max
    load_clamped = min(1.0, max(min_load, load_fraction))
    eta_cond = eta_cond_elec * _part_load_multiplier(load_clamped, e_slope, e_quad)
    q_fuel_kw = p_eq / eta_cond if p_eq > 0.0 else 0.0

    if q_fuel_kw > 0.0:
        eta_elec = p_elec_kw / q_fuel_kw
        eta_thermal = q_heat_kw / q_fuel_kw
        eta_overall = (p_elec_kw + q_heat_kw) / q_fuel_kw
        q_loss_kw = q_fuel_kw - p_elec_kw - q_heat_kw
    else:
        eta_elec = 0.0
        eta_thermal = 0.0
        eta_overall = 0.0
        q_loss_kw = 0.0

    feasible = len(violations) == 0
    return (
        feasible,
        violations,
        load_fraction,
        q_fuel_kw,
        eta_elec,
        eta_thermal,
        eta_overall,
        q_loss_kw,
    )


# ---------------------------------------------------------------------------
# Public API 1: CHP Operating Polytope & Part-Load Physics
# ---------------------------------------------------------------------------


def evaluate_chp_operating_point(params: dict[str, Any]) -> dict[str, Any]:
    """Evaluate CHP operating-point thermodynamics and PQ polytope feasibility.

    Args:
        params: Input configuration and target operating point.
            Common keys:
                - ``chp_type``: ``"back_pressure"`` (default) or
                  ``"extraction_condensing"``.
                - ``allow_heat_dump``: bool (default ``False``).
                - ``part_load_e_slope``, ``part_load_e_quad``: electrical part-load
                  efficiency drop coefficients.
            Back-pressure keys:
                - ``p_rated_kw`` (kW_e, default 1000.0), ``eta_e_rated`` (default 0.38),
                  ``eta_th_rated`` (default 0.47) or ``q_rated_kw`` / ``cb``,
                  ``min_load_fraction`` (default 0.40), ``part_load_th_slope``,
                  ``part_load_th_quad``.
                - Target: ``load_fraction``, ``p_elec_kw``, and/or ``q_heat_kw``.
            Extraction-condensing keys:
                - ``p_cond_max_kw`` (or ``p_rated_kw``), ``p_cond_min_kw`` (or
                  ``min_load_fraction``), ``q_heat_max_kw``, ``beta`` (power-loss
                  slope ``-dP/dQ_th > 0``), ``cb`` (back-pressure slope ``P/Q_th``),
                  ``eta_cond_elec`` (or ``eta_e_rated``).
                - Target: ``(p_elec_kw, q_heat_kw)`` or ``load_fraction``.

    Returns:
        Dictionary with ``feasible``, ``violations``, ``is_on``, ``load_fraction``,
        ``p_elec_kw``, ``q_useful_kw``, ``q_dump_kw``, ``q_loss_kw``, ``q_fuel_kw``,
        ``eta_elec``, ``eta_thermal``, ``eta_overall``, ``first_law_reconciled``,
        and topology metadata.
    """
    cfg = _validate_mapping(params, "params")
    chp_type = _validate_choice(
        cfg.get("chp_type", "back_pressure"), "chp_type", _VALID_CHP_TYPES
    )
    allow_heat_dump = _validate_bool(
        cfg.get("allow_heat_dump", False), "allow_heat_dump"
    )

    if chp_type == "back_pressure":
        return _evaluate_back_pressure_point(cfg, allow_heat_dump)
    return _evaluate_extraction_condensing_point(cfg)


def _evaluate_back_pressure_point(
    cfg: Mapping[str, Any],
    allow_heat_dump: bool,
) -> dict[str, Any]:
    """Evaluate a back-pressure CHP unit at the requested load or (P, Q) point."""
    spec = _parse_back_pressure_spec(cfg)
    p_rated = spec["p_rated_kw"]
    q_rated = spec["q_rated_kw"]
    min_load = spec["min_load_fraction"]
    cb = spec["cb"]

    has_load = "load_fraction" in cfg and cfg["load_fraction"] is not None
    has_p = "p_elec_kw" in cfg and cfg["p_elec_kw"] is not None
    has_q = "q_heat_kw" in cfg and cfg["q_heat_kw"] is not None

    load_in = (
        _validate_finite_float(cfg["load_fraction"], "load_fraction", min_value=0.0)
        if has_load
        else None
    )
    p_in = (
        _validate_finite_float(cfg["p_elec_kw"], "p_elec_kw", min_value=0.0)
        if has_p
        else None
    )
    q_in = (
        _validate_finite_float(cfg["q_heat_kw"], "q_heat_kw", min_value=0.0)
        if has_q
        else None
    )

    if load_in is not None and p_in is not None:
        if not _is_close(load_in * p_rated, p_in, scale=p_rated):
            raise ValueError(
                f"Conflicting load_fraction ({load_in}) and p_elec_kw ({p_in})"
            )

    violations: list[str] = []
    tol_l = _boundary_tol(1.0)
    tol_q = _boundary_tol(q_rated)

    _, q_min_gen, _, _, _ = _bp_eval_load(spec, min_load)
    _, q_max_gen, _, _, _ = _bp_eval_load(spec, 1.0)

    # Determine target load fraction
    if load_in is not None:
        target_load = load_in
    elif p_in is not None:
        target_load = p_in / p_rated
    elif q_in is not None:
        if _is_close(q_in, 0.0, scale=q_rated):
            target_load = 0.0
        elif q_in > q_max_gen + tol_q:
            target_load = q_in / q_max_gen
            violations.append(
                f"q_heat_kw ({q_in:.6f}) exceeds rated thermal output ({q_max_gen:.6f})"
            )
        elif q_in < q_min_gen - tol_q:
            if allow_heat_dump:
                target_load = min_load
            else:
                target_load = min_load * (q_in / q_min_gen)
                violations.append(
                    f"q_heat_kw ({q_in:.6f}) below minimum-load thermal output "
                    f"({q_min_gen:.6f}) without heat dump"
                )
        else:
            target_load = _bp_solve_load_for_heat(spec, q_in)
    else:
        target_load = 1.0

    # Handle OFF state
    if _is_close(target_load, 0.0, scale=1.0) and (
        q_in is None or _is_close(q_in, 0.0, scale=q_rated)
    ):
        return {
            "chp_type": "back_pressure",
            "feasible": True,
            "violations": [],
            "is_on": False,
            "load_fraction": 0.0,
            "p_rated_kw": p_rated,
            "q_rated_kw": q_rated,
            "cb": cb,
            "p_elec_kw": 0.0,
            "q_useful_kw": 0.0,
            "q_dump_kw": 0.0,
            "q_loss_kw": 0.0,
            "q_fuel_kw": 0.0,
            "eta_elec": 0.0,
            "eta_thermal": 0.0,
            "eta_thermal_gross": 0.0,
            "eta_overall": 0.0,
            "first_law_reconciled": True,
            "energy_balance_residual_kw": 0.0,
        }

    # Check load bounds
    if target_load < min_load - tol_l:
        violations.append(
            f"load_fraction ({target_load:.6f}) below min_load_fraction ({min_load:.6f})"
        )
    if target_load > 1.0 + tol_l:
        violations.append(f"load_fraction ({target_load:.6f}) exceeds 1.0")

    load_for_eta = min(1.0, max(min_load, target_load))
    eta_e = spec["eta_e_rated"] * _part_load_multiplier(
        load_for_eta, spec["part_load_e_slope"], spec["part_load_e_quad"]
    )
    eta_th_gross = spec["eta_th_rated"] * _part_load_multiplier(
        load_for_eta, spec["part_load_th_slope"], spec["part_load_th_quad"]
    )
    p_elec_kw = target_load * p_rated
    q_fuel_kw = p_elec_kw / eta_e if p_elec_kw > 0.0 else 0.0
    q_th_gen_kw = q_fuel_kw * eta_th_gross

    # Reconcile heat output vs optional q_heat_kw request
    if q_in is not None:
        if q_in > q_th_gen_kw + tol_q:
            violations.append(
                f"q_heat_kw ({q_in:.6f}) exceeds coupled back-pressure heat "
                f"({q_th_gen_kw:.6f})"
            )
            q_useful_kw = q_th_gen_kw
            q_dump_kw = 0.0
        elif q_in < q_th_gen_kw - tol_q:
            if allow_heat_dump:
                q_useful_kw = q_in
                q_dump_kw = q_th_gen_kw - q_in
            else:
                violations.append(
                    f"q_heat_kw ({q_in:.6f}) below coupled back-pressure heat "
                    f"({q_th_gen_kw:.6f}) without allow_heat_dump=True"
                )
                q_useful_kw = q_in
                q_dump_kw = q_th_gen_kw - q_in
        else:
            q_useful_kw = q_th_gen_kw
            q_dump_kw = 0.0
    else:
        q_useful_kw = q_th_gen_kw
        q_dump_kw = 0.0

    q_loss_kw = q_fuel_kw - math.fsum([p_elec_kw, q_useful_kw, q_dump_kw])
    eta_thermal = q_useful_kw / q_fuel_kw if q_fuel_kw > 0.0 else 0.0
    eta_overall = (p_elec_kw + q_useful_kw) / q_fuel_kw if q_fuel_kw > 0.0 else 0.0
    total_out = math.fsum([p_elec_kw, q_useful_kw, q_dump_kw, q_loss_kw])
    residual = total_out - q_fuel_kw
    first_law_ok = _is_close(total_out, q_fuel_kw, scale=q_fuel_kw)

    return {
        "chp_type": "back_pressure",
        "feasible": len(violations) == 0,
        "violations": violations,
        "is_on": True,
        "load_fraction": target_load,
        "p_rated_kw": p_rated,
        "q_rated_kw": q_rated,
        "cb": cb,
        "p_elec_kw": p_elec_kw,
        "q_useful_kw": q_useful_kw,
        "q_dump_kw": q_dump_kw,
        "q_loss_kw": q_loss_kw,
        "q_fuel_kw": q_fuel_kw,
        "eta_elec": eta_e,
        "eta_thermal": eta_thermal,
        "eta_thermal_gross": eta_th_gross,
        "eta_overall": eta_overall,
        "first_law_reconciled": first_law_ok,
        "energy_balance_residual_kw": residual,
    }


def _evaluate_extraction_condensing_point(cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate an extraction-condensing CHP unit against its 2D convex PQ polytope."""
    spec = _parse_extraction_condensing_spec(cfg)
    p_cond_max = float(spec["p_cond_max_kw"])
    p_cond_min = float(spec["p_cond_min_kw"])
    q_heat_max = float(spec["q_heat_max_kw"])
    beta = float(spec["beta"])
    cb = float(spec["cb"])

    has_p = "p_elec_kw" in cfg and cfg["p_elec_kw"] is not None
    has_q = "q_heat_kw" in cfg and cfg["q_heat_kw"] is not None
    has_load = "load_fraction" in cfg and cfg["load_fraction"] is not None

    if has_p or has_q:
        p_elec_kw = (
            _validate_finite_float(cfg["p_elec_kw"], "p_elec_kw", min_value=0.0)
            if has_p
            else None
        )
        q_heat_kw = (
            _validate_finite_float(cfg["q_heat_kw"], "q_heat_kw", min_value=0.0)
            if has_q
            else None
        )
        if p_elec_kw is None:
            assert q_heat_kw is not None
            if _is_close(q_heat_kw, 0.0, scale=q_heat_max):
                p_elec_kw = 0.0
            else:
                p_elec_kw = max(cb * q_heat_kw, p_cond_min - beta * q_heat_kw)
        elif q_heat_kw is None:
            q_heat_kw = 0.0
    else:
        load_val = (
            _validate_finite_float(cfg["load_fraction"], "load_fraction", min_value=0.0)
            if has_load
            else 1.0
        )
        if _is_close(load_val, 0.0, scale=1.0):
            p_elec_kw = 0.0
            q_heat_kw = 0.0
        else:
            p_eq_target = load_val * p_cond_max
            q_heat_kw = min(q_heat_max, p_eq_target / (cb + beta))
            p_elec_kw = p_eq_target - beta * q_heat_kw

    (
        feasible,
        violations,
        load_fraction,
        q_fuel_kw,
        eta_elec,
        eta_thermal,
        eta_overall,
        q_loss_kw,
    ) = _ec_eval_point(spec, p_elec_kw, q_heat_kw)

    is_on = not (
        _is_close(p_elec_kw, 0.0, scale=p_cond_max)
        and _is_close(q_heat_kw, 0.0, scale=q_heat_max)
    )
    q_dump_kw = 0.0
    total_out = math.fsum([p_elec_kw, q_heat_kw, q_dump_kw, q_loss_kw])
    residual = total_out - q_fuel_kw
    first_law_ok = _is_close(total_out, q_fuel_kw, scale=q_fuel_kw)

    return {
        "chp_type": "extraction_condensing",
        "feasible": feasible,
        "violations": violations,
        "is_on": is_on,
        "load_fraction": load_fraction,
        "p_cond_max_kw": p_cond_max,
        "p_cond_min_kw": p_cond_min,
        "q_heat_max_kw": q_heat_max,
        "beta": beta,
        "cb": cb,
        "polytope_vertices": [
            {"q_heat_kw": q_v, "p_elec_kw": p_v} for q_v, p_v in spec["vertices"]
        ],
        "p_elec_kw": p_elec_kw,
        "q_useful_kw": q_heat_kw,
        "q_dump_kw": q_dump_kw,
        "q_loss_kw": q_loss_kw,
        "q_fuel_kw": q_fuel_kw,
        "eta_elec": eta_elec,
        "eta_thermal": eta_thermal,
        "eta_thermal_gross": eta_thermal,
        "eta_overall": eta_overall,
        "first_law_reconciled": first_law_ok,
        "energy_balance_residual_kw": residual,
    }


# ---------------------------------------------------------------------------
# Public API 2: EU EED (2023/1791 & EU 2015/2402) Primary Energy Savings
# ---------------------------------------------------------------------------


def compute_eed_primary_energy_savings(params: dict[str, Any]) -> dict[str, Any]:
    """Compute EU EED (2023/1791) Annex III Primary Energy Savings & qualification.

    Implements:
        ``PES = (1.0 - 1.0 / (chp_h_eta / ref_h_eta + chp_e_eta / ref_e_eta_eff)) * 100``
    with optional EU 2015/2402 ambient temperature correction
    (``+0.001 * (15.0 - ambient_temp_c)``) and avoided grid-loss multiplier
    (``grid_loss_factor``) on ``ref_e_eta``.

    Qualification thresholds (EU EED 2023/1791):
        - ``p_rated_kw >= 1000.0`` (``>= 1 MWe``): ``PES >= 10.0%``
        - ``p_rated_kw < 1000.0`` (small-scale / micro-CHP): ``PES > 0.0%``

    Args:
        params: Dictionary specifying either efficiencies (``chp_e_eta``,
            ``chp_h_eta``) or energies (``e_chp_kwh``, ``h_chp_kwh``,
            ``fuel_chp_kwh``), plus optional ``ref_e_eta``, ``ref_h_eta``,
            ``fuel_type``, ``ambient_temp_c``, ``grid_loss_factor``,
            ``p_rated_kw``, ``fuel_ef_kg_per_kwh``, ``grid_ef_kg_per_kwh``,
            ``ref_boiler_eta``, and ``ref_boiler_ef_kg_per_kwh``. When
            ``e_chp_kwh`` or ``h_chp_kwh`` is supplied alongside efficiencies,
            ``fuel_chp_kwh`` must also be provided and consistent with
            ``fuel_chp_kwh * eta``.

    Returns:
        Dictionary with ``pes_pct``, ``high_efficiency_chp``, ``eed_category``,
        ``pes_threshold_pct``, ``chp_e_eta``, ``chp_h_eta``, ``chp_overall_eta``,
        ``ref_e_eta_base``, ``ref_e_eta_effective``, ``ref_h_eta``,
        ``separate_ref_fuel_kwh``, ``primary_energy_saved_kwh``,
        ``chp_co2_kg``, ``separate_total_co2_kg``, ``co2_reduction_kg``,
        and ``co2_reduction_pct``.
    """
    cfg = _validate_mapping(params, "params")

    p_rated_kw = _validate_finite_float(
        cfg.get("p_rated_kw", _LARGE_SCALE_CHP_THRESHOLD_KW),
        "p_rated_kw",
        min_value=0.0,
        strict_min=True,
    )

    fuel_type = cfg.get("fuel_type", "natural_gas")
    if (
        not isinstance(fuel_type, str)
        or fuel_type not in _EU_2015_2402_REF_EFFICIENCIES
    ):
        allowed_fuels = ", ".join(sorted(_EU_2015_2402_REF_EFFICIENCIES))
        raise ValueError(
            f"fuel_type must be one of {{{allowed_fuels}}}, got {fuel_type!r}"
        )
    default_ref_e, default_ref_h = _EU_2015_2402_REF_EFFICIENCIES[fuel_type]

    ref_e_eta_base = _validate_finite_float(
        cfg.get("ref_e_eta", default_ref_e),
        "ref_e_eta",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    ref_h_eta = _validate_finite_float(
        cfg.get("ref_h_eta", default_ref_h),
        "ref_h_eta",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )

    ambient_temp_c = _validate_finite_float(
        cfg.get("ambient_temp_c", _ISO_AMBIENT_TEMP_C),
        "ambient_temp_c",
        min_value=-60.0,
        max_value=60.0,
    )
    grid_loss_factor = _validate_finite_float(
        cfg.get("grid_loss_factor", 1.0),
        "grid_loss_factor",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )

    temp_delta_eta = _EU_2015_2402_TEMP_CORRECTION_PER_C * (
        _ISO_AMBIENT_TEMP_C - ambient_temp_c
    )
    ref_e_eta_temp = ref_e_eta_base + temp_delta_eta
    ref_e_eta_effective = ref_e_eta_temp * grid_loss_factor
    if ref_e_eta_effective <= 0.0 or ref_e_eta_effective > 1.0:
        raise ValueError(
            f"Adjusted ref_e_eta_effective ({ref_e_eta_effective:.6f}) must be in (0, 1]"
        )

    # Resolve CHP efficiencies and energy totals
    has_e_eta = "chp_e_eta" in cfg and cfg["chp_e_eta"] is not None
    has_h_eta = "chp_h_eta" in cfg and cfg["chp_h_eta"] is not None
    if has_e_eta != has_h_eta:
        raise ValueError(
            "chp_e_eta and chp_h_eta must both be provided together or both omitted"
        )
    has_etas = has_e_eta and has_h_eta

    has_energies = ("fuel_chp_kwh" in cfg and cfg["fuel_chp_kwh"] is not None) or (
        "e_chp_kwh" in cfg
        and cfg["e_chp_kwh"] is not None
        and "h_chp_kwh" in cfg
        and cfg["h_chp_kwh"] is not None
    )

    if not has_energies and not has_etas:
        raise ValueError(
            "Must provide either (chp_e_eta, chp_h_eta) or "
            "(e_chp_kwh, h_chp_kwh, fuel_chp_kwh)"
        )

    fuel_chp_kwh = (
        _validate_finite_float(cfg["fuel_chp_kwh"], "fuel_chp_kwh", min_value=0.0)
        if ("fuel_chp_kwh" in cfg and cfg["fuel_chp_kwh"] is not None)
        else None
    )
    e_chp_kwh = (
        _validate_finite_float(cfg["e_chp_kwh"], "e_chp_kwh", min_value=0.0)
        if ("e_chp_kwh" in cfg and cfg["e_chp_kwh"] is not None)
        else None
    )
    h_chp_kwh = (
        _validate_finite_float(cfg["h_chp_kwh"], "h_chp_kwh", min_value=0.0)
        if ("h_chp_kwh" in cfg and cfg["h_chp_kwh"] is not None)
        else None
    )

    if has_etas:
        chp_e_eta = _validate_finite_float(
            cfg["chp_e_eta"], "chp_e_eta", min_value=0.0, max_value=1.0
        )
        chp_h_eta = _validate_finite_float(
            cfg["chp_h_eta"], "chp_h_eta", min_value=0.0, max_value=1.0
        )
        if chp_e_eta + chp_h_eta > 1.0 + _BOUNDARY_ABS_TOL:
            raise ValueError(
                f"First-Law violation: chp_e_eta ({chp_e_eta}) + "
                f"chp_h_eta ({chp_h_eta}) > 1.0"
            )
        if fuel_chp_kwh is not None:
            if fuel_chp_kwh == 0.0:
                if (e_chp_kwh is not None and e_chp_kwh > 0.0) or (
                    h_chp_kwh is not None and h_chp_kwh > 0.0
                ):
                    raise ValueError(
                        "First-Law violation: positive energy output with zero "
                        "fuel_chp_kwh"
                    )
                e_chp_kwh = 0.0
                h_chp_kwh = 0.0
            else:
                if e_chp_kwh is None:
                    e_chp_kwh = fuel_chp_kwh * chp_e_eta
                elif not _is_close(
                    e_chp_kwh, fuel_chp_kwh * chp_e_eta, scale=fuel_chp_kwh
                ):
                    raise ValueError(
                        "Inconsistent e_chp_kwh vs fuel_chp_kwh * chp_e_eta"
                    )
                if h_chp_kwh is None:
                    h_chp_kwh = fuel_chp_kwh * chp_h_eta
                elif not _is_close(
                    h_chp_kwh, fuel_chp_kwh * chp_h_eta, scale=fuel_chp_kwh
                ):
                    raise ValueError(
                        "Inconsistent h_chp_kwh vs fuel_chp_kwh * chp_h_eta"
                    )
        else:
            if e_chp_kwh is not None or h_chp_kwh is not None:
                raise ValueError(
                    "fuel_chp_kwh is required when e_chp_kwh or h_chp_kwh is "
                    "provided alongside efficiencies"
                )
            fuel_chp_kwh = 0.0
            e_chp_kwh = 0.0
            h_chp_kwh = 0.0
    else:
        if fuel_chp_kwh is None or e_chp_kwh is None or h_chp_kwh is None:
            raise ValueError(
                "When efficiencies are omitted, e_chp_kwh, h_chp_kwh, and "
                "fuel_chp_kwh must all be provided"
            )
        if fuel_chp_kwh == 0.0:
            if e_chp_kwh > 0.0 or h_chp_kwh > 0.0:
                raise ValueError(
                    "First-Law violation: positive energy output with zero fuel_chp_kwh"
                )
            chp_e_eta = 0.0
            chp_h_eta = 0.0
        else:
            chp_e_eta = e_chp_kwh / fuel_chp_kwh
            chp_h_eta = h_chp_kwh / fuel_chp_kwh
            if chp_e_eta + chp_h_eta > 1.0 + _BOUNDARY_REL_TOL:
                raise ValueError(
                    f"First-Law violation: (e_chp_kwh + h_chp_kwh) / fuel_chp_kwh = "
                    f"{chp_e_eta + chp_h_eta:.6f} > 1.0"
                )

    assert fuel_chp_kwh is not None
    assert e_chp_kwh is not None
    assert h_chp_kwh is not None

    # Classification & qualification threshold
    if p_rated_kw < _MICRO_CHP_THRESHOLD_KW:
        eed_category = "micro_chp"
        pes_threshold_pct = 0.0
    elif p_rated_kw < _LARGE_SCALE_CHP_THRESHOLD_KW:
        eed_category = "small_scale_chp"
        pes_threshold_pct = 0.0
    else:
        eed_category = "large_scale_chp"
        pes_threshold_pct = _LARGE_SCALE_PES_THRESHOLD_PCT

    denom = math.fsum([chp_h_eta / ref_h_eta, chp_e_eta / ref_e_eta_effective])
    if denom <= 0.0:
        pes_pct = 0.0
        high_efficiency_chp = False
    else:
        pes_pct = (1.0 - 1.0 / denom) * 100.0
        if p_rated_kw >= _LARGE_SCALE_CHP_THRESHOLD_KW:
            high_efficiency_chp = pes_pct >= _LARGE_SCALE_PES_THRESHOLD_PCT - 1e-12
        else:
            high_efficiency_chp = pes_pct > 1e-12

    # Separate-production reference fuel & primary energy savings (kWh_fuel)
    separate_ref_elec_fuel_kwh = e_chp_kwh / ref_e_eta_effective
    separate_ref_heat_fuel_kwh = h_chp_kwh / ref_h_eta
    separate_ref_fuel_kwh = math.fsum(
        [separate_ref_elec_fuel_kwh, separate_ref_heat_fuel_kwh]
    )
    primary_energy_saved_kwh = separate_ref_fuel_kwh - fuel_chp_kwh

    # CO2 emissions reduction vs separate grid electricity + reference boiler
    fuel_ef = _validate_finite_float(
        cfg.get("fuel_ef_kg_per_kwh", _DEFAULT_FUEL_EF_KG_PER_KWH),
        "fuel_ef_kg_per_kwh",
        min_value=0.0,
    )
    grid_ef = _validate_finite_float(
        cfg.get("grid_ef_kg_per_kwh", _DEFAULT_GRID_EF_KG_PER_KWH),
        "grid_ef_kg_per_kwh",
        min_value=0.0,
    )
    ref_boiler_eta = _validate_finite_float(
        cfg.get("ref_boiler_eta", ref_h_eta),
        "ref_boiler_eta",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    ref_boiler_ef = _validate_finite_float(
        cfg.get("ref_boiler_ef_kg_per_kwh", fuel_ef),
        "ref_boiler_ef_kg_per_kwh",
        min_value=0.0,
    )

    chp_co2_kg = fuel_chp_kwh * fuel_ef
    separate_elec_co2_kg = e_chp_kwh * grid_ef
    separate_heat_co2_kg = (h_chp_kwh / ref_boiler_eta) * ref_boiler_ef
    separate_total_co2_kg = math.fsum([separate_elec_co2_kg, separate_heat_co2_kg])
    co2_reduction_kg = separate_total_co2_kg - chp_co2_kg
    co2_reduction_pct = (
        (co2_reduction_kg / separate_total_co2_kg) * 100.0
        if separate_total_co2_kg > 0.0
        else 0.0
    )

    return {
        "pes_pct": pes_pct,
        "high_efficiency_chp": high_efficiency_chp,
        "eed_category": eed_category,
        "pes_threshold_pct": pes_threshold_pct,
        "p_rated_kw": p_rated_kw,
        "fuel_type": fuel_type,
        "chp_e_eta": chp_e_eta,
        "chp_h_eta": chp_h_eta,
        "chp_overall_eta": math.fsum([chp_e_eta, chp_h_eta]),
        "ref_e_eta_base": ref_e_eta_base,
        "ambient_temp_c": ambient_temp_c,
        "temp_correction_eta": temp_delta_eta,
        "grid_loss_factor": grid_loss_factor,
        "ref_e_eta_effective": ref_e_eta_effective,
        "ref_h_eta": ref_h_eta,
        "e_chp_kwh": e_chp_kwh,
        "h_chp_kwh": h_chp_kwh,
        "fuel_chp_kwh": fuel_chp_kwh,
        "separate_ref_elec_fuel_kwh": separate_ref_elec_fuel_kwh,
        "separate_ref_heat_fuel_kwh": separate_ref_heat_fuel_kwh,
        "separate_ref_fuel_kwh": separate_ref_fuel_kwh,
        "primary_energy_saved_kwh": primary_energy_saved_kwh,
        "chp_co2_kg": chp_co2_kg,
        "separate_elec_co2_kg": separate_elec_co2_kg,
        "separate_heat_co2_kg": separate_heat_co2_kg,
        "separate_total_co2_kg": separate_total_co2_kg,
        "co2_reduction_kg": co2_reduction_kg,
        "co2_reduction_pct": co2_reduction_pct,
    }


# ---------------------------------------------------------------------------
# Internal step-level dispatch helpers
# ---------------------------------------------------------------------------


def _step_operating_margin(
    *,
    p_elec_kw: float,
    q_useful_kw: float,
    q_fuel_kw: float,
    elec_demand_kw: float,
    elec_price: float,
    export_price: float,
    c_fuel_eff: float,
    c_boiler_th: float,
    om_var: float,
    dt_hours: float,
) -> float:
    """Operating margin (EUR) vs separate grid + boiler (excluding startup cost)."""
    p_self = min(p_elec_kw, elec_demand_kw)
    p_exp = max(0.0, p_elec_kw - elec_demand_kw)
    elec_value = p_self * elec_price + p_exp * export_price
    heat_value = q_useful_kw * c_boiler_th
    chp_var_cost = q_fuel_kw * c_fuel_eff + p_elec_kw * om_var
    return (elec_value + heat_value - chp_var_cost) * dt_hours


def _bp_best_on_point(
    spec: Mapping[str, float],
    *,
    d_e: float,
    d_h: float,
    elec_price: float,
    export_price: float,
    c_fuel_eff: float,
    c_boiler_th: float,
    om_var: float,
    dt_hours: float,
    allow_heat_dump: bool,
    allow_grid_export: bool,
) -> tuple[bool, float, float, float, float, float, float]:
    """Find globally optimal ON operating point for back-pressure spark-spread dispatch.

    Returns:
        (has_feasible, p_elec, q_useful, q_dump, q_loss, q_fuel, margin_eur)
    """
    p_rated = spec["p_rated_kw"]
    min_load = spec["min_load_fraction"]
    _, q_min_gen, _, _, _ = _bp_eval_load(spec, min_load)
    _, q_max_gen, _, _, _ = _bp_eval_load(spec, 1.0)

    l_upper = 1.0
    if not allow_grid_export:
        l_upper = min(l_upper, d_e / p_rated)
    if not allow_heat_dump:
        if d_h < q_min_gen - _boundary_tol(q_max_gen):
            return (False, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
        if d_h < q_max_gen:
            l_upper = min(l_upper, _bp_solve_load_for_heat(spec, d_h))

    if l_upper < min_load - _boundary_tol(1.0):
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    l_upper = max(min_load, l_upper)

    # Critical kink loads: endpoints, elec demand match, heat demand match
    kinks: list[float] = [min_load, l_upper]
    l_elec = d_e / p_rated
    if min_load < l_elec < l_upper:
        kinks.append(l_elec)
    if q_min_gen < d_h < q_max_gen:
        l_heat = _bp_solve_load_for_heat(spec, d_h)
        if min_load < l_heat < l_upper:
            kinks.append(l_heat)

    kinks.sort()
    candidates: list[float] = list(kinks)
    has_part_load_curve = (
        spec["part_load_e_slope"] != 0.0
        or spec["part_load_e_quad"] != 0.0
        or spec["part_load_th_slope"] != 0.0
        or spec["part_load_th_quad"] != 0.0
    )
    if has_part_load_curve:
        for i in range(len(kinks) - 1):
            a = kinks[i]
            b = kinks[i + 1]
            if b - a > 1e-6:
                candidates.append(a + 0.25 * (b - a))
                candidates.append(a + 0.50 * (b - a))
                candidates.append(a + 0.75 * (b - a))

    best_margin = -math.inf
    best_tuple: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0)

    for load_val in candidates:
        p_e, q_gen, q_fuel, _, _ = _bp_eval_load(spec, load_val)
        q_useful = min(q_gen, d_h)
        q_dump = max(0.0, q_gen - q_useful)
        q_loss = q_fuel - math.fsum([p_e, q_useful, q_dump])
        margin = _step_operating_margin(
            p_elec_kw=p_e,
            q_useful_kw=q_useful,
            q_fuel_kw=q_fuel,
            elec_demand_kw=d_e,
            elec_price=elec_price,
            export_price=export_price,
            c_fuel_eff=c_fuel_eff,
            c_boiler_th=c_boiler_th,
            om_var=om_var,
            dt_hours=dt_hours,
        )
        if margin > best_margin:
            best_margin = margin
            best_tuple = (p_e, q_useful, q_dump, q_loss, q_fuel)

    p_e, q_useful, q_dump, q_loss, q_fuel = best_tuple
    return (True, p_e, q_useful, q_dump, q_loss, q_fuel, best_margin)


def _ec_best_on_point(
    spec: Mapping[str, Any],
    *,
    d_e: float,
    d_h: float,
    elec_price: float,
    export_price: float,
    c_fuel_eff: float,
    c_boiler_th: float,
    om_var: float,
    dt_hours: float,
    allow_heat_dump: bool,
    allow_grid_export: bool,
) -> tuple[bool, float, float, float, float, float, float]:
    """Find globally optimal ON operating point inside 2D extraction-condensing PQ polytope.

    Enumerates all exact intersections of the polytope boundary lines and the
    piecewise-linear revenue kink lines (``P == d_e`` and ``Q == d_h``), plus
    interior edge samples when part-load efficiency curves are active.

    Returns:
        (has_feasible, p_elec, q_useful, q_dump, q_loss, q_fuel, margin_eur)
    """
    p_cond_max = float(spec["p_cond_max_kw"])
    p_cond_min = float(spec["p_cond_min_kw"])
    q_heat_max = float(spec["q_heat_max_kw"])
    beta = float(spec["beta"])
    cb = float(spec["cb"])
    eta_cond_elec = float(spec["eta_cond_elec"])
    e_slope = float(spec["part_load_e_slope"])
    e_quad = float(spec["part_load_e_quad"])

    q_cap = q_heat_max if allow_heat_dump else min(q_heat_max, d_h)
    p_cap = p_cond_max if allow_grid_export else min(p_cond_max, d_e)

    tol_p = _boundary_tol(p_cond_max)
    tol_q = _boundary_tol(q_heat_max)

    # Candidate vertical Q lines
    q_lines: list[float] = [0.0, q_cap]
    if allow_heat_dump and 0.0 < d_h < q_cap:
        q_lines.append(d_h)

    # Candidate horizontal P lines
    p_lines: list[float] = []
    if 0.0 <= d_e <= p_cap:
        p_lines.append(d_e)
    if not allow_grid_export and p_cap < p_cond_max:
        p_lines.append(p_cap)

    candidates: list[tuple[float, float]] = []

    # 1. Intersections of Q lines with iso-fuel lines, BP line, and P lines
    for q_val in q_lines:
        candidates.append((q_val, p_cond_max - beta * q_val))
        candidates.append((q_val, p_cond_min - beta * q_val))
        candidates.append((q_val, cb * q_val))
        for p_val in p_lines:
            candidates.append((q_val, p_val))

    # 2. Intersections of P lines with iso-fuel lines and BP line
    for p_val in p_lines:
        candidates.append(((p_cond_max - p_val) / beta, p_val))
        candidates.append(((p_cond_min - p_val) / beta, p_val))
        candidates.append((p_val / cb, p_val))

    # 3. Back-pressure line intersections with max/min iso-fuel lines
    q_bp_max = p_cond_max / (cb + beta)
    q_bp_min = p_cond_min / (cb + beta)
    candidates.append((q_bp_max, cb * q_bp_max))
    candidates.append((q_bp_min, cb * q_bp_min))

    # Filter feasible points
    feasible_pts: list[tuple[float, float]] = []
    for q_val, p_val in candidates:
        if q_val < -tol_q or q_val > q_cap + tol_q:
            continue
        if p_val < -tol_p or p_val > p_cap + tol_p:
            continue
        q_c = min(q_cap, max(0.0, q_val))
        p_c = min(p_cap, max(0.0, p_val))
        p_eq = p_c + beta * q_c
        if p_c < cb * q_c - tol_p:
            continue
        if p_eq > p_cond_max + tol_p or p_eq < p_cond_min - tol_p:
            continue
        feasible_pts.append((q_c, p_c))

    if not feasible_pts:
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0)

    # Add edge midpoints when part-load curve is active
    if e_slope != 0.0 or e_quad != 0.0:
        extra: list[tuple[float, float]] = []
        n_f = len(feasible_pts)
        for i in range(n_f):
            q1, p1 = feasible_pts[i]
            for j in range(i + 1, n_f):
                q2, p2 = feasible_pts[j]
                extra.append((0.5 * (q1 + q2), 0.5 * (p1 + p2)))
        feasible_pts.extend(extra)

    best_margin = -math.inf
    best_tuple: tuple[float, float, float, float, float] = (0.0, 0.0, 0.0, 0.0, 0.0)

    for q_c, p_c in feasible_pts:
        p_eq = p_c + beta * q_c
        load_val = min(1.0, max(float(spec["min_load_fraction"]), p_eq / p_cond_max))
        eta_cond = eta_cond_elec * _part_load_multiplier(load_val, e_slope, e_quad)
        q_fuel = p_eq / eta_cond
        q_useful = min(q_c, d_h)
        q_dump = max(0.0, q_c - q_useful)
        q_loss = q_fuel - math.fsum([p_c, q_useful, q_dump])
        margin = _step_operating_margin(
            p_elec_kw=p_c,
            q_useful_kw=q_useful,
            q_fuel_kw=q_fuel,
            elec_demand_kw=d_e,
            elec_price=elec_price,
            export_price=export_price,
            c_fuel_eff=c_fuel_eff,
            c_boiler_th=c_boiler_th,
            om_var=om_var,
            dt_hours=dt_hours,
        )
        if margin > best_margin:
            best_margin = margin
            best_tuple = (p_c, q_useful, q_dump, q_loss, q_fuel)

    p_c, q_useful, q_dump, q_loss, q_fuel = best_tuple
    return (True, p_c, q_useful, q_dump, q_loss, q_fuel, best_margin)


def _solve_2state_startup_dp(
    margins: Sequence[float],
    feasible: Sequence[bool],
    startup_cost_eur: float,
    initial_on: bool,
) -> list[bool]:
    """Globally optimal 2-state {OFF, ON} commitment DP with startup cost in O(T)."""
    n_steps = len(margins)
    if startup_cost_eur == 0.0:
        return [feasible[t] and margins[t] > 0.0 for t in range(n_steps)]

    neg_inf = -math.inf
    dp_off = 0.0 if not initial_on else neg_inf
    dp_on = 0.0 if initial_on else neg_inf

    # Backpointers: True means previous state was ON, False means OFF
    prev_for_off: list[bool] = [False] * n_steps
    prev_for_on: list[bool] = [False] * n_steps

    for t in range(n_steps):
        # Transition into OFF at step t
        if dp_on > dp_off:
            new_off = dp_on
            prev_for_off[t] = True
        else:
            new_off = dp_off
            prev_for_off[t] = False

        # Transition into ON at step t
        if feasible[t]:
            stay_on = dp_on
            start_from_off = dp_off - startup_cost_eur
            if stay_on >= start_from_off:
                new_on = stay_on + margins[t]
                prev_for_on[t] = True
            else:
                new_on = start_from_off + margins[t]
                prev_for_on[t] = False
        else:
            new_on = neg_inf
            prev_for_on[t] = False

        dp_off = new_off
        dp_on = new_on

    # Backtrack optimal state trajectory
    schedule: list[bool] = [False] * n_steps
    state_is_on = dp_on > dp_off
    for t in range(n_steps - 1, -1, -1):
        schedule[t] = state_is_on
        state_is_on = prev_for_on[t] if state_is_on else prev_for_off[t]
    return schedule


def _step_heat_led_bp(
    spec: Mapping[str, float],
    d_e: float,
    d_h: float,
    allow_heat_dump: bool,
    allow_grid_export: bool,
) -> tuple[bool, float, float, float, float, float]:
    """Heat-led step dispatch for back-pressure CHP."""
    if d_h <= 0.0:
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)
    p_rated = spec["p_rated_kw"]
    min_load = spec["min_load_fraction"]
    l_max = 1.0 if allow_grid_export else min(1.0, d_e / p_rated)
    if l_max < min_load - _boundary_tol(1.0):
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)
    l_max = max(min_load, l_max)

    _, q_min_gen, _, _, _ = _bp_eval_load(spec, min_load)
    _, q_max_gen, _, _, _ = _bp_eval_load(spec, l_max)

    if d_h >= q_max_gen:
        load_val = l_max
    elif d_h >= q_min_gen:
        load_val = _bp_solve_load_for_heat(spec, d_h)
    elif allow_heat_dump:
        load_val = min_load
    else:
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)

    p_e, q_gen, q_fuel, _, _ = _bp_eval_load(spec, load_val)
    q_useful = min(q_gen, d_h)
    q_dump = max(0.0, q_gen - q_useful)
    q_loss = q_fuel - math.fsum([p_e, q_useful, q_dump])
    return (True, p_e, q_useful, q_dump, q_loss, q_fuel)


def _step_power_led_bp(
    spec: Mapping[str, float],
    d_e: float,
    d_h: float,
    allow_heat_dump: bool,
) -> tuple[bool, float, float, float, float, float]:
    """Power-led step dispatch for back-pressure CHP."""
    if d_e <= 0.0:
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)
    p_rated = spec["p_rated_kw"]
    min_load = spec["min_load_fraction"]
    target_load = min(1.0, d_e / p_rated)
    if target_load < min_load - _boundary_tol(1.0):
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)
    target_load = max(min_load, target_load)

    _, q_min_gen, _, _, _ = _bp_eval_load(spec, min_load)
    p_e, q_gen, q_fuel, _, _ = _bp_eval_load(spec, target_load)
    if q_gen > d_h + _boundary_tol(spec["q_rated_kw"]) and not allow_heat_dump:
        if d_h < q_min_gen - _boundary_tol(spec["q_rated_kw"]):
            return (False, 0.0, 0.0, 0.0, 0.0, 0.0)
        capped_load = _bp_solve_load_for_heat(spec, d_h)
        p_e, q_gen, q_fuel, _, _ = _bp_eval_load(spec, capped_load)

    q_useful = min(q_gen, d_h)
    q_dump = max(0.0, q_gen - q_useful)
    q_loss = q_fuel - math.fsum([p_e, q_useful, q_dump])
    return (True, p_e, q_useful, q_dump, q_loss, q_fuel)


def _step_heat_led_ec(
    spec: Mapping[str, Any],
    d_e: float,
    d_h: float,
    allow_grid_export: bool,
) -> tuple[bool, float, float, float, float, float]:
    """Heat-led step dispatch for extraction-condensing CHP."""
    if d_h <= 0.0:
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)
    p_cond_max = float(spec["p_cond_max_kw"])
    p_cond_min = float(spec["p_cond_min_kw"])
    q_eff_max = float(spec["q_effective_max_kw"])
    beta = float(spec["beta"])
    cb = float(spec["cb"])
    eta_cond_elec = float(spec["eta_cond_elec"])
    e_slope = float(spec["part_load_e_slope"])
    e_quad = float(spec["part_load_e_quad"])

    q_target = min(d_h, q_eff_max)
    if not allow_grid_export:
        # Must satisfy cb * q <= d_e and p_cond_min - beta * q <= d_e
        q_target = min(q_target, d_e / cb)
        if q_target <= 0.0:
            return (False, 0.0, 0.0, 0.0, 0.0, 0.0)

    p_min_q = max(cb * q_target, p_cond_min - beta * q_target)
    p_max_q = p_cond_max - beta * q_target
    if not allow_grid_export:
        p_max_q = min(p_max_q, d_e)

    if p_min_q > p_max_q + _boundary_tol(p_cond_max):
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)

    p_e = min(p_max_q, p_min_q)
    p_eq = p_e + beta * q_target
    load_val = min(1.0, max(float(spec["min_load_fraction"]), p_eq / p_cond_max))
    eta_cond = eta_cond_elec * _part_load_multiplier(load_val, e_slope, e_quad)
    q_fuel = p_eq / eta_cond
    q_useful = q_target
    q_dump = 0.0
    q_loss = q_fuel - math.fsum([p_e, q_useful, q_dump])
    return (True, p_e, q_useful, q_dump, q_loss, q_fuel)


def _step_power_led_ec(
    spec: Mapping[str, Any],
    d_e: float,
    d_h: float,
    allow_heat_dump: bool,
) -> tuple[bool, float, float, float, float, float]:
    """Power-led step dispatch for extraction-condensing CHP."""
    if d_e <= 0.0:
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)
    p_cond_max = float(spec["p_cond_max_kw"])
    p_cond_min = float(spec["p_cond_min_kw"])
    q_heat_max = float(spec["q_heat_max_kw"])
    beta = float(spec["beta"])
    cb = float(spec["cb"])
    eta_cond_elec = float(spec["eta_cond_elec"])
    e_slope = float(spec["part_load_e_slope"])
    e_quad = float(spec["part_load_e_quad"])

    p_e = min(d_e, p_cond_max)
    q_min_p = max(0.0, (p_cond_min - p_e) / beta)
    q_max_p = min(q_heat_max, p_e / cb, (p_cond_max - p_e) / beta)
    if q_min_p > q_max_p + _boundary_tol(q_heat_max):
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)
    q_min_p = min(q_min_p, q_max_p)

    if d_h >= q_min_p:
        q_gen = min(d_h, q_max_p)
    elif allow_heat_dump:
        q_gen = q_min_p
    else:
        return (False, 0.0, 0.0, 0.0, 0.0, 0.0)

    p_eq = p_e + beta * q_gen
    load_val = min(1.0, max(float(spec["min_load_fraction"]), p_eq / p_cond_max))
    eta_cond = eta_cond_elec * _part_load_multiplier(load_val, e_slope, e_quad)
    q_fuel = p_eq / eta_cond
    q_useful = min(q_gen, d_h)
    q_dump = max(0.0, q_gen - q_useful)
    q_loss = q_fuel - math.fsum([p_e, q_useful, q_dump])
    return (True, p_e, q_useful, q_dump, q_loss, q_fuel)


# ---------------------------------------------------------------------------
# Public API 3: Multi-Step Spark-Spread, Heat-Led & Power-Led Dispatch
# ---------------------------------------------------------------------------


def simulate_chp_dispatch(params: dict[str, Any]) -> dict[str, Any]:
    """Simulate multi-step CHP dispatch with auxiliary boiler and grid exchange.

    Supports ``"heat_led"``, ``"power_led"``, and ``"spark_spread"`` dispatch for
    both ``"back_pressure"`` and ``"extraction_condensing"`` CHP units across
    arbitrary horizons (e.g., 24h, 8,760h, 35,040 15-min intervals).

    Args:
        params: Simulation configuration dictionary containing:
            - ``heat_demand_kw``: Non-empty sequence of thermal demand (kW_th).
            - ``elec_demand_kw``: Matching sequence of electrical demand (kW_e).
            - ``elec_price_eur_per_kwh``: Matching sequence or scalar (EUR/kWh_e).
            - ``elec_export_price_eur_per_kwh``: Optional sequence/scalar (defaults
              to ``elec_price_eur_per_kwh``).
            - ``fuel_price_eur_per_kwh``: Sequence/scalar (EUR/kWh_fuel LHV,
              default 0.04).
            - ``boiler_fuel_price_eur_per_kwh``: Optional sequence/scalar (defaults
              to ``fuel_price_eur_per_kwh``).
            - ``carbon_price_eur_per_ton``: Carbon price (EUR/tCO2, default 0.0).
            - ``dt_hours``: Step duration in hours (default 1.0; e.g., 0.25 for
              15-min MTU).
            - ``dispatch_mode``: ``"spark_spread"`` (default), ``"heat_led"``, or
              ``"power_led"``.
            - ``chp_type``: ``"back_pressure"`` (default) or
              ``"extraction_condensing"``.
            - ``eta_boiler``: Auxiliary backup boiler efficiency (default 0.90).
            - ``startup_cost_eur``: Startup cost per OFF->ON transition (default 0.0).
            - ``om_var_eur_per_kwh_e``: Variable O&M cost (EUR/kWh_e, default 0.0).
            - ``allow_heat_dump``: bool (default False).
            - ``allow_grid_export``: bool (default True).
            - ``initial_on``: Initial commitment state (default False).
            - ``include_timeseries``: Whether to include step-by-step lists
              (default True).
            - Plus CHP technical & EU EED reference parameters.

    Returns:
        Dictionary containing aggregated energies, economics, baseline comparison,
        EU EED PES qualification, CO2 reduction, exact reconciliation flags
        (``energy_reconciled``, ``cost_reconciled``), residuals, and optional
        ``timeseries``.
    """
    cfg = _validate_mapping(params, "params")

    chp_type = _validate_choice(
        cfg.get("chp_type", "back_pressure"), "chp_type", _VALID_CHP_TYPES
    )
    dispatch_mode = _validate_choice(
        cfg.get("dispatch_mode", "spark_spread"), "dispatch_mode", _VALID_DISPATCH_MODES
    )
    dt_hours = _validate_finite_float(
        cfg.get("dt_hours", 1.0), "dt_hours", min_value=0.0, strict_min=True
    )
    allow_heat_dump = _validate_bool(
        cfg.get("allow_heat_dump", False), "allow_heat_dump"
    )
    allow_grid_export = _validate_bool(
        cfg.get("allow_grid_export", True), "allow_grid_export"
    )
    initial_on = _validate_bool(cfg.get("initial_on", False), "initial_on")
    include_timeseries = _validate_bool(
        cfg.get("include_timeseries", True), "include_timeseries"
    )

    if "heat_demand_kw" not in cfg:
        raise ValueError("heat_demand_kw is required")
    if "elec_demand_kw" not in cfg:
        raise ValueError("elec_demand_kw is required")
    if "elec_price_eur_per_kwh" not in cfg:
        raise ValueError("elec_price_eur_per_kwh is required")

    heat_demand = _validate_float_series(
        cfg["heat_demand_kw"], "heat_demand_kw", min_value=0.0
    )
    n_steps = len(heat_demand)
    elec_demand = _validate_float_series(
        cfg["elec_demand_kw"],
        "elec_demand_kw",
        min_value=0.0,
        expected_length=n_steps,
    )
    elec_price = _validate_series_or_scalar(
        cfg["elec_price_eur_per_kwh"],
        "elec_price_eur_per_kwh",
        length=n_steps,
        min_value=0.0,
    )
    export_price = (
        _validate_series_or_scalar(
            cfg["elec_export_price_eur_per_kwh"],
            "elec_export_price_eur_per_kwh",
            length=n_steps,
            min_value=0.0,
        )
        if (
            "elec_export_price_eur_per_kwh" in cfg
            and cfg["elec_export_price_eur_per_kwh"] is not None
        )
        else elec_price
    )
    fuel_price = _validate_series_or_scalar(
        cfg.get("fuel_price_eur_per_kwh", _DEFAULT_FUEL_PRICE_EUR_PER_KWH),
        "fuel_price_eur_per_kwh",
        length=n_steps,
        min_value=0.0,
    )
    boiler_fuel_price = (
        _validate_series_or_scalar(
            cfg["boiler_fuel_price_eur_per_kwh"],
            "boiler_fuel_price_eur_per_kwh",
            length=n_steps,
            min_value=0.0,
        )
        if (
            "boiler_fuel_price_eur_per_kwh" in cfg
            and cfg["boiler_fuel_price_eur_per_kwh"] is not None
        )
        else fuel_price
    )

    eta_boiler = _validate_finite_float(
        cfg.get("eta_boiler", _DEFAULT_ETA_BOILER),
        "eta_boiler",
        min_value=0.0,
        max_value=1.0,
        strict_min=True,
    )
    carbon_price_eur_per_ton = _validate_finite_float(
        cfg.get("carbon_price_eur_per_ton", 0.0),
        "carbon_price_eur_per_ton",
        min_value=0.0,
    )
    startup_cost_eur = _validate_finite_float(
        cfg.get("startup_cost_eur", 0.0),
        "startup_cost_eur",
        min_value=0.0,
    )
    om_var = _validate_finite_float(
        cfg.get("om_var_eur_per_kwh_e", 0.0),
        "om_var_eur_per_kwh_e",
        min_value=0.0,
    )
    fuel_ef = _validate_finite_float(
        cfg.get("fuel_ef_kg_per_kwh", _DEFAULT_FUEL_EF_KG_PER_KWH),
        "fuel_ef_kg_per_kwh",
        min_value=0.0,
    )
    boiler_fuel_ef = _validate_finite_float(
        cfg.get("boiler_fuel_ef_kg_per_kwh", fuel_ef),
        "boiler_fuel_ef_kg_per_kwh",
        min_value=0.0,
    )
    grid_ef = _validate_finite_float(
        cfg.get("grid_ef_kg_per_kwh", _DEFAULT_GRID_EF_KG_PER_KWH),
        "grid_ef_kg_per_kwh",
        min_value=0.0,
    )

    carbon_price_per_kg = carbon_price_eur_per_ton / 1000.0

    # Parse CHP technical spec
    bp_spec: dict[str, float] | None = None
    ec_spec: dict[str, Any] | None = None
    if chp_type == "back_pressure":
        bp_spec = _parse_back_pressure_spec(cfg)
        p_rated_kw = bp_spec["p_rated_kw"]
        eta_e_ref_css = bp_spec["eta_e_rated"]
    else:
        ec_spec = _parse_extraction_condensing_spec(cfg)
        p_rated_kw = float(ec_spec["p_cond_max_kw"])
        eta_e_ref_css = float(ec_spec["eta_cond_elec"])

    # Step 1: determine per-step operating points
    p_elec_list: list[float] = [0.0] * n_steps
    q_useful_list: list[float] = [0.0] * n_steps
    q_dump_list: list[float] = [0.0] * n_steps
    q_loss_list: list[float] = [0.0] * n_steps
    q_fuel_list: list[float] = [0.0] * n_steps
    is_on_list: list[bool] = [False] * n_steps
    css_list: list[float] = [0.0] * n_steps

    if dispatch_mode == "spark_spread":
        margins: list[float] = [0.0] * n_steps
        feasible_flags: list[bool] = [False] * n_steps
        cand_p: list[float] = [0.0] * n_steps
        cand_qu: list[float] = [0.0] * n_steps
        cand_qd: list[float] = [0.0] * n_steps
        cand_ql: list[float] = [0.0] * n_steps
        cand_qf: list[float] = [0.0] * n_steps

        for t in range(n_steps):
            c_fuel_eff = fuel_price[t] + carbon_price_per_kg * fuel_ef
            c_boiler_fuel_eff = (
                boiler_fuel_price[t] + carbon_price_per_kg * boiler_fuel_ef
            )
            c_boiler_th = c_boiler_fuel_eff / eta_boiler
            css_list[t] = elec_price[t] - c_fuel_eff / eta_e_ref_css - om_var

            if chp_type == "back_pressure":
                assert bp_spec is not None
                feas, p_e, q_u, q_d, q_l, q_f, margin = _bp_best_on_point(
                    bp_spec,
                    d_e=elec_demand[t],
                    d_h=heat_demand[t],
                    elec_price=elec_price[t],
                    export_price=export_price[t],
                    c_fuel_eff=c_fuel_eff,
                    c_boiler_th=c_boiler_th,
                    om_var=om_var,
                    dt_hours=dt_hours,
                    allow_heat_dump=allow_heat_dump,
                    allow_grid_export=allow_grid_export,
                )
            else:
                assert ec_spec is not None
                feas, p_e, q_u, q_d, q_l, q_f, margin = _ec_best_on_point(
                    ec_spec,
                    d_e=elec_demand[t],
                    d_h=heat_demand[t],
                    elec_price=elec_price[t],
                    export_price=export_price[t],
                    c_fuel_eff=c_fuel_eff,
                    c_boiler_th=c_boiler_th,
                    om_var=om_var,
                    dt_hours=dt_hours,
                    allow_heat_dump=allow_heat_dump,
                    allow_grid_export=allow_grid_export,
                )
            feasible_flags[t] = feas
            margins[t] = margin
            cand_p[t] = p_e
            cand_qu[t] = q_u
            cand_qd[t] = q_d
            cand_ql[t] = q_l
            cand_qf[t] = q_f

        schedule = _solve_2state_startup_dp(
            margins=margins,
            feasible=feasible_flags,
            startup_cost_eur=startup_cost_eur,
            initial_on=initial_on,
        )
        for t in range(n_steps):
            if schedule[t]:
                is_on_list[t] = True
                p_elec_list[t] = cand_p[t]
                q_useful_list[t] = cand_qu[t]
                q_dump_list[t] = cand_qd[t]
                q_loss_list[t] = cand_ql[t]
                q_fuel_list[t] = cand_qf[t]
    else:
        for t in range(n_steps):
            c_fuel_eff = fuel_price[t] + carbon_price_per_kg * fuel_ef
            css_list[t] = elec_price[t] - c_fuel_eff / eta_e_ref_css - om_var
            if dispatch_mode == "heat_led":
                if chp_type == "back_pressure":
                    assert bp_spec is not None
                    on, p_e, q_u, q_d, q_l, q_f = _step_heat_led_bp(
                        bp_spec,
                        elec_demand[t],
                        heat_demand[t],
                        allow_heat_dump,
                        allow_grid_export,
                    )
                else:
                    assert ec_spec is not None
                    on, p_e, q_u, q_d, q_l, q_f = _step_heat_led_ec(
                        ec_spec,
                        elec_demand[t],
                        heat_demand[t],
                        allow_grid_export,
                    )
            else:
                if chp_type == "back_pressure":
                    assert bp_spec is not None
                    on, p_e, q_u, q_d, q_l, q_f = _step_power_led_bp(
                        bp_spec,
                        elec_demand[t],
                        heat_demand[t],
                        allow_heat_dump,
                    )
                else:
                    assert ec_spec is not None
                    on, p_e, q_u, q_d, q_l, q_f = _step_power_led_ec(
                        ec_spec,
                        elec_demand[t],
                        heat_demand[t],
                        allow_heat_dump,
                    )
            is_on_list[t] = on
            p_elec_list[t] = p_e
            q_useful_list[t] = q_u
            q_dump_list[t] = q_d
            q_loss_list[t] = q_l
            q_fuel_list[t] = q_f

    # Step 2: compute exact step balances, costs, emissions, and baselines
    boiler_heat_list: list[float] = [0.0] * n_steps
    boiler_fuel_list: list[float] = [0.0] * n_steps
    grid_import_list: list[float] = [0.0] * n_steps
    grid_export_list: list[float] = [0.0] * n_steps
    self_cons_list: list[float] = [0.0] * n_steps

    chp_fuel_cost_steps: list[float] = [0.0] * n_steps
    chp_carbon_cost_steps: list[float] = [0.0] * n_steps
    chp_om_cost_steps: list[float] = [0.0] * n_steps
    startup_cost_steps: list[float] = [0.0] * n_steps
    boiler_cost_steps: list[float] = [0.0] * n_steps
    grid_import_cost_steps: list[float] = [0.0] * n_steps
    grid_export_rev_steps: list[float] = [0.0] * n_steps
    step_net_cost_list: list[float] = [0.0] * n_steps

    base_grid_cost_steps: list[float] = [0.0] * n_steps
    base_boiler_cost_steps: list[float] = [0.0] * n_steps
    base_step_cost_list: list[float] = [0.0] * n_steps

    n_starts = 0
    was_on = initial_on

    for t in range(n_steps):
        d_e = elec_demand[t]
        d_h = heat_demand[t]
        p_e = p_elec_list[t]
        q_u = q_useful_list[t]
        q_f = q_fuel_list[t]
        on = is_on_list[t]

        if on and not was_on:
            n_starts += 1
            s_cost = startup_cost_eur
        else:
            s_cost = 0.0
        was_on = on

        p_self = min(p_e, d_e)
        p_imp = max(0.0, d_e - p_e)
        p_exp = max(0.0, p_e - d_e)
        q_boiler = max(0.0, d_h - q_u)
        q_boiler_fuel = q_boiler / eta_boiler

        boiler_heat_list[t] = q_boiler
        boiler_fuel_list[t] = q_boiler_fuel
        grid_import_list[t] = p_imp
        grid_export_list[t] = p_exp
        self_cons_list[t] = p_self

        c_fuel_eff = fuel_price[t] + carbon_price_per_kg * fuel_ef
        c_boiler_fuel_eff = boiler_fuel_price[t] + carbon_price_per_kg * boiler_fuel_ef

        c_chp_fuel = q_f * dt_hours * c_fuel_eff
        c_chp_carbon = q_f * dt_hours * carbon_price_per_kg * fuel_ef
        c_chp_om = p_e * dt_hours * om_var
        c_boiler = q_boiler_fuel * dt_hours * c_boiler_fuel_eff
        c_imp = p_imp * dt_hours * elec_price[t]
        r_exp = p_exp * dt_hours * export_price[t]

        chp_fuel_cost_steps[t] = c_chp_fuel
        chp_carbon_cost_steps[t] = c_chp_carbon
        chp_om_cost_steps[t] = c_chp_om
        startup_cost_steps[t] = s_cost
        boiler_cost_steps[t] = c_boiler
        grid_import_cost_steps[t] = c_imp
        grid_export_rev_steps[t] = r_exp
        step_net_cost_list[t] = math.fsum(
            [c_chp_fuel, c_chp_om, s_cost, c_boiler, c_imp, -r_exp]
        )

        b_grid = d_e * dt_hours * elec_price[t]
        b_boiler = (d_h / eta_boiler) * dt_hours * c_boiler_fuel_eff
        base_grid_cost_steps[t] = b_grid
        base_boiler_cost_steps[t] = b_boiler
        base_step_cost_list[t] = math.fsum([b_grid, b_boiler])

    # Step 3: exact math.fsum aggregation
    total_elec_demand_kwh = math.fsum(elec_demand) * dt_hours
    total_heat_demand_kwh = math.fsum(heat_demand) * dt_hours
    total_chp_elec_kwh = math.fsum(p_elec_list) * dt_hours
    total_chp_heat_useful_kwh = math.fsum(q_useful_list) * dt_hours
    total_chp_heat_dump_kwh = math.fsum(q_dump_list) * dt_hours
    total_chp_heat_loss_kwh = math.fsum(q_loss_list) * dt_hours
    total_chp_fuel_kwh = math.fsum(q_fuel_list) * dt_hours
    total_boiler_heat_kwh = math.fsum(boiler_heat_list) * dt_hours
    total_boiler_fuel_kwh = math.fsum(boiler_fuel_list) * dt_hours
    total_grid_import_kwh = math.fsum(grid_import_list) * dt_hours
    total_grid_export_kwh = math.fsum(grid_export_list) * dt_hours
    total_self_consumed_kwh = math.fsum(self_cons_list) * dt_hours

    hours_on = math.fsum([dt_hours if on else 0.0 for on in is_on_list])
    horizon_hours = n_steps * dt_hours
    capacity_factor = (
        total_chp_elec_kwh / (p_rated_kw * horizon_hours)
        if horizon_hours > 0.0
        else 0.0
    )

    total_chp_fuel_cost_eur = math.fsum(chp_fuel_cost_steps)
    total_chp_carbon_cost_eur = math.fsum(chp_carbon_cost_steps)
    total_chp_om_cost_eur = math.fsum(chp_om_cost_steps)
    total_startup_cost_eur = math.fsum(startup_cost_steps)
    total_boiler_cost_eur = math.fsum(boiler_cost_steps)
    total_grid_import_cost_eur = math.fsum(grid_import_cost_steps)
    total_grid_export_revenue_eur = math.fsum(grid_export_rev_steps)
    total_system_cost_eur = math.fsum(step_net_cost_list)

    baseline_grid_cost_eur = math.fsum(base_grid_cost_steps)
    baseline_boiler_cost_eur = math.fsum(base_boiler_cost_steps)
    baseline_total_cost_eur = math.fsum(base_step_cost_list)
    cost_savings_eur = baseline_total_cost_eur - total_system_cost_eur
    cost_savings_pct = (
        (cost_savings_eur / baseline_total_cost_eur) * 100.0
        if baseline_total_cost_eur > 0.0
        else 0.0
    )

    # Emissions & CO2 reduction vs separate grid + auxiliary boiler
    chp_co2_kg = total_chp_fuel_kwh * fuel_ef
    boiler_co2_kg = total_boiler_fuel_kwh * boiler_fuel_ef
    grid_import_co2_kg = total_grid_import_kwh * grid_ef
    grid_export_co2_credit_kg = total_grid_export_kwh * grid_ef
    total_system_co2_kg = math.fsum(
        [chp_co2_kg, boiler_co2_kg, grid_import_co2_kg, -grid_export_co2_credit_kg]
    )
    baseline_co2_kg = math.fsum(
        [
            total_elec_demand_kwh * grid_ef,
            (total_heat_demand_kwh / eta_boiler) * boiler_fuel_ef,
        ]
    )
    co2_reduction_kg = baseline_co2_kg - total_system_co2_kg
    co2_reduction_pct = (
        (co2_reduction_kg / baseline_co2_kg) * 100.0 if baseline_co2_kg > 0.0 else 0.0
    )

    # EU EED PES on dispatched horizon totals
    eed_params: dict[str, Any] = {
        "e_chp_kwh": total_chp_elec_kwh,
        "h_chp_kwh": total_chp_heat_useful_kwh,
        "fuel_chp_kwh": total_chp_fuel_kwh,
        "p_rated_kw": p_rated_kw,
        "fuel_ef_kg_per_kwh": fuel_ef,
        "grid_ef_kg_per_kwh": grid_ef,
        "ref_boiler_eta": eta_boiler,
        "ref_boiler_ef_kg_per_kwh": boiler_fuel_ef,
    }
    for opt_key in (
        "fuel_type",
        "ref_e_eta",
        "ref_h_eta",
        "ambient_temp_c",
        "grid_loss_factor",
    ):
        if opt_key in cfg and cfg[opt_key] is not None:
            eed_params[opt_key] = cfg[opt_key]
    eed_result = compute_eed_primary_energy_savings(eed_params)

    # Step 4: exact multi-step energy and cost reconciliation
    chp_out_kwh = math.fsum(
        [
            total_chp_elec_kwh,
            total_chp_heat_useful_kwh,
            total_chp_heat_dump_kwh,
            total_chp_heat_loss_kwh,
        ]
    )
    chp_first_law_res = chp_out_kwh - total_chp_fuel_kwh
    chp_first_law_ok = _is_close(
        chp_out_kwh, total_chp_fuel_kwh, scale=max(total_chp_fuel_kwh, 1.0)
    )

    elec_supply_kwh = math.fsum([total_chp_elec_kwh, total_grid_import_kwh])
    elec_use_kwh = math.fsum([total_elec_demand_kwh, total_grid_export_kwh])
    elec_bal_res = elec_supply_kwh - elec_use_kwh
    elec_bal_ok = _is_close(
        elec_supply_kwh,
        elec_use_kwh,
        scale=max(elec_supply_kwh, elec_use_kwh, 1.0),
    )

    heat_supply_kwh = math.fsum([total_chp_heat_useful_kwh, total_boiler_heat_kwh])
    heat_bal_res = heat_supply_kwh - total_heat_demand_kwh
    heat_bal_ok = _is_close(
        heat_supply_kwh,
        total_heat_demand_kwh,
        scale=max(total_heat_demand_kwh, 1.0),
    )
    energy_reconciled = chp_first_law_ok and elec_bal_ok and heat_bal_ok

    cost_components_total = math.fsum(
        [
            total_chp_fuel_cost_eur,
            total_chp_om_cost_eur,
            total_startup_cost_eur,
            total_boiler_cost_eur,
            total_grid_import_cost_eur,
            -total_grid_export_revenue_eur,
        ]
    )
    cost_res = cost_components_total - total_system_cost_eur
    cost_scale = max(
        abs(total_system_cost_eur),
        abs(baseline_total_cost_eur),
        total_chp_fuel_cost_eur + total_grid_import_cost_eur + total_boiler_cost_eur,
        1.0,
    )
    cost_reconciled = _is_close(
        cost_components_total, total_system_cost_eur, scale=cost_scale
    ) and _is_close(
        math.fsum([total_system_cost_eur, cost_savings_eur]),
        baseline_total_cost_eur,
        scale=cost_scale,
    )

    result: dict[str, Any] = {
        "dispatch_mode": dispatch_mode,
        "chp_type": chp_type,
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "horizon_hours": horizon_hours,
        "hours_on": hours_on,
        "n_starts": n_starts,
        "capacity_factor": capacity_factor,
        "total_elec_demand_kwh": total_elec_demand_kwh,
        "total_heat_demand_kwh": total_heat_demand_kwh,
        "total_chp_elec_kwh": total_chp_elec_kwh,
        "total_chp_heat_useful_kwh": total_chp_heat_useful_kwh,
        "total_chp_heat_dump_kwh": total_chp_heat_dump_kwh,
        "total_chp_heat_loss_kwh": total_chp_heat_loss_kwh,
        "total_chp_fuel_kwh": total_chp_fuel_kwh,
        "total_boiler_heat_kwh": total_boiler_heat_kwh,
        "total_boiler_fuel_kwh": total_boiler_fuel_kwh,
        "total_grid_import_kwh": total_grid_import_kwh,
        "total_grid_export_kwh": total_grid_export_kwh,
        "total_self_consumed_elec_kwh": total_self_consumed_kwh,
        "total_chp_fuel_cost_eur": total_chp_fuel_cost_eur,
        "total_chp_carbon_cost_eur": total_chp_carbon_cost_eur,
        "total_chp_om_cost_eur": total_chp_om_cost_eur,
        "total_startup_cost_eur": total_startup_cost_eur,
        "total_boiler_cost_eur": total_boiler_cost_eur,
        "total_grid_import_cost_eur": total_grid_import_cost_eur,
        "total_grid_export_revenue_eur": total_grid_export_revenue_eur,
        "total_system_cost_eur": total_system_cost_eur,
        "baseline_grid_cost_eur": baseline_grid_cost_eur,
        "baseline_boiler_cost_eur": baseline_boiler_cost_eur,
        "baseline_total_cost_eur": baseline_total_cost_eur,
        "cost_savings_eur": cost_savings_eur,
        "cost_savings_pct": cost_savings_pct,
        "chp_co2_kg": chp_co2_kg,
        "boiler_co2_kg": boiler_co2_kg,
        "grid_import_co2_kg": grid_import_co2_kg,
        "grid_export_co2_credit_kg": grid_export_co2_credit_kg,
        "total_system_co2_kg": total_system_co2_kg,
        "baseline_co2_kg": baseline_co2_kg,
        "co2_reduction_kg": co2_reduction_kg,
        "co2_reduction_pct": co2_reduction_pct,
        "annual_pes_pct": eed_result["pes_pct"],
        "high_efficiency_chp": eed_result["high_efficiency_chp"],
        "eed_category": eed_result["eed_category"],
        "primary_energy_saved_kwh": eed_result["primary_energy_saved_kwh"],
        "separate_ref_fuel_kwh": eed_result["separate_ref_fuel_kwh"],
        "eed_details": eed_result,
        "energy_reconciled": energy_reconciled,
        "cost_reconciled": cost_reconciled,
        "energy_balance_residuals": {
            "chp_first_law_kwh": chp_first_law_res,
            "electricity_balance_kwh": elec_bal_res,
            "heat_balance_kwh": heat_bal_res,
        },
        "cost_balance_residual_eur": cost_res,
    }

    if include_timeseries:
        result["timeseries"] = {
            "chp_elec_kw": p_elec_list,
            "chp_heat_useful_kw": q_useful_list,
            "chp_heat_dump_kw": q_dump_list,
            "chp_heat_loss_kw": q_loss_list,
            "chp_fuel_kw": q_fuel_list,
            "boiler_heat_kw": boiler_heat_list,
            "grid_import_kw": grid_import_list,
            "grid_export_kw": grid_export_list,
            "is_on": is_on_list,
            "clean_spark_spread_eur_per_kwh": css_list,
            "step_cost_eur": step_net_cost_list,
            "baseline_step_cost_eur": base_step_cost_list,
        }

    return result


# ---------------------------------------------------------------------------
# Public API 4: End-to-End CHP System Evaluation
# ---------------------------------------------------------------------------


def evaluate_chp_system(params: dict[str, Any]) -> dict[str, Any]:
    """Run an end-to-end CHP system assessment: rated point, EED PES, and dispatch.

    Args:
        params: Full system configuration dictionary (same schema as
            ``simulate_chp_dispatch``, plus optional ``compare_modes: bool`` to
            benchmark ``"heat_led"``, ``"power_led"``, and ``"spark_spread"``
            side-by-side).

    Returns:
        Dictionary with ``rated_operating_point``, ``rated_eed``, ``dispatch``,
        ``dispatched_eed``, top-level summary KPIs (``annual_pes_pct``,
        ``high_efficiency_chp``, ``cost_savings_eur``, ``cost_savings_pct``,
        ``co2_reduction_kg``, ``energy_reconciled``, ``cost_reconciled``), and
        optional ``mode_comparison``.
    """
    cfg = _validate_mapping(params, "params")
    compare_modes = _validate_bool(cfg.get("compare_modes", False), "compare_modes")

    # 1. Rated full-load operating point
    rated_keys = (
        "chp_type",
        "p_rated_kw",
        "q_rated_kw",
        "eta_e_rated",
        "eta_th_rated",
        "min_load_fraction",
        "part_load_e_slope",
        "part_load_e_quad",
        "part_load_th_slope",
        "part_load_th_quad",
        "p_cond_max_kw",
        "p_cond_min_kw",
        "q_heat_max_kw",
        "beta",
        "power_loss_slope",
        "cb",
        "back_pressure_ratio",
        "eta_cond_elec",
        "allow_heat_dump",
    )
    rated_params: dict[str, Any] = {
        k: cfg[k] for k in rated_keys if k in cfg and cfg[k] is not None
    }
    rated_params["load_fraction"] = 1.0
    rated_point = evaluate_chp_operating_point(rated_params)

    # 2. Rated-point EU EED PES
    p_rated_for_eed = float(
        rated_point.get("p_rated_kw", rated_point.get("p_cond_max_kw", 1000.0))
    )
    rated_eed_params: dict[str, Any] = {
        "chp_e_eta": rated_point["eta_elec"],
        "chp_h_eta": rated_point["eta_thermal"],
        "p_rated_kw": p_rated_for_eed,
    }
    for opt_key in (
        "fuel_type",
        "ref_e_eta",
        "ref_h_eta",
        "ambient_temp_c",
        "grid_loss_factor",
        "fuel_ef_kg_per_kwh",
        "grid_ef_kg_per_kwh",
        "ref_boiler_eta",
        "ref_boiler_ef_kg_per_kwh",
    ):
        if opt_key in cfg and cfg[opt_key] is not None:
            rated_eed_params[opt_key] = cfg[opt_key]
    rated_eed = compute_eed_primary_energy_savings(rated_eed_params)

    # 3. Primary dispatch simulation
    dispatch = simulate_chp_dispatch(dict(cfg))

    out: dict[str, Any] = {
        "chp_type": dispatch["chp_type"],
        "dispatch_mode": dispatch["dispatch_mode"],
        "rated_operating_point": rated_point,
        "rated_eed": rated_eed,
        "dispatch": dispatch,
        "dispatched_eed": dispatch["eed_details"],
        "annual_pes_pct": dispatch["annual_pes_pct"],
        "high_efficiency_chp": dispatch["high_efficiency_chp"],
        "total_system_cost_eur": dispatch["total_system_cost_eur"],
        "baseline_total_cost_eur": dispatch["baseline_total_cost_eur"],
        "cost_savings_eur": dispatch["cost_savings_eur"],
        "cost_savings_pct": dispatch["cost_savings_pct"],
        "co2_reduction_kg": dispatch["co2_reduction_kg"],
        "co2_reduction_pct": dispatch["co2_reduction_pct"],
        "energy_reconciled": dispatch["energy_reconciled"],
        "cost_reconciled": dispatch["cost_reconciled"],
    }

    if compare_modes:
        comparison: dict[str, dict[str, Any]] = {}
        for mode in ("heat_led", "power_led", "spark_spread"):
            if mode == dispatch["dispatch_mode"]:
                mode_res = dispatch
            else:
                mode_cfg = dict(cfg)
                mode_cfg["dispatch_mode"] = mode
                mode_cfg["include_timeseries"] = False
                mode_res = simulate_chp_dispatch(mode_cfg)
            comparison[mode] = {
                "total_system_cost_eur": mode_res["total_system_cost_eur"],
                "cost_savings_eur": mode_res["cost_savings_eur"],
                "cost_savings_pct": mode_res["cost_savings_pct"],
                "co2_reduction_kg": mode_res["co2_reduction_kg"],
                "annual_pes_pct": mode_res["annual_pes_pct"],
                "high_efficiency_chp": mode_res["high_efficiency_chp"],
                "hours_on": mode_res["hours_on"],
                "n_starts": mode_res["n_starts"],
                "energy_reconciled": mode_res["energy_reconciled"],
                "cost_reconciled": mode_res["cost_reconciled"],
            }
        out["mode_comparison"] = comparison

    return out
