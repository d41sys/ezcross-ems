"""IEC 61724-1:2021 PV performance ratio, Faiman thermal derating and fault diagnostics.

Pure, deterministic calculation engine implemented strictly with the Python
standard library (no database, ORM, HTTP, framework, NumPy, or I/O imports).
All public functions accept and return plain ``dict[str, Any]`` payloads with
complete type annotations, strict input validation, ``math.fsum`` summation,
and scaled ``math.isclose`` conservation checks suitable for 8,760-step hourly
and 35,040-step 15-minute annual horizons.

Standards & references:
- IEC 61724-1:2021 §10 (Photovoltaic system performance — Part 1: Monitoring)
- IEC 61853-2 / Faiman (2008), *Assessing the outdoor operating temperature of
  photovoltaic modules*, Progress in Photovoltaics 16(4):307–315.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physical & diagnostic defaults
# ---------------------------------------------------------------------------
_DEFAULT_FAIMAN_U0: float = 25.0  # W/(m^2 * K)
_DEFAULT_FAIMAN_U1: float = 6.84  # W/(m^2 * K * (m/s))
_DEFAULT_GAMMA_PER_C: float = -0.0035  # 1/K (crystalline silicon STC Pmax coeff)
_DEFAULT_T_REF_C: float = 25.0  # degC (STC cell temperature)
_DEFAULT_G_STC_W_M2: float = 1000.0  # W/m^2 (STC reference irradiance)
_DEFAULT_INVERTER_EFFICIENCY: float = 0.96  # dimensionless (0, 1]
_DEFAULT_NOMINAL_PR: float = 0.85  # expected STC PR before thermal derating
_DEFAULT_MIN_IRRADIANCE_W_M2: float = 100.0  # W/m^2 daytime filter threshold
_DEFAULT_CLIPPING_TOLERANCE: float = 0.03  # +/-3% band around inverter AC rating
_DEFAULT_MIN_CLIPPED_INTERVALS: int = 1
_DEFAULT_STRING_OUTAGE_DROP: float = 0.20  # >=20% drop vs expected AC power
_DEFAULT_STRING_OUTAGE_MIN_CONSECUTIVE: int = 3
_DEFAULT_SOILING_DROP: float = 0.05  # >=5% first-half to second-half PR drop
_DEFAULT_ANOMALY_THRESHOLD: float = 0.10  # >=10% shortfall logged as anomaly
_ABSOLUTE_ZERO_C: float = -273.15
_REL_TOL: float = 1e-9
_ABS_TOL: float = 1e-12


# ---------------------------------------------------------------------------
# Strict validation & numerical helpers
# ---------------------------------------------------------------------------
def _require_mapping(payload: Any, name: str = "payload") -> dict[str, Any]:
    """Ensure ``payload`` is a plain dict."""
    if not isinstance(payload, dict):
        raise ValueError(f"{name} must be a dict, got {type(payload).__name__}.")
    return payload


def _parse_finite_float(value: Any, name: str) -> float:
    """Validate and convert a scalar to a finite float, rejecting booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {value!r}.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (not NaN or Inf), got {value!r}.")
    return result


def _parse_positive_int(value: Any, name: str) -> int:
    """Validate a strictly positive integer, rejecting booleans and floats."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a positive int, got {value!r}.")
    if value < 1:
        raise ValueError(f"{name} must be >= 1, got {value!r}.")
    return value


def _parse_optional_float(
    payload: dict[str, Any],
    key: str,
    default: float,
    *,
    min_value: float | None = None,
    min_exclusive: bool = False,
    max_value: float | None = None,
    max_exclusive: bool = False,
) -> float:
    """Read an optional float parameter with domain bounds."""
    raw = payload.get(key)
    val = default if raw is None else _parse_finite_float(raw, key)
    _check_bounds(
        val,
        key,
        min_value=min_value,
        min_exclusive=min_exclusive,
        max_value=max_value,
        max_exclusive=max_exclusive,
    )
    return val


def _parse_required_float(
    payload: dict[str, Any],
    key: str,
    *,
    min_value: float | None = None,
    min_exclusive: bool = False,
    max_value: float | None = None,
    max_exclusive: bool = False,
) -> float:
    """Read a required float parameter with domain bounds."""
    if key not in payload or payload[key] is None:
        raise ValueError(f"Missing required parameter '{key}'.")
    val = _parse_finite_float(payload[key], key)
    _check_bounds(
        val,
        key,
        min_value=min_value,
        min_exclusive=min_exclusive,
        max_value=max_value,
        max_exclusive=max_exclusive,
    )
    return val


def _check_bounds(
    val: float,
    name: str,
    *,
    min_value: float | None = None,
    min_exclusive: bool = False,
    max_value: float | None = None,
    max_exclusive: bool = False,
) -> None:
    """Enforce optional lower and upper bounds on a validated float."""
    if min_value is not None:
        if min_exclusive and val <= min_value:
            raise ValueError(f"{name} must be > {min_value}, got {val}.")
        if not min_exclusive and val < min_value:
            raise ValueError(f"{name} must be >= {min_value}, got {val}.")
    if max_value is not None:
        if max_exclusive and val >= max_value:
            raise ValueError(f"{name} must be < {max_value}, got {val}.")
        if not max_exclusive and val > max_value:
            raise ValueError(f"{name} must be <= {max_value}, got {val}.")


def _parse_float_sequence(
    raw: Any,
    name: str,
    *,
    expected_len: int | None = None,
    min_value: float | None = None,
    min_exclusive: bool = False,
) -> list[float]:
    """Validate a non-empty numeric sequence with per-element finiteness/bounds."""
    if isinstance(raw, (str, bytes, bytearray)) or not isinstance(raw, Sequence):
        raise ValueError(f"{name} must be a non-empty sequence of numbers.")
    if len(raw) == 0:
        raise ValueError(f"{name} must not be empty.")
    if expected_len is not None and len(raw) != expected_len:
        raise ValueError(
            f"{name} length ({len(raw)}) must match reference series length "
            f"({expected_len})."
        )
    out: list[float] = []
    for idx, item in enumerate(raw):
        val = _parse_finite_float(item, f"{name}[{idx}]")
        _check_bounds(
            val,
            f"{name}[{idx}]",
            min_value=min_value,
            min_exclusive=min_exclusive,
        )
        out.append(val)
    return out


def _scaled_isclose(
    a: float,
    b: float,
    *,
    scale: float | None = None,
    rel_tol: float = _REL_TOL,
    abs_tol: float = _ABS_TOL,
) -> bool:
    """Compare two floats with scale-aware absolute tolerance."""
    eff_scale = max(1.0, abs(a), abs(b)) if scale is None else max(1.0, abs(scale))
    return math.isclose(a, b, rel_tol=rel_tol, abs_tol=abs_tol * eff_scale)


def _ols_slope(values: Sequence[float]) -> float:
    """Ordinary least-squares slope of ``values`` against step index 0..n-1."""
    n = len(values)
    if n < 2:
        return 0.0
    x_mean = (n - 1) / 2.0
    y_mean = math.fsum(values) / n
    num = math.fsum((i - x_mean) * (y - y_mean) for i, y in enumerate(values))
    den = math.fsum((i - x_mean) * (i - x_mean) for i in range(n))
    return 0.0 if den == 0.0 else num / den


def _quartile_means(values: Sequence[float]) -> tuple[float, float, float, float]:
    """Partition a sequence of length >= 4 into 4 contiguous slices and return means."""
    n = len(values)
    bounds = [0, n // 4, n // 2, (3 * n) // 4, n]
    means: list[float] = []
    for start, end in zip(bounds[:-1], bounds[1:]):
        chunk = values[start:end]
        means.append(math.fsum(chunk) / len(chunk))
    return (means[0], means[1], means[2], means[3])


def _resolve_ac_energy_and_power(
    payload: dict[str, Any],
    *,
    n_steps: int,
    dt_hours: float,
    allow_measured_alias: bool = False,
) -> tuple[list[float], list[float]]:
    """Resolve paired AC energy (kWh) and AC power (kW) from payload keys."""
    raw_energy = payload.get("ac_energy_kwh")
    raw_power = payload.get("ac_power_kw")
    raw_measured = payload.get("measured_ac_power_kw") if allow_measured_alias else None

    provided = [
        name
        for name, val in (
            ("ac_energy_kwh", raw_energy),
            ("ac_power_kw", raw_power),
            ("measured_ac_power_kw", raw_measured),
        )
        if val is not None
    ]
    if len(provided) == 0:
        expected = (
            "'measured_ac_power_kw', 'ac_power_kw', or 'ac_energy_kwh'"
            if allow_measured_alias
            else "'ac_energy_kwh' or 'ac_power_kw'"
        )
        raise ValueError(f"Missing required AC series: provide {expected}.")
    if len(provided) > 1:
        raise ValueError(
            f"Provide only one AC series, got multiple: {', '.join(provided)}."
        )

    if raw_energy is not None:
        ac_energy = _parse_float_sequence(
            raw_energy, "ac_energy_kwh", expected_len=n_steps, min_value=0.0
        )
        ac_power = [e / dt_hours for e in ac_energy]
        return ac_energy, ac_power

    power_key = "measured_ac_power_kw" if raw_measured is not None else "ac_power_kw"
    power_raw = raw_measured if raw_measured is not None else raw_power
    ac_power = _parse_float_sequence(
        power_raw, power_key, expected_len=n_steps, min_value=0.0
    )
    ac_energy = [p * dt_hours for p in ac_power]
    return ac_energy, ac_power


# ---------------------------------------------------------------------------
# 1. Faiman / IEC 61853 Cell Temperature & Thermal Derating
# ---------------------------------------------------------------------------
def compute_faiman_cell_temperature(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute PV cell temperature and thermal derating using the Faiman model.

    Implements IEC 61853-2 / Faiman (2008):
        ``T_cell[t] = T_amb[t] + G_POA[t] / (U0 + U1 * v_wind[t])``
        ``f_temp[t] = max(0.0, 1.0 + gamma * (T_cell[t] - T_ref))``

    Args:
        payload: Dict with keys:
            - ``poa_irradiance_w_m2`` (Sequence[float]): Plane-of-array irradiance
              in W/m^2 (>= 0).
            - ``ambient_temp_c`` (Sequence[float]): Ambient air temperature in degC
              (> -273.15), same length as ``poa_irradiance_w_m2``.
            - ``wind_speed_m_s`` (Sequence[float], optional): Wind speed in m/s
              (>= 0). Defaults to 0.0 m/s for all intervals.
            - ``u0`` (float, optional): Constant heat transfer component in
              W/(m^2*K) (> 0). Default 25.0.
            - ``u1`` (float, optional): Convective wind heat transfer component in
              W/(m^2*K*(m/s)) (>= 0). Default 6.84.
            - ``gamma_per_c`` (float, optional): Power temperature coefficient in
              1/K (<= 0). Default -0.0035.
            - ``t_ref_c`` (float, optional): Reference cell temperature in degC
              (> -273.15). Default 25.0.

    Returns:
        Dict with ``cell_temp_c``, ``thermal_derating_factor``,
        ``weighted_avg_cell_temp_c``, ``mean_cell_temp_c``, ``peak_cell_temp_c``,
        ``min_cell_temp_c``, ``weighted_thermal_derating_factor``,
        ``mean_thermal_derating_factor``, and echoed model parameters.
    """
    data = _require_mapping(payload)
    if "poa_irradiance_w_m2" not in data:
        raise ValueError("Missing required parameter 'poa_irradiance_w_m2'.")
    if "ambient_temp_c" not in data:
        raise ValueError("Missing required parameter 'ambient_temp_c'.")

    poa = _parse_float_sequence(
        data["poa_irradiance_w_m2"], "poa_irradiance_w_m2", min_value=0.0
    )
    n_steps = len(poa)
    t_amb = _parse_float_sequence(
        data["ambient_temp_c"],
        "ambient_temp_c",
        expected_len=n_steps,
        min_value=_ABSOLUTE_ZERO_C,
        min_exclusive=True,
    )

    raw_wind = data.get("wind_speed_m_s")
    if raw_wind is None:
        wind = [0.0] * n_steps
    else:
        wind = _parse_float_sequence(
            raw_wind, "wind_speed_m_s", expected_len=n_steps, min_value=0.0
        )

    u0 = _parse_optional_float(
        data, "u0", _DEFAULT_FAIMAN_U0, min_value=0.0, min_exclusive=True
    )
    u1 = _parse_optional_float(data, "u1", _DEFAULT_FAIMAN_U1, min_value=0.0)
    gamma = _parse_optional_float(
        data, "gamma_per_c", _DEFAULT_GAMMA_PER_C, max_value=0.0
    )
    t_ref = _parse_optional_float(
        data,
        "t_ref_c",
        _DEFAULT_T_REF_C,
        min_value=_ABSOLUTE_ZERO_C,
        min_exclusive=True,
    )

    cell_temps: list[float] = []
    derating_factors: list[float] = []
    for g_poa, temp_a, v_w in zip(poa, t_amb, wind):
        if g_poa == 0.0:
            t_cell = temp_a
        else:
            t_cell = temp_a + g_poa / (u0 + u1 * v_w)
        f_temp = max(0.0, 1.0 + gamma * (t_cell - t_ref))
        cell_temps.append(t_cell)
        derating_factors.append(f_temp)

    total_poa = math.fsum(poa)
    if total_poa > 0.0:
        weighted_avg_t_cell: float | None = (
            math.fsum(g * tc for g, tc in zip(poa, cell_temps)) / total_poa
        )
        weighted_derating: float | None = (
            math.fsum(g * ft for g, ft in zip(poa, derating_factors)) / total_poa
        )
    else:
        weighted_avg_t_cell = None
        weighted_derating = None

    return {
        "cell_temp_c": cell_temps,
        "thermal_derating_factor": derating_factors,
        "weighted_avg_cell_temp_c": weighted_avg_t_cell,
        "mean_cell_temp_c": math.fsum(cell_temps) / n_steps,
        "peak_cell_temp_c": max(cell_temps),
        "min_cell_temp_c": min(cell_temps),
        "weighted_thermal_derating_factor": weighted_derating,
        "mean_thermal_derating_factor": math.fsum(derating_factors) / n_steps,
        "u0": u0,
        "u1": u1,
        "gamma_per_c": gamma,
        "t_ref_c": t_ref,
        "n_steps": n_steps,
    }


# ---------------------------------------------------------------------------
# 2. IEC 61724-1:2021 Yields & Performance Ratios (PR, PR'_STC, PR'_annual)
# ---------------------------------------------------------------------------
def compute_iec61724_yields_and_pr(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute IEC 61724-1:2021 yields, losses, PR, PR'_STC, and PR'_annual.

    Implements IEC 61724-1:2021 §10:
    - Reference yield ``Y_r = sum(G_POA * dt) / G_STC`` [h]
    - Array yield ``Y_a = sum(E_DC) / P_0`` [h]
    - Final yield ``Y_f = sum(E_AC) / P_0`` [h]
    - Capture loss ``L_c = Y_r - Y_a`` [h]
    - System / BOS loss ``L_s = Y_a - Y_f`` [h]
    - Performance ratio ``PR = Y_f / Y_r`` (``None`` when ``Y_r == 0``)
    - Temperature-corrected ``PR'_STC`` (referenced to ``t_ref_c``, default 25 degC)
    - Annual-mean temperature-corrected ``PR'_annual`` (referenced to
      ``annual_avg_cell_temp_c`` or the series' irradiance-weighted mean cell temp)

    Args:
        payload: Dict with keys:
            - ``poa_irradiance_w_m2`` (Sequence[float]): POA irradiance in W/m^2 (>= 0).
            - ``ac_energy_kwh`` OR ``ac_power_kw`` (Sequence[float]): Measured AC
              energy (kWh) or average AC power (kW) per interval (>= 0).
            - ``dc_energy_kwh`` OR ``dc_power_kw`` (Sequence[float], optional):
              Measured DC energy (kWh) or DC power (kW) per interval (>= 0).
              Defaults to ``ac_energy_kwh / inverter_efficiency``.
            - ``p0_kwp`` (float): Installed STC DC array rating in kWp (> 0).
            - ``dt_hours`` (float): Interval duration in hours (> 0).
            - ``ambient_temp_c`` (Sequence[float]): Ambient temperature in degC.
            - ``wind_speed_m_s`` (Sequence[float], optional): Wind speed in m/s (>= 0).
            - ``u0``, ``u1``, ``gamma_per_c``, ``t_ref_c`` (float, optional):
              Faiman / thermal model parameters.
            - ``g_stc_w_m2`` (float, optional): Reference irradiance in W/m^2 (> 0).
              Default 1000.0.
            - ``inverter_efficiency`` (float, optional): Inverter efficiency in (0, 1]
              used when DC energy is inferred. Default 0.96.
            - ``annual_avg_cell_temp_c`` (float, optional): Site annual irradiance-
              weighted average cell temperature in degC (> -273.15) for PR'_annual.

    Returns:
        Dict with yields, losses, PR metrics, energy totals, cell temperature
        summaries, and yield conservation verification receipt.
    """
    data = _require_mapping(payload)
    p0_kwp = _parse_required_float(data, "p0_kwp", min_value=0.0, min_exclusive=True)
    dt_hours = _parse_required_float(
        data, "dt_hours", min_value=0.0, min_exclusive=True
    )
    g_stc = _parse_optional_float(
        data, "g_stc_w_m2", _DEFAULT_G_STC_W_M2, min_value=0.0, min_exclusive=True
    )
    inv_eff = _parse_optional_float(
        data,
        "inverter_efficiency",
        _DEFAULT_INVERTER_EFFICIENCY,
        min_value=0.0,
        min_exclusive=True,
        max_value=1.0,
    )

    faiman_result = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": data.get("poa_irradiance_w_m2"),
            "ambient_temp_c": data.get("ambient_temp_c"),
            "wind_speed_m_s": data.get("wind_speed_m_s"),
            "u0": data.get("u0"),
            "u1": data.get("u1"),
            "gamma_per_c": data.get("gamma_per_c"),
            "t_ref_c": data.get("t_ref_c"),
        }
    )
    poa = _parse_float_sequence(
        data["poa_irradiance_w_m2"], "poa_irradiance_w_m2", min_value=0.0
    )
    n_steps = len(poa)

    ac_energy, _ = _resolve_ac_energy_and_power(
        data, n_steps=n_steps, dt_hours=dt_hours, allow_measured_alias=False
    )

    raw_dc_energy = data.get("dc_energy_kwh")
    raw_dc_power = data.get("dc_power_kw")
    if raw_dc_energy is not None and raw_dc_power is not None:
        raise ValueError(
            "Provide only one DC series: 'dc_energy_kwh' or 'dc_power_kw', not both."
        )
    if raw_dc_energy is not None:
        dc_energy = _parse_float_sequence(
            raw_dc_energy, "dc_energy_kwh", expected_len=n_steps, min_value=0.0
        )
        dc_inferred = False
    elif raw_dc_power is not None:
        dc_power = _parse_float_sequence(
            raw_dc_power, "dc_power_kw", expected_len=n_steps, min_value=0.0
        )
        dc_energy = [p * dt_hours for p in dc_power]
        dc_inferred = False
    else:
        dc_energy = [e / inv_eff for e in ac_energy]
        dc_inferred = True

    cell_temps: list[float] = faiman_result["cell_temp_c"]
    f_temp_stc: list[float] = faiman_result["thermal_derating_factor"]
    gamma: float = faiman_result["gamma_per_c"]
    weighted_avg_t_cell: float | None = faiman_result["weighted_avg_cell_temp_c"]

    raw_annual_t = data.get("annual_avg_cell_temp_c")
    annual_ref_temp: float | None
    if raw_annual_t is not None:
        parsed_annual_t = _parse_finite_float(raw_annual_t, "annual_avg_cell_temp_c")
        _check_bounds(
            parsed_annual_t,
            "annual_avg_cell_temp_c",
            min_value=_ABSOLUTE_ZERO_C,
            min_exclusive=True,
        )
        annual_ref_temp = parsed_annual_t
    else:
        annual_ref_temp = weighted_avg_t_cell

    # Totals via math.fsum for 8,760-step and 35,040-step numerical stability
    poa_wh_m2 = math.fsum(g * dt_hours for g in poa)
    poa_kwh_m2 = poa_wh_m2 / 1000.0
    ac_total_kwh = math.fsum(ac_energy)
    dc_total_kwh = math.fsum(dc_energy)

    y_r = poa_wh_m2 / g_stc
    y_a = dc_total_kwh / p0_kwp
    y_f = ac_total_kwh / p0_kwp
    l_c = y_r - y_a
    l_s = y_a - y_f

    reconstructed_yr = math.fsum([y_f, l_c, l_s])
    yield_scale = max(1.0, abs(y_r), abs(y_a), abs(y_f), abs(l_c), abs(l_s))
    yield_conservation_ok = _scaled_isclose(y_r, reconstructed_yr, scale=yield_scale)
    yield_conservation_residual = abs(y_r - reconstructed_yr)

    if y_r == 0.0:
        pr: float | None = None
        pr_stc: float | None = None
        pr_annual: float | None = None
    else:
        pr = y_f / y_r
        stc_expected_kwh = math.fsum(
            p0_kwp * (g * dt_hours / g_stc) * ft for g, ft in zip(poa, f_temp_stc)
        )
        pr_stc = None if stc_expected_kwh == 0.0 else ac_total_kwh / stc_expected_kwh

        if annual_ref_temp is None:
            pr_annual = None
        else:
            annual_expected_kwh = math.fsum(
                p0_kwp
                * (g * dt_hours / g_stc)
                * max(0.0, 1.0 + gamma * (tc - annual_ref_temp))
                for g, tc in zip(poa, cell_temps)
            )
            pr_annual = (
                None
                if annual_expected_kwh == 0.0
                else ac_total_kwh / annual_expected_kwh
            )

    return {
        "reference_yield_h": y_r,
        "array_yield_h": y_a,
        "final_yield_h": y_f,
        "capture_loss_h": l_c,
        "system_loss_h": l_s,
        "performance_ratio": pr,
        "pr_stc_corrected": pr_stc,
        "pr_annual_corrected": pr_annual,
        "poa_irradiation_kwh_m2": poa_kwh_m2,
        "ac_energy_kwh_total": ac_total_kwh,
        "dc_energy_kwh_total": dc_total_kwh,
        "weighted_avg_cell_temp_c": weighted_avg_t_cell,
        "annual_avg_cell_temp_c": annual_ref_temp,
        "peak_cell_temp_c": faiman_result["peak_cell_temp_c"],
        "dc_energy_inferred": dc_inferred,
        "inverter_efficiency": inv_eff,
        "g_stc_w_m2": g_stc,
        "yield_conservation_ok": yield_conservation_ok,
        "yield_conservation_residual_h": yield_conservation_residual,
    }


# ---------------------------------------------------------------------------
# 3. Inverter AC Saturation Clipping
# ---------------------------------------------------------------------------
def compute_inverter_clipping(payload: dict[str, Any]) -> dict[str, Any]:
    """Quantify inverter AC saturation clipping power, energy loss, and DC/AC ratio.

    Args:
        payload: Dict with keys:
            - ``dc_power_kw`` (Sequence[float]): Array DC power per interval in kW
              (>= 0).
            - ``inverter_ac_rated_kw`` (float): Inverter rated AC power cap in kW
              (> 0).
            - ``inverter_efficiency`` (float, optional): DC-to-AC conversion
              efficiency in (0, 1]. Default 0.96.
            - ``dt_hours`` (float): Interval duration in hours (> 0).
            - ``p0_kwp`` (float, optional): Installed STC DC array rating in kWp
              (> 0) used to compute ``dc_ac_ratio``.

    Returns:
        Dict with ``unclipped_ac_kw``, ``clipped_ac_kw``, ``clipping_loss_kwh``,
        ``clipping_loss_pct``, ``clipped_intervals``, ``clipped_interval_indices``,
        ``unclipped_ac_energy_kwh``, ``clipped_ac_energy_kwh``, ``dc_ac_ratio``,
        and ``clipping_conservation_ok``.
    """
    data = _require_mapping(payload)
    if "dc_power_kw" not in data:
        raise ValueError("Missing required parameter 'dc_power_kw'.")

    dc_power = _parse_float_sequence(data["dc_power_kw"], "dc_power_kw", min_value=0.0)
    rated_ac_kw = _parse_required_float(
        data, "inverter_ac_rated_kw", min_value=0.0, min_exclusive=True
    )
    inv_eff = _parse_optional_float(
        data,
        "inverter_efficiency",
        _DEFAULT_INVERTER_EFFICIENCY,
        min_value=0.0,
        min_exclusive=True,
        max_value=1.0,
    )
    dt_hours = _parse_required_float(
        data, "dt_hours", min_value=0.0, min_exclusive=True
    )

    raw_p0 = data.get("p0_kwp")
    dc_ac_ratio: float | None
    if raw_p0 is None:
        dc_ac_ratio = None
    else:
        p0_kwp = _parse_finite_float(raw_p0, "p0_kwp")
        _check_bounds(p0_kwp, "p0_kwp", min_value=0.0, min_exclusive=True)
        dc_ac_ratio = p0_kwp / rated_ac_kw

    clip_eps = _ABS_TOL * max(1.0, rated_ac_kw)
    unclipped_ac_kw: list[float] = []
    clipped_ac_kw: list[float] = []
    clipping_loss_kw: list[float] = []
    clipped_indices: list[int] = []

    for idx, p_dc in enumerate(dc_power):
        p_unclipped = p_dc * inv_eff
        p_clipped = min(p_unclipped, rated_ac_kw)
        p_loss = max(0.0, p_unclipped - p_clipped)
        unclipped_ac_kw.append(p_unclipped)
        clipped_ac_kw.append(p_clipped)
        clipping_loss_kw.append(p_loss)
        if p_loss > clip_eps:
            clipped_indices.append(idx)

    unclipped_kwh = math.fsum(p * dt_hours for p in unclipped_ac_kw)
    clipped_kwh = math.fsum(p * dt_hours for p in clipped_ac_kw)
    clipping_loss_kwh = math.fsum(p * dt_hours for p in clipping_loss_kw)
    clipping_loss_pct = (
        0.0 if unclipped_kwh == 0.0 else (clipping_loss_kwh / unclipped_kwh) * 100.0
    )

    conservation_ok = _scaled_isclose(
        unclipped_kwh,
        math.fsum([clipped_kwh, clipping_loss_kwh]),
        scale=max(1.0, unclipped_kwh),
    )

    return {
        "unclipped_ac_kw": unclipped_ac_kw,
        "clipped_ac_kw": clipped_ac_kw,
        "clipping_loss_kwh": clipping_loss_kwh,
        "clipping_loss_pct": clipping_loss_pct,
        "clipped_intervals": len(clipped_indices),
        "clipped_interval_indices": clipped_indices,
        "unclipped_ac_energy_kwh": unclipped_kwh,
        "clipped_ac_energy_kwh": clipped_kwh,
        "peak_unclipped_ac_kw": max(unclipped_ac_kw),
        "peak_clipped_ac_kw": max(clipped_ac_kw),
        "dc_ac_ratio": dc_ac_ratio,
        "inverter_ac_rated_kw": rated_ac_kw,
        "inverter_efficiency": inv_eff,
        "clipping_conservation_ok": conservation_ok,
    }


# ---------------------------------------------------------------------------
# 4. PV Fault Diagnostics (clipping, string outage, soiling drift, normal)
# ---------------------------------------------------------------------------
def diagnose_pv_faults(payload: dict[str, Any]) -> dict[str, Any]:
    """Classify PV operating faults from daytime measured vs expected AC power.

    Filters daytime intervals where ``poa >= min_irradiance_w_m2`` (default
    100.0 W/m^2) and compares measured AC power against temperature-corrected
    expected AC power ``P_0 * (G_POA / G_STC) * f_temp * nominal_pr`` to detect:
    - ``inverter_clipping``: measured output flat-topped near
      ``inverter_ac_rated_kw`` while expected power exceeds rated capacity.
    - ``string_outage``: sustained performance shortfall >= threshold (default
      20%) across consecutive non-clipped daytime intervals (either a constant
      whole-window deficit or an abrupt step drop).
    - ``soiling_drift``: gradual monotonic downward performance drift from the
      first half to the second half of non-clipped daytime intervals.
    - ``normal``: no fault triggered.

    Args:
        payload: Dict with keys:
            - ``poa_irradiance_w_m2`` (Sequence[float]): POA irradiance in W/m^2.
            - ``measured_ac_power_kw`` OR ``ac_power_kw`` OR ``ac_energy_kwh``
              (Sequence[float]): Measured AC output (>= 0).
            - ``p0_kwp`` (float): Installed STC DC array rating in kWp (> 0).
            - ``dt_hours`` (float): Interval duration in hours (> 0).
            - ``ambient_temp_c`` (Sequence[float]): Ambient temperature in degC.
            - ``wind_speed_m_s`` (Sequence[float], optional): Wind speed in m/s.
            - ``u0``, ``u1``, ``gamma_per_c``, ``t_ref_c`` (float, optional):
              Faiman thermal model parameters.
            - ``g_stc_w_m2`` (float, optional): Reference irradiance (W/m^2).
            - ``nominal_pr`` (float, optional): Expected non-thermal PR in (0, 1].
              Default 0.85.
            - ``min_irradiance_w_m2`` (float, optional): Daytime POA cutoff in
              W/m^2 (>= 0). Default 100.0.
            - ``inverter_ac_rated_kw`` (float, optional): Rated AC cap in kW (> 0)
              required for clipping detection.
            - ``clipping_tolerance_fraction`` (float, optional): Band around
              ``inverter_ac_rated_kw`` in [0, 0.5]. Default 0.03.
            - ``min_clipped_intervals`` (int, optional): Minimum clipped daytime
              intervals to flag ``inverter_clipping``. Default 1.
            - ``string_outage_drop_threshold`` (float, optional): Fractional drop
              in (0, 1) triggering outage detection. Default 0.20.
            - ``string_outage_min_consecutive`` (int, optional): Minimum
              consecutive dropped daytime intervals. Default 3.
            - ``soiling_drop_threshold`` (float, optional): Minimum first-to-
              second-half performance-index drop in (0, 1). Default 0.05.
            - ``anomaly_threshold`` (float, optional): Per-interval shortfall
              fraction in (0, 1) recorded in ``interval_pr_anomalies``. Default 0.10.

    Returns:
        Dict with ``fault_flags``, ``primary_diagnosis``, ``expected_energy_kwh``,
        ``measured_energy_kwh``, ``unexplained_loss_kwh``,
        ``clipping_explained_loss_kwh``, ``daytime_intervals``,
        ``first_half_performance_index``, ``second_half_performance_index``,
        ``pr_drift_slope_per_interval``, and ``interval_pr_anomalies``.
    """
    data = _require_mapping(payload)
    p0_kwp = _parse_required_float(data, "p0_kwp", min_value=0.0, min_exclusive=True)
    dt_hours = _parse_required_float(
        data, "dt_hours", min_value=0.0, min_exclusive=True
    )
    g_stc = _parse_optional_float(
        data, "g_stc_w_m2", _DEFAULT_G_STC_W_M2, min_value=0.0, min_exclusive=True
    )
    nominal_pr = _parse_optional_float(
        data,
        "nominal_pr",
        _DEFAULT_NOMINAL_PR,
        min_value=0.0,
        min_exclusive=True,
        max_value=1.0,
    )
    min_irradiance = _parse_optional_float(
        data,
        "min_irradiance_w_m2",
        _DEFAULT_MIN_IRRADIANCE_W_M2,
        min_value=0.0,
    )
    clip_tol = _parse_optional_float(
        data,
        "clipping_tolerance_fraction",
        _DEFAULT_CLIPPING_TOLERANCE,
        min_value=0.0,
        max_value=0.5,
    )
    raw_min_clipped = data.get("min_clipped_intervals")
    min_clipped_intervals = (
        _DEFAULT_MIN_CLIPPED_INTERVALS
        if raw_min_clipped is None
        else _parse_positive_int(raw_min_clipped, "min_clipped_intervals")
    )
    outage_drop = _parse_optional_float(
        data,
        "string_outage_drop_threshold",
        _DEFAULT_STRING_OUTAGE_DROP,
        min_value=0.0,
        min_exclusive=True,
        max_value=1.0,
        max_exclusive=True,
    )
    raw_min_consec = data.get("string_outage_min_consecutive")
    outage_min_consec = (
        _DEFAULT_STRING_OUTAGE_MIN_CONSECUTIVE
        if raw_min_consec is None
        else _parse_positive_int(raw_min_consec, "string_outage_min_consecutive")
    )
    soiling_drop = _parse_optional_float(
        data,
        "soiling_drop_threshold",
        _DEFAULT_SOILING_DROP,
        min_value=0.0,
        min_exclusive=True,
        max_value=1.0,
        max_exclusive=True,
    )
    anomaly_threshold = _parse_optional_float(
        data,
        "anomaly_threshold",
        _DEFAULT_ANOMALY_THRESHOLD,
        min_value=0.0,
        min_exclusive=True,
        max_value=1.0,
        max_exclusive=True,
    )

    raw_rated = data.get("inverter_ac_rated_kw")
    rated_ac_kw: float | None = None
    if raw_rated is not None:
        rated_ac_kw = _parse_finite_float(raw_rated, "inverter_ac_rated_kw")
        _check_bounds(
            rated_ac_kw,
            "inverter_ac_rated_kw",
            min_value=0.0,
            min_exclusive=True,
        )

    faiman = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": data.get("poa_irradiance_w_m2"),
            "ambient_temp_c": data.get("ambient_temp_c"),
            "wind_speed_m_s": data.get("wind_speed_m_s"),
            "u0": data.get("u0"),
            "u1": data.get("u1"),
            "gamma_per_c": data.get("gamma_per_c"),
            "t_ref_c": data.get("t_ref_c"),
        }
    )
    poa = _parse_float_sequence(
        data["poa_irradiance_w_m2"], "poa_irradiance_w_m2", min_value=0.0
    )
    n_steps = len(poa)
    _, measured_power = _resolve_ac_energy_and_power(
        data, n_steps=n_steps, dt_hours=dt_hours, allow_measured_alias=True
    )
    f_temp: list[float] = faiman["thermal_derating_factor"]

    expected_daytime_kwh_terms: list[float] = []
    expected_after_clip_kwh_terms: list[float] = []
    measured_daytime_kwh_terms: list[float] = []
    clipping_explained_kwh_terms: list[float] = []

    non_clipped_ratios: list[float] = []
    anomalies: list[dict[str, Any]] = []
    clipped_count = 0
    daytime_count = 0

    for idx, (g_poa, p_meas, ft) in enumerate(zip(poa, measured_power, f_temp)):
        if g_poa < min_irradiance:
            continue
        p_exp = p0_kwp * (g_poa / g_stc) * ft * nominal_pr
        if p_exp <= 0.0:
            continue

        daytime_count += 1
        expected_daytime_kwh_terms.append(p_exp * dt_hours)
        measured_daytime_kwh_terms.append(p_meas * dt_hours)

        p_exp_capped = min(p_exp, rated_ac_kw) if rated_ac_kw is not None else p_exp
        expected_after_clip_kwh_terms.append(p_exp_capped * dt_hours)

        is_clipped = False
        if rated_ac_kw is not None:
            expected_exceeds_rated = p_exp > rated_ac_kw * (1.0 + 1e-6)
            measured_at_rail = abs(p_meas - rated_ac_kw) <= clip_tol * rated_ac_kw
            if expected_exceeds_rated and measured_at_rail:
                is_clipped = True
                clipped_count += 1
                clipping_explained_kwh_terms.append(
                    max(0.0, p_exp - rated_ac_kw) * dt_hours
                )
                anomalies.append(
                    {
                        "interval_index": idx,
                        "poa_irradiance_w_m2": g_poa,
                        "expected_ac_power_kw": p_exp,
                        "measured_ac_power_kw": p_meas,
                        "performance_index": p_meas / p_exp,
                        "anomaly_type": "inverter_clipping",
                    }
                )

        if not is_clipped:
            perf_idx = p_meas / p_exp_capped
            non_clipped_ratios.append(perf_idx)
            if perf_idx <= 1.0 - anomaly_threshold:
                anomalies.append(
                    {
                        "interval_index": idx,
                        "poa_irradiance_w_m2": g_poa,
                        "expected_ac_power_kw": p_exp,
                        "measured_ac_power_kw": p_meas,
                        "performance_index": perf_idx,
                        "anomaly_type": "underperformance",
                    }
                )

    expected_energy_kwh = math.fsum(expected_daytime_kwh_terms)
    expected_after_clip_kwh = math.fsum(expected_after_clip_kwh_terms)
    measured_energy_kwh = math.fsum(measured_daytime_kwh_terms)
    clipping_explained_kwh = math.fsum(clipping_explained_kwh_terms)
    unexplained_loss_kwh = max(0.0, expected_after_clip_kwh - measured_energy_kwh)

    fault_flags: list[str] = []
    if rated_ac_kw is not None and clipped_count >= min_clipped_intervals:
        fault_flags.append("inverter_clipping")

    m = len(non_clipped_ratios)
    first_half_pi: float | None = None
    second_half_pi: float | None = None
    drift_slope: float | None = None
    is_soiling = False
    is_string_outage = False

    if m >= 2:
        mid = m // 2
        first_half = non_clipped_ratios[:mid]
        second_half = non_clipped_ratios[mid:]
        first_half_pi = math.fsum(first_half) / len(first_half)
        second_half_pi = math.fsum(second_half) / len(second_half)
        drift_slope = _ols_slope(non_clipped_ratios)

        max_adj_drop = max(
            non_clipped_ratios[i] - non_clipped_ratios[i + 1] for i in range(m - 1)
        )

        # Soiling drift: gradual monotonic downward slope from first half to second half
        if m >= 4:
            q1, q2, q3, q4 = _quartile_means(non_clipped_ratios)
            half_drop = first_half_pi - second_half_pi
            quartile_tol = 0.015
            monotonic_quartiles = (
                q1 >= q2 - quartile_tol
                and q2 >= q3 - quartile_tol
                and q3 >= q4 - quartile_tol
                and (q1 - q4) >= soiling_drop
            )
            positive_transitions = 0
            for diff in (q1 - q2, q2 - q3, q3 - q4):
                if diff > 0.005:
                    positive_transitions += 1
            no_abrupt_step = max_adj_drop < outage_drop
            if (
                half_drop >= soiling_drop
                and drift_slope < 0.0
                and monotonic_quartiles
                and positive_transitions >= 2
                and no_abrupt_step
            ):
                is_soiling = True

    if m >= 1:
        outage_cutoff = 1.0 - outage_drop
        max_run = 0
        cur_run = 0
        for ratio in non_clipped_ratios:
            if ratio <= outage_cutoff:
                cur_run += 1
                if cur_run > max_run:
                    max_run = cur_run
            else:
                cur_run = 0

        if max_run >= outage_min_consec:
            if not is_soiling:
                is_string_outage = True
            else:
                # Combined outage + soiling: only flag outage as well if the
                # array already began in an outage deficit or had a sharp step.
                q1_start = (
                    _quartile_means(non_clipped_ratios)[0]
                    if m >= 4
                    else non_clipped_ratios[0]
                )
                max_step = (
                    max(
                        non_clipped_ratios[i] - non_clipped_ratios[i + 1]
                        for i in range(m - 1)
                    )
                    if m >= 2
                    else 0.0
                )
                if q1_start <= outage_cutoff or max_step >= outage_drop * 0.75:
                    is_string_outage = True

    if is_string_outage:
        fault_flags.append("string_outage")
    if is_soiling:
        fault_flags.append("soiling_drift")

    if "string_outage" in fault_flags:
        primary_diagnosis = "string_outage"
    elif "inverter_clipping" in fault_flags:
        primary_diagnosis = "inverter_clipping"
    elif "soiling_drift" in fault_flags:
        primary_diagnosis = "soiling_drift"
    else:
        primary_diagnosis = "normal"

    return {
        "fault_flags": fault_flags,
        "primary_diagnosis": primary_diagnosis,
        "expected_energy_kwh": expected_energy_kwh,
        "measured_energy_kwh": measured_energy_kwh,
        "unexplained_loss_kwh": unexplained_loss_kwh,
        "clipping_explained_loss_kwh": clipping_explained_kwh,
        "daytime_intervals": daytime_count,
        "first_half_performance_index": first_half_pi,
        "second_half_performance_index": second_half_pi,
        "pr_drift_slope_per_interval": drift_slope,
        "interval_pr_anomalies": anomalies,
    }


# ---------------------------------------------------------------------------
# 5. Unified PV Performance & Diagnostics Orchestrator
# ---------------------------------------------------------------------------
def evaluate_pv_performance(payload: dict[str, Any]) -> dict[str, Any]:
    """Run end-to-end Faiman thermal, IEC 61724-1 PR, clipping, and fault analysis.

    Orchestrates:
    1. ``compute_faiman_cell_temperature``
    2. ``compute_iec61724_yields_and_pr``
    3. ``compute_inverter_clipping`` (when ``inverter_ac_rated_kw`` is provided)
    4. ``diagnose_pv_faults``
    5. Reconciliation receipt verifying yield, energy, and clipping conservation.

    Args:
        payload: Unified dict containing POA irradiance, ambient temperature,
            AC generation (``ac_energy_kwh``, ``ac_power_kw``, or
            ``measured_ac_power_kw``), ``p0_kwp``, ``dt_hours``, and optional
            DC generation, wind speed, inverter rating/efficiency, thermal
            parameters, and fault-detection thresholds.

    Returns:
        Dict with keys ``faiman``, ``iec61724``, ``clipping``, ``diagnostics``,
        and ``reconciliation``.
    """
    data = _require_mapping(payload)
    if "poa_irradiance_w_m2" not in data:
        raise ValueError("Missing required parameter 'poa_irradiance_w_m2'.")

    poa = _parse_float_sequence(
        data["poa_irradiance_w_m2"], "poa_irradiance_w_m2", min_value=0.0
    )
    n_steps = len(poa)
    p0_kwp = _parse_required_float(data, "p0_kwp", min_value=0.0, min_exclusive=True)
    dt_hours = _parse_required_float(
        data, "dt_hours", min_value=0.0, min_exclusive=True
    )
    inv_eff = _parse_optional_float(
        data,
        "inverter_efficiency",
        _DEFAULT_INVERTER_EFFICIENCY,
        min_value=0.0,
        min_exclusive=True,
        max_value=1.0,
    )

    ac_energy, ac_power = _resolve_ac_energy_and_power(
        data, n_steps=n_steps, dt_hours=dt_hours, allow_measured_alias=True
    )

    # 1. Faiman thermal model
    faiman = compute_faiman_cell_temperature(
        {
            "poa_irradiance_w_m2": poa,
            "ambient_temp_c": data.get("ambient_temp_c"),
            "wind_speed_m_s": data.get("wind_speed_m_s"),
            "u0": data.get("u0"),
            "u1": data.get("u1"),
            "gamma_per_c": data.get("gamma_per_c"),
            "t_ref_c": data.get("t_ref_c"),
        }
    )

    # 2. IEC 61724-1 yields & performance ratios
    iec_payload: dict[str, Any] = {
        "poa_irradiance_w_m2": poa,
        "ac_energy_kwh": ac_energy,
        "p0_kwp": p0_kwp,
        "dt_hours": dt_hours,
        "ambient_temp_c": data.get("ambient_temp_c"),
        "wind_speed_m_s": data.get("wind_speed_m_s"),
        "u0": data.get("u0"),
        "u1": data.get("u1"),
        "gamma_per_c": data.get("gamma_per_c"),
        "t_ref_c": data.get("t_ref_c"),
        "g_stc_w_m2": data.get("g_stc_w_m2"),
        "inverter_efficiency": inv_eff,
        "annual_avg_cell_temp_c": data.get("annual_avg_cell_temp_c"),
    }
    if data.get("dc_energy_kwh") is not None:
        iec_payload["dc_energy_kwh"] = data["dc_energy_kwh"]
    if data.get("dc_power_kw") is not None:
        iec_payload["dc_power_kw"] = data["dc_power_kw"]

    iec61724 = compute_iec61724_yields_and_pr(iec_payload)

    # 3. Inverter clipping (when inverter_ac_rated_kw is supplied)
    clipping: dict[str, Any] | None = None
    if data.get("inverter_ac_rated_kw") is not None:
        raw_dc_power = data.get("dc_power_kw")
        raw_dc_energy = data.get("dc_energy_kwh")
        if raw_dc_power is not None:
            dc_power_for_clip: list[float] = _parse_float_sequence(
                raw_dc_power, "dc_power_kw", expected_len=n_steps, min_value=0.0
            )
        elif raw_dc_energy is not None:
            dc_e = _parse_float_sequence(
                raw_dc_energy,
                "dc_energy_kwh",
                expected_len=n_steps,
                min_value=0.0,
            )
            dc_power_for_clip = [e / dt_hours for e in dc_e]
        else:
            g_stc = _parse_optional_float(
                data,
                "g_stc_w_m2",
                _DEFAULT_G_STC_W_M2,
                min_value=0.0,
                min_exclusive=True,
            )
            nominal_pr = _parse_optional_float(
                data,
                "nominal_pr",
                _DEFAULT_NOMINAL_PR,
                min_value=0.0,
                min_exclusive=True,
                max_value=1.0,
            )
            f_temp: list[float] = faiman["thermal_derating_factor"]
            dc_power_for_clip = [
                p0_kwp * (g / g_stc) * ft * nominal_pr / inv_eff
                for g, ft in zip(poa, f_temp)
            ]

        clipping = compute_inverter_clipping(
            {
                "dc_power_kw": dc_power_for_clip,
                "inverter_ac_rated_kw": data["inverter_ac_rated_kw"],
                "inverter_efficiency": inv_eff,
                "dt_hours": dt_hours,
                "p0_kwp": p0_kwp,
            }
        )

    # 4. Fault diagnostics
    diag_payload: dict[str, Any] = {
        "poa_irradiance_w_m2": poa,
        "measured_ac_power_kw": ac_power,
        "p0_kwp": p0_kwp,
        "dt_hours": dt_hours,
        "ambient_temp_c": data.get("ambient_temp_c"),
        "wind_speed_m_s": data.get("wind_speed_m_s"),
        "u0": data.get("u0"),
        "u1": data.get("u1"),
        "gamma_per_c": data.get("gamma_per_c"),
        "t_ref_c": data.get("t_ref_c"),
        "g_stc_w_m2": data.get("g_stc_w_m2"),
        "nominal_pr": data.get("nominal_pr"),
        "min_irradiance_w_m2": data.get("min_irradiance_w_m2"),
        "inverter_ac_rated_kw": data.get("inverter_ac_rated_kw"),
        "clipping_tolerance_fraction": data.get("clipping_tolerance_fraction"),
        "min_clipped_intervals": data.get("min_clipped_intervals"),
        "string_outage_drop_threshold": data.get("string_outage_drop_threshold"),
        "string_outage_min_consecutive": data.get("string_outage_min_consecutive"),
        "soiling_drop_threshold": data.get("soiling_drop_threshold"),
        "anomaly_threshold": data.get("anomaly_threshold"),
    }
    diagnostics = diagnose_pv_faults(diag_payload)

    # 5. Reconciliation receipt
    ac_total = iec61724["ac_energy_kwh_total"]
    dc_total = iec61724["dc_energy_kwh_total"]
    ac_energy_reconciled = _scaled_isclose(
        ac_total, iec61724["final_yield_h"] * p0_kwp, scale=max(1.0, ac_total)
    )
    dc_energy_reconciled = _scaled_isclose(
        dc_total, iec61724["array_yield_h"] * p0_kwp, scale=max(1.0, dc_total)
    )
    yield_ok: bool = bool(iec61724["yield_conservation_ok"])
    clip_ok: bool = (
        bool(clipping["clipping_conservation_ok"]) if clipping is not None else True
    )
    all_checks_passed = (
        yield_ok and clip_ok and ac_energy_reconciled and dc_energy_reconciled
    )

    reconciliation: dict[str, Any] = {
        "yield_conservation_ok": yield_ok,
        "yield_conservation_residual_h": iec61724["yield_conservation_residual_h"],
        "clipping_conservation_ok": clip_ok,
        "ac_energy_reconciled": ac_energy_reconciled,
        "dc_energy_reconciled": dc_energy_reconciled,
        "all_checks_passed": all_checks_passed,
        "horizon_steps": n_steps,
        "dt_hours": dt_hours,
        "total_hours": n_steps * dt_hours,
    }

    return {
        "faiman": faiman,
        "iec61724": iec61724,
        "clipping": clipping,
        "diagnostics": diagnostics,
        "reconciliation": reconciliation,
    }
