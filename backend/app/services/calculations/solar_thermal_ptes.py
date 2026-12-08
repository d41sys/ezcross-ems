"""ISO 9806 solar thermal collector field and stratified Pit Thermal Energy Storage (PTES).

Pure stdlib-only calculation module for large-scale solar district heating (SDH)
with seasonal Pit Thermal Energy Storage, temperature-dependent booster heat pumps,
and backup boilers / district heat grids.

Key subsystems:
1. ISO 9806 solar thermal collector field physics with ASHRAE b0, Ambrosetti,
   and biaxial Incidence Angle Modifiers (IAM), stagnation/overheat clipping,
   and collector loop pumping electricity.
2. N-layer stratified inverted-truncated-pyramid PTES thermal model (top lid,
   sloped sidewalls, bottom ground UA losses, inter-layer conduction/eddy mixing,
   and optional enthalpy-conserving buoyancy inversion mixing) integrated with
   an unconditionally stable Van Loan / Pade [6/6] matrix exponential.
3. Unconditionally stable exact optimal seasonal dispatch via Backward Slope
   Trick DP + Forward Primal Rollout (contractive slope scaling and contractive
   forward rollout with zero /alpha blowup, zero slope overflow, and unified
   handling of alpha == 0 and subnormal alpha < 1e-300), compared against a
   solar-first greedy baseline under the identical forward-intersected terminal
   feasibility envelope.
4. Seasonal solar fraction, PTES seasonal utilization efficiency, LCOH
   (EUR/MWh_th), CO2 savings vs gas boiler baseline, and exact energy balance.

All functions are side-effect free (no DB, network, or file I/O), accept and
return plain Python dicts (without mutating caller inputs), and use math.fsum
for every summation.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

# ---------------------------------------------------------------------------
# Module-level physical & default constants
# ---------------------------------------------------------------------------
_DEFAULT_WATER_DENSITY_KG_M3 = 980.0
_DEFAULT_WATER_CP_J_KG_K = 4186.0
_DEFAULT_WATER_CONDUCTIVITY_W_M_K = 0.64
_DEFAULT_EDDY_CONDUCTIVITY_W_M_K = 0.36

_DEFAULT_ETA0 = 0.80
_DEFAULT_A1_W_M2_K = 2.50
_DEFAULT_A2_W_M2_K2 = 0.008
_DEFAULT_IAM_B0 = 0.15
_DEFAULT_AMBROSETTI_R = 3.5
_DEFAULT_DIFFUSE_IAM = 0.90
_DEFAULT_MAX_OPERATING_TEMP_C = 105.0
_DEFAULT_PUMP_ELECTRIC_FRACTION = 0.015
_DEFAULT_PUMP_SPECIFIC_POWER_W_M2 = 0.0

_DEFAULT_PTES_DEPTH_M = 15.0
_DEFAULT_PTES_SLOPE_DEG = 30.0
_DEFAULT_PTES_LAYERS = 6
_DEFAULT_U_LID_W_M2_K = 0.15
_DEFAULT_U_SIDE_W_M2_K = 0.25
_DEFAULT_U_BOT_W_M2_K = 0.20
_DEFAULT_T_MIN_C = 35.0
_DEFAULT_T_MAX_C = 90.0
_DEFAULT_GROUND_TEMP_C = 10.0

_DEFAULT_CARNOT_EFFICIENCY = 0.50
_DEFAULT_HP_MIN_COP = 1.5
_DEFAULT_HP_MAX_COP = 6.5

_DEFAULT_GAS_BOILER_EFFICIENCY = 0.90
_DEFAULT_GAS_EMISSION_FACTOR_KG_KWH = 0.202
_DEFAULT_GRID_EMISSION_FACTOR_KG_KWH = 0.250
_DEFAULT_DISCOUNT_RATE = 0.05
_DEFAULT_LIFETIME_YEARS = 25

_ALPHA_ZERO_THRESHOLD = 1e-300
# Cost per kWh of standby offset loss waived at a SoC bound (store held at its floor or
# ceiling). Far above any heat price, so the waiver is used only when no dispatch can
# cover the loss.
_STANDBY_WAIVER_PENALTY_EUR_PER_KWH = 1e6
_LAZY_PUSH_THRESHOLD = 1e-100
_SECONDS_PER_HOUR = 3600.0
_JOULES_PER_KWH = 3_600_000.0
_HOURS_PER_YEAR = 8760.0

# Pade [6/6] numerator/denominator coefficients for exp(X): c_k = (12-k)!*6! / (12!*k!*(6-k)!)
_PADE6_C: tuple[float, ...] = tuple(
    math.factorial(12 - k)
    * math.factorial(6)
    / (math.factorial(12) * math.factorial(k) * math.factorial(6 - k))
    for k in range(7)
)


# ---------------------------------------------------------------------------
# Small validation & scalar/series extraction helpers
# ---------------------------------------------------------------------------
def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    out = float(value)
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_series(
    value: float | int | Sequence[float | int],
    length: int,
    name: str,
) -> list[float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        scalar = _require_finite_float(value, name)
        return [scalar] * length
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if len(value) != length:
            raise ValueError(
                f"{name} length ({len(value)}) must match horizon length ({length})"
            )
        return [_require_finite_float(v, f"{name}[{i}]") for i, v in enumerate(value)]
    raise ValueError(f"{name} must be a number or sequence of length {length}")


def _interpolate_table(angle_deg: float, table: Sequence[tuple[float, float]]) -> float:
    if not table:
        raise ValueError("IAM lookup table must not be empty")
    pts = sorted(
        (_require_finite_float(a, "iam_angle"), _require_finite_float(k, "iam_value"))
        for a, k in table
    )
    if angle_deg <= pts[0][0]:
        return max(0.0, pts[0][1])
    if angle_deg >= pts[-1][0]:
        return max(0.0, pts[-1][1])
    for idx in range(len(pts) - 1):
        a0, k0 = pts[idx]
        a1, k1 = pts[idx + 1]
        if a0 <= angle_deg <= a1:
            if a1 == a0:
                return max(0.0, k0)
            frac = (angle_deg - a0) / (a1 - a0)
            return max(0.0, k0 + frac * (k1 - k0))
    return 0.0


# ---------------------------------------------------------------------------
# Subsystem 1: ISO 9806 Solar Thermal Collector Field Physics
# ---------------------------------------------------------------------------
def calculate_iam(
    incidence_angle_deg: float,
    *,
    model: str = "ashrae",
    b0: float = _DEFAULT_IAM_B0,
    ambrosetti_r: float = _DEFAULT_AMBROSETTI_R,
    longitudinal_angle_deg: float | None = None,
    transversal_angle_deg: float | None = None,
    b0_longitudinal: float | None = None,
    b0_transversal: float | None = None,
    iam_table_longitudinal: Sequence[tuple[float, float]] | None = None,
    iam_table_transversal: Sequence[tuple[float, float]] | None = None,
) -> float:
    """Compute ISO 9806 Incidence Angle Modifier K_theta(theta) in [0, inf).

    Args:
        incidence_angle_deg: Solar incidence angle from collector normal (deg).
        model: One of "ashrae", "ambrosetti", or "biaxial".
        b0: ASHRAE incidence angle modifier coefficient (dimensionless, >= 0).
        ambrosetti_r: Ambrosetti exponent r > 0 (dimensionless).
        longitudinal_angle_deg: Longitudinal angle for biaxial model (deg).
        transversal_angle_deg: Transversal angle for biaxial model (deg).
        b0_longitudinal: Longitudinal ASHRAE b0 for biaxial fallback.
        b0_transversal: Transversal ASHRAE b0 for biaxial fallback.
        iam_table_longitudinal: Optional (angle_deg, K_L) lookup points.
        iam_table_transversal: Optional (angle_deg, K_T) lookup points.

    Returns:
        Incidence angle modifier K_theta >= 0.0 (dimensionless).
    """
    theta = abs(_require_finite_float(incidence_angle_deg, "incidence_angle_deg"))
    if theta >= 90.0:
        return 0.0

    mode = model.lower().strip()
    if mode == "ashrae":
        b0_val = _require_finite_float(b0, "b0")
        if b0_val < 0.0:
            raise ValueError("b0 must be >= 0")
        cos_t = math.cos(math.radians(theta))
        if cos_t <= 1e-12:
            return 0.0
        return max(0.0, 1.0 - b0_val * (1.0 / cos_t - 1.0))

    if mode == "ambrosetti":
        r_val = _require_finite_float(ambrosetti_r, "ambrosetti_r")
        if r_val <= 0.0:
            raise ValueError("ambrosetti_r must be > 0")
        tan_half = math.tan(math.radians(theta) * 0.5)
        return max(0.0, 1.0 - math.pow(tan_half, r_val))

    if mode == "biaxial":
        theta_l = (
            abs(_require_finite_float(longitudinal_angle_deg, "longitudinal_angle_deg"))
            if longitudinal_angle_deg is not None
            else theta
        )
        theta_t = (
            abs(_require_finite_float(transversal_angle_deg, "transversal_angle_deg"))
            if transversal_angle_deg is not None
            else theta
        )
        if theta_l >= 90.0 or theta_t >= 90.0:
            return 0.0

        if iam_table_longitudinal is not None:
            k_l = _interpolate_table(theta_l, iam_table_longitudinal)
        else:
            b0_l = b0 if b0_longitudinal is None else b0_longitudinal
            k_l = calculate_iam(theta_l, model="ashrae", b0=b0_l)

        if iam_table_transversal is not None:
            k_t = _interpolate_table(theta_t, iam_table_transversal)
        else:
            b0_t = b0 if b0_transversal is None else b0_transversal
            k_t = calculate_iam(theta_t, model="ashrae", b0=b0_t)

        return max(0.0, k_l * k_t)

    raise ValueError(
        f"Unsupported iam_model {model!r}; expected 'ashrae', 'ambrosetti', or 'biaxial'"
    )


def calculate_solar_collector_field(params: Mapping[str, Any]) -> dict[str, Any]:
    """Calculate ISO 9806 solar thermal collector field yield, clipping, and pumping.

    Computes useful solar thermal power per timestep:
        q_col = max(0, eta0 * G_eff - a1 * dT - a2 * dT^2) * A_col / 1000  [kW_th]
    where G_eff = K_theta(theta) * G_t (or K_theta * G_beam + K_d * G_diffuse),
    dT = T_m - T_a, with stagnation/overheat clipping and collector loop pumping
    electricity.

    Args:
        params: Input configuration dict with keys:
            - collector_area_m2 (float, >= 0): Gross/aperture collector area (m^2).
            - poa_irradiance_w_m2 (Sequence[float]): Plane-of-array irradiance G_t (W/m^2).
              Alternatively provide both poa_beam_w_m2 and poa_diffuse_w_m2.
            - ambient_temp_c (float | Sequence[float]): Ambient air temperature T_a (degC).
            - mean_fluid_temp_c (float | Sequence[float]): Mean collector fluid T_m (degC).
            - incidence_angle_deg (float | Sequence[float], optional): Incidence angle (deg, default 0).
            - dt_hours (float, optional): Timestep duration (h, default 1.0).
            - eta0 (float, optional): Zero-loss efficiency (default 0.80).
            - a1_w_m2_k (float, optional): Linear heat loss coeff (W/(m^2*K), default 2.50).
            - a2_w_m2_k2 (float, optional): Quadratic heat loss coeff (W/(m^2*K^2), default 0.008).
            - iam_model (str, optional): "ashrae" | "ambrosetti" | "biaxial".
            - iam_b0 (float, optional): ASHRAE b0 coefficient (default 0.15).
            - ambrosetti_r (float, optional): Ambrosetti exponent (default 3.5).
            - diffuse_iam (float, optional): Diffuse IAM K_d (default 0.90).
            - max_operating_temp_c (float, optional): Stagnation cutoff temperature (degC, default 105).
            - max_collector_power_kw (float | None, optional): Optional field thermal cap (kW_th).
            - pump_electric_fraction (float, optional): Variable pump kW_e per kW_th (default 0.015).
            - pump_specific_power_w_m2 (float, optional): Fixed active pump W_e/m^2 (default 0.0).

    Returns:
        Dict with per-step thermal power, IAM, clipping, efficiency, pump power,
        and aggregated totals.
    """
    area_m2 = _require_finite_float(params["collector_area_m2"], "collector_area_m2")
    if area_m2 < 0.0:
        raise ValueError("collector_area_m2 must be >= 0")

    dt_hours = _require_finite_float(params.get("dt_hours", 1.0), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("dt_hours must be > 0")

    eta0 = _require_finite_float(params.get("eta0", _DEFAULT_ETA0), "eta0")
    a1 = _require_finite_float(params.get("a1_w_m2_k", _DEFAULT_A1_W_M2_K), "a1_w_m2_k")
    a2 = _require_finite_float(
        params.get("a2_w_m2_k2", _DEFAULT_A2_W_M2_K2), "a2_w_m2_k2"
    )
    if eta0 < 0.0 or a1 < 0.0 or a2 < 0.0:
        raise ValueError("eta0, a1_w_m2_k, and a2_w_m2_k2 must be >= 0")

    use_split = "poa_beam_w_m2" in params and "poa_diffuse_w_m2" in params
    if use_split:
        raw_beam = params["poa_beam_w_m2"]
        raw_diff = params["poa_diffuse_w_m2"]
        if not isinstance(raw_beam, Sequence) or isinstance(raw_beam, (str, bytes)):
            raise ValueError("poa_beam_w_m2 must be a sequence")
        n_steps = len(raw_beam)
        if n_steps == 0:
            raise ValueError("Irradiance series must not be empty")
        g_beam = _as_series(raw_beam, n_steps, "poa_beam_w_m2")
        g_diff = _as_series(raw_diff, n_steps, "poa_diffuse_w_m2")
        g_total = [max(0.0, b) + max(0.0, d) for b, d in zip(g_beam, g_diff)]
    else:
        raw_gt = params["poa_irradiance_w_m2"]
        if not isinstance(raw_gt, Sequence) or isinstance(raw_gt, (str, bytes)):
            raise ValueError("poa_irradiance_w_m2 must be a sequence")
        n_steps = len(raw_gt)
        if n_steps == 0:
            raise ValueError("poa_irradiance_w_m2 must not be empty")
        g_total = [
            max(0.0, v) for v in _as_series(raw_gt, n_steps, "poa_irradiance_w_m2")
        ]
        g_beam = []
        g_diff = []

    t_amb = _as_series(params["ambient_temp_c"], n_steps, "ambient_temp_c")
    t_mean = _as_series(params["mean_fluid_temp_c"], n_steps, "mean_fluid_temp_c")
    theta_deg = _as_series(
        params.get("incidence_angle_deg", 0.0), n_steps, "incidence_angle_deg"
    )

    iam_model = str(params.get("iam_model", "ashrae"))
    iam_b0 = _require_finite_float(params.get("iam_b0", _DEFAULT_IAM_B0), "iam_b0")
    ambrosetti_r = _require_finite_float(
        params.get("ambrosetti_r", _DEFAULT_AMBROSETTI_R), "ambrosetti_r"
    )
    diffuse_iam = _require_finite_float(
        params.get("diffuse_iam", _DEFAULT_DIFFUSE_IAM), "diffuse_iam"
    )
    if diffuse_iam < 0.0:
        raise ValueError("diffuse_iam must be >= 0")

    theta_l_series = (
        _as_series(params["longitudinal_angle_deg"], n_steps, "longitudinal_angle_deg")
        if "longitudinal_angle_deg" in params
        and params["longitudinal_angle_deg"] is not None
        else None
    )
    theta_t_series = (
        _as_series(params["transversal_angle_deg"], n_steps, "transversal_angle_deg")
        if "transversal_angle_deg" in params
        and params["transversal_angle_deg"] is not None
        else None
    )
    b0_l = (
        _require_finite_float(params["iam_b0_longitudinal"], "iam_b0_longitudinal")
        if params.get("iam_b0_longitudinal") is not None
        else None
    )
    b0_t = (
        _require_finite_float(params["iam_b0_transversal"], "iam_b0_transversal")
        if params.get("iam_b0_transversal") is not None
        else None
    )
    table_l = params.get("iam_table_longitudinal")
    table_t = params.get("iam_table_transversal")

    max_op_temp_c = _require_finite_float(
        params.get("max_operating_temp_c", _DEFAULT_MAX_OPERATING_TEMP_C),
        "max_operating_temp_c",
    )
    max_col_kw_raw = params.get("max_collector_power_kw")
    max_col_kw = (
        _require_finite_float(max_col_kw_raw, "max_collector_power_kw")
        if max_col_kw_raw is not None
        else None
    )
    if max_col_kw is not None and max_col_kw < 0.0:
        raise ValueError("max_collector_power_kw must be >= 0")

    pump_elec_frac = _require_finite_float(
        params.get("pump_electric_fraction", _DEFAULT_PUMP_ELECTRIC_FRACTION),
        "pump_electric_fraction",
    )
    pump_spec_w_m2 = _require_finite_float(
        params.get("pump_specific_power_w_m2", _DEFAULT_PUMP_SPECIFIC_POWER_W_M2),
        "pump_specific_power_w_m2",
    )
    if pump_elec_frac < 0.0 or pump_spec_w_m2 < 0.0:
        raise ValueError(
            "pump_electric_fraction and pump_specific_power_w_m2 must be >= 0"
        )

    useful_kw: list[float] = []
    eff_irrad: list[float] = []
    iam_list: list[float] = []
    clipped_kw: list[float] = []
    efficiency_list: list[float] = []
    pump_kw: list[float] = []
    stagnation_steps = 0

    for t in range(n_steps):
        k_theta = calculate_iam(
            theta_deg[t],
            model=iam_model,
            b0=iam_b0,
            ambrosetti_r=ambrosetti_r,
            longitudinal_angle_deg=None
            if theta_l_series is None
            else theta_l_series[t],
            transversal_angle_deg=None if theta_t_series is None else theta_t_series[t],
            b0_longitudinal=b0_l,
            b0_transversal=b0_t,
            iam_table_longitudinal=table_l,
            iam_table_transversal=table_t,
        )
        if use_split:
            g_eff = k_theta * max(0.0, g_beam[t]) + diffuse_iam * max(0.0, g_diff[t])
        else:
            g_eff = k_theta * g_total[t]

        dt_temp = t_mean[t] - t_amb[t]
        q_spec_w_m2 = max(0.0, eta0 * g_eff - a1 * dt_temp - a2 * dt_temp * dt_temp)
        q_raw_kw = q_spec_w_m2 * area_m2 / 1000.0

        # Stagnation & overheat clipping
        if t_mean[t] >= max_op_temp_c and q_raw_kw > 0.0:
            q_use = 0.0
            q_clip = q_raw_kw
            stagnation_steps += 1
        elif max_col_kw is not None and q_raw_kw > max_col_kw:
            q_use = max_col_kw
            q_clip = q_raw_kw - max_col_kw
            stagnation_steps += 1
        else:
            q_use = q_raw_kw
            q_clip = 0.0

        if q_use > 0.0:
            p_pump = pump_spec_w_m2 * area_m2 / 1000.0 + pump_elec_frac * q_use
        else:
            p_pump = 0.0

        g_inc_kw = g_total[t] * area_m2 / 1000.0
        eta_step = q_use / g_inc_kw if g_inc_kw > 0.0 else 0.0

        iam_list.append(k_theta)
        eff_irrad.append(g_eff)
        useful_kw.append(q_use)
        clipped_kw.append(q_clip)
        efficiency_list.append(eta_step)
        pump_kw.append(p_pump)

    total_useful_kwh = math.fsum(useful_kw) * dt_hours
    total_clipped_kwh = math.fsum(clipped_kw) * dt_hours
    total_pump_kwh = math.fsum(pump_kw) * dt_hours
    specific_yield = total_useful_kwh / area_m2 if area_m2 > 0.0 else 0.0

    return {
        "collector_area_m2": area_m2,
        "dt_hours": dt_hours,
        "useful_thermal_power_kw": useful_kw,
        "effective_irradiance_w_m2": eff_irrad,
        "iam_factors": iam_list,
        "stagnation_clipped_power_kw": clipped_kw,
        "collector_efficiency": efficiency_list,
        "pump_electric_power_kw": pump_kw,
        "total_useful_thermal_kwh": total_useful_kwh,
        "total_stagnation_clipped_kwh": total_clipped_kwh,
        "total_pump_electric_kwh": total_pump_kwh,
        "stagnation_steps": stagnation_steps,
        "specific_yield_kwh_m2": specific_yield,
    }


# ---------------------------------------------------------------------------
# Dense small-matrix linear algebra & Pade [6/6] matrix exponential (stdlib)
# ---------------------------------------------------------------------------
def _mat_eye(n: int) -> list[list[float]]:
    return [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]


def _mat_mul(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    n = len(a)
    m = len(b[0])
    k_len = len(b)
    b_t = [[b[r][c] for r in range(k_len)] for c in range(m)]
    out: list[list[float]] = []
    for i in range(n):
        row_a = a[i]
        out.append(
            [math.fsum(row_a[k] * b_t[j][k] for k in range(k_len)) for j in range(m)]
        )
    return out


def _mat_vec_mul(a: list[list[float]], x: Sequence[float]) -> list[float]:
    n = len(x)
    return [math.fsum(row[j] * x[j] for j in range(n)) for row in a]


def _mat_inf_norm(a: list[list[float]]) -> float:
    return max((math.fsum(abs(v) for v in row) for row in a), default=0.0)


def _solve_matrix_eq(
    q_mat: list[list[float]], p_mat: list[list[float]]
) -> list[list[float]]:
    """Solve Q @ X = P using Gaussian elimination with partial pivoting."""
    n = len(q_mat)
    aug = [q_mat[i][:] + p_mat[i][:] for i in range(n)]
    width = 2 * n

    for col in range(n):
        pivot_row = col
        pivot_abs = abs(aug[col][col])
        for r in range(col + 1, n):
            val = abs(aug[r][col])
            if val > pivot_abs:
                pivot_abs = val
                pivot_row = r
        if pivot_abs == 0.0:
            raise ValueError("Singular matrix encountered in Pade matrix exponential")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        piv = aug[col][col]
        row_c = aug[col]
        for j in range(col, width):
            row_c[j] /= piv

        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor == 0.0:
                continue
            row_r = aug[r]
            for j in range(col, width):
                row_r[j] -= factor * row_c[j]

    return [row[n:] for row in aug]


def _matrix_exp(mat: list[list[float]]) -> list[list[float]]:
    """Compute exact exp(mat) via scaling-and-squaring Pade [6/6]."""
    n = len(mat)
    if n == 0:
        return []
    norm = _mat_inf_norm(mat)
    if norm == 0.0:
        return _mat_eye(n)

    s = max(0, int(math.ceil(math.log2(norm / 0.5)))) if norm > 0.5 else 0
    scale = math.ldexp(1.0, -s)
    a1 = [[v * scale for v in row] for row in mat]
    a2 = _mat_mul(a1, a1)
    a4 = _mat_mul(a2, a2)
    a6 = _mat_mul(a4, a2)

    c0, c1, c2, c3, c4, c5, c6 = _PADE6_C
    eye = _mat_eye(n)

    # Even part U_even = c0*I + c2*A^2 + c4*A^4 + c6*A^6
    # Odd part  U_odd  = A @ (c1*I + c3*A^2 + c5*A^4)
    odd_inner = [
        [c1 * eye[i][j] + c3 * a2[i][j] + c5 * a4[i][j] for j in range(n)]
        for i in range(n)
    ]
    u_odd = _mat_mul(a1, odd_inner)
    u_even = [
        [
            c0 * eye[i][j] + c2 * a2[i][j] + c4 * a4[i][j] + c6 * a6[i][j]
            for j in range(n)
        ]
        for i in range(n)
    ]

    p_mat = [[u_even[i][j] + u_odd[i][j] for j in range(n)] for i in range(n)]
    q_mat = [[u_even[i][j] - u_odd[i][j] for j in range(n)] for i in range(n)]

    res = _solve_matrix_eq(q_mat, p_mat)
    for _ in range(s):
        res = _mat_mul(res, res)
    return res


def _van_loan_integrators(
    mat_a: list[list[float]], dt_s: float
) -> tuple[list[list[float]], list[list[float]], list[list[float]]]:
    """Compute (Phi1, Phi2, Phi3) for dT/dt = A T + b over [0, dt_s].

    Phi1 = exp(A * dt_s)
    Phi2 = integral_0^{dt_s} exp(A * s) ds
    Phi3 = integral_0^{dt_s} integral_0^s exp(A * u) du ds
    """
    n = len(mat_a)
    size = 3 * n
    block = [[0.0] * size for _ in range(size)]
    for i in range(n):
        for j in range(n):
            block[i][j] = mat_a[i][j] * dt_s
        block[i][n + i] = 1.0
        block[n + i][2 * n + i] = 1.0

    exp_b = _matrix_exp(block)
    dt_sq = dt_s * dt_s
    phi1 = [exp_b[i][:n] for i in range(n)]
    phi2 = [[v * dt_s for v in exp_b[i][n : 2 * n]] for i in range(n)]
    phi3 = [[v * dt_sq for v in exp_b[i][2 * n : 3 * n]] for i in range(n)]
    return phi1, phi2, phi3


# ---------------------------------------------------------------------------
# Subsystem 2: Stratified Multi-Layer PTES Physics & Heat-Loss Model
# ---------------------------------------------------------------------------
def calculate_ptes_geometry(params: Mapping[str, Any]) -> dict[str, Any]:
    """Compute inverted-truncated-pyramid N-layer PTES geometry and UA losses.

    Layers are indexed 0 (top, hottest) to N-1 (bottom, coldest) with uniform
    layer height dz = depth_m / n_layers.

    Args:
        params: Input dict with keys:
            - volume_m3 (float, > 0): Total water volume (m^3).
            - depth_m (float, optional): Pit depth H (m, default 15.0).
            - sidewall_slope_deg (float, optional): Sidewall angle from horizontal (deg, default 30.0).
            - n_layers (int, optional): Number of horizontal strata (1..20, default 6).
            - u_lid_w_m2_k (float, optional): Floating lid U-value (W/(m^2*K), default 0.15).
            - u_side_w_m2_k (float, optional): Sidewall U-value (W/(m^2*K), default 0.25).
            - u_bot_w_m2_k (float, optional): Bottom U-value (W/(m^2*K), default 0.20).
            - water_density_kg_m3 (float, optional): Water density (kg/m^3, default 980.0).
            - water_cp_j_kg_k (float, optional): Specific heat (J/(kg*K), default 4186.0).
            - water_conductivity_w_m_k (float, optional): Molecular k (W/(m*K), default 0.64).
            - eddy_conductivity_w_m_k (float, optional): Eddy/mixing k (W/(m*K), default 0.36).
            - t_min_c (float, optional): Minimum usable PTES temp (degC, default 35.0).
            - t_max_c (float, optional): Maximum usable PTES temp (degC, default 90.0).
            - dt_hours (float, optional): Reference dispatch step for alpha (h, default 1.0).

    Returns:
        Dict with layer geometry, capacitances, UA values, usable capacity,
        and exact lumped equivalent retention factor alpha.
    """
    volume_m3 = _require_finite_float(params["volume_m3"], "volume_m3")
    if volume_m3 <= 0.0:
        raise ValueError("volume_m3 must be > 0")

    depth_m = _require_finite_float(
        params.get("depth_m", _DEFAULT_PTES_DEPTH_M), "depth_m"
    )
    if depth_m <= 0.0:
        raise ValueError("depth_m must be > 0")

    slope_deg = _require_finite_float(
        params.get("sidewall_slope_deg", _DEFAULT_PTES_SLOPE_DEG), "sidewall_slope_deg"
    )
    if not (0.0 < slope_deg <= 90.0):
        raise ValueError("sidewall_slope_deg must be in (0, 90]")

    n_layers_raw = params.get("n_layers", _DEFAULT_PTES_LAYERS)
    if isinstance(n_layers_raw, bool) or not isinstance(n_layers_raw, int):
        raise ValueError("n_layers must be an integer")
    n_layers = n_layers_raw
    if not (1 <= n_layers <= 20):
        raise ValueError("n_layers must be between 1 and 20")

    u_lid = _require_finite_float(
        params.get("u_lid_w_m2_k", _DEFAULT_U_LID_W_M2_K), "u_lid_w_m2_k"
    )
    u_side = _require_finite_float(
        params.get("u_side_w_m2_k", _DEFAULT_U_SIDE_W_M2_K), "u_side_w_m2_k"
    )
    u_bot = _require_finite_float(
        params.get("u_bot_w_m2_k", _DEFAULT_U_BOT_W_M2_K), "u_bot_w_m2_k"
    )
    if u_lid < 0.0 or u_side < 0.0 or u_bot < 0.0:
        raise ValueError("U-values must be >= 0")

    rho = _require_finite_float(
        params.get("water_density_kg_m3", _DEFAULT_WATER_DENSITY_KG_M3),
        "water_density_kg_m3",
    )
    cp = _require_finite_float(
        params.get("water_cp_j_kg_k", _DEFAULT_WATER_CP_J_KG_K), "water_cp_j_kg_k"
    )
    k_water = _require_finite_float(
        params.get("water_conductivity_w_m_k", _DEFAULT_WATER_CONDUCTIVITY_W_M_K),
        "water_conductivity_w_m_k",
    )
    k_eddy = _require_finite_float(
        params.get("eddy_conductivity_w_m_k", _DEFAULT_EDDY_CONDUCTIVITY_W_M_K),
        "eddy_conductivity_w_m_k",
    )
    if rho <= 0.0 or cp <= 0.0 or k_water < 0.0 or k_eddy < 0.0:
        raise ValueError("Invalid water thermal properties")

    t_min_c = _require_finite_float(params.get("t_min_c", _DEFAULT_T_MIN_C), "t_min_c")
    t_max_c = _require_finite_float(params.get("t_max_c", _DEFAULT_T_MAX_C), "t_max_c")
    if t_max_c <= t_min_c:
        raise ValueError("t_max_c must be > t_min_c")

    dt_hours = _require_finite_float(params.get("dt_hours", 1.0), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("dt_hours must be > 0")

    slope_rad = math.radians(slope_deg)
    cot_beta = 0.0 if slope_deg == 90.0 else 1.0 / math.tan(slope_rad)
    sin_beta = math.sin(slope_rad)

    d_span = 2.0 * depth_m * cot_beta
    disc = (4.0 * volume_m3 / depth_m) - (d_span * d_span / 3.0)
    if disc < 0.0:
        raise ValueError(
            "Infeasible PTES geometry: volume_m3 is too small for the given depth_m "
            "and sidewall_slope_deg"
        )
    l_bot = 0.5 * (-d_span + math.sqrt(disc))
    if l_bot <= 0.0:
        raise ValueError(
            "Infeasible PTES geometry: bottom side length must be > 0; "
            "increase volume_m3, reduce depth_m, or steepen sidewall_slope_deg"
        )
    l_top = l_bot + d_span

    dz = depth_m / n_layers
    k_eff = k_water + k_eddy

    layer_volumes_m3: list[float] = []
    layer_side_areas_m2: list[float] = []
    layer_ua_side_w_k: list[float] = []
    layer_capacitances_j_k: list[float] = []
    interface_areas_m2: list[float] = []
    interface_ua_w_k: list[float] = []

    for i in range(n_layers):
        z_top = depth_m - i * dz
        z_bot = depth_m - (i + 1) * dz
        side_top = l_bot + 2.0 * z_top * cot_beta
        side_bot = l_bot + 2.0 * z_bot * cot_beta
        vol_i = (dz / 3.0) * (
            side_top * side_top + side_top * side_bot + side_bot * side_bot
        )
        side_area_i = 2.0 * (side_top + side_bot) * (dz / sin_beta)
        layer_volumes_m3.append(vol_i)
        layer_side_areas_m2.append(side_area_i)
        layer_ua_side_w_k.append(u_side * side_area_i)
        layer_capacitances_j_k.append(rho * cp * vol_i)
        if i < n_layers - 1:
            int_area = side_bot * side_bot
            interface_areas_m2.append(int_area)
            interface_ua_w_k.append(k_eff * int_area / dz)

    top_area_m2 = l_top * l_top
    bottom_area_m2 = l_bot * l_bot
    ua_lid_w_k = u_lid * top_area_m2
    ua_bot_w_k = u_bot * bottom_area_m2
    ua_side_total_w_k = math.fsum(layer_ua_side_w_k)
    ua_total_w_k = math.fsum([ua_lid_w_k, ua_side_total_w_k, ua_bot_w_k])
    total_cap_j_k = math.fsum(layer_capacitances_j_k)

    usable_capacity_kwh = total_cap_j_k * (t_max_c - t_min_c) / _JOULES_PER_KWH
    if ua_total_w_k > 0.0:
        tau_s = total_cap_j_k / ua_total_w_k
        tau_h = tau_s / _SECONDS_PER_HOUR
        alpha_step = math.exp(
            -ua_total_w_k * dt_hours * _SECONDS_PER_HOUR / total_cap_j_k
        )
        daily_loss_pct = (
            1.0 - math.exp(-ua_total_w_k * 24.0 * _SECONDS_PER_HOUR / total_cap_j_k)
        ) * 100.0
    else:
        tau_h = math.inf
        alpha_step = 1.0
        daily_loss_pct = 0.0

    return {
        "volume_m3": volume_m3,
        "depth_m": depth_m,
        "sidewall_slope_deg": slope_deg,
        "n_layers": n_layers,
        "layer_thickness_m": dz,
        "top_side_m": l_top,
        "bottom_side_m": l_bot,
        "top_area_m2": top_area_m2,
        "bottom_area_m2": bottom_area_m2,
        "total_sidewall_area_m2": math.fsum(layer_side_areas_m2),
        "layer_volumes_m3": layer_volumes_m3,
        "layer_sidewall_areas_m2": layer_side_areas_m2,
        "layer_capacitances_j_k": layer_capacitances_j_k,
        "total_capacitance_j_k": total_cap_j_k,
        "interface_areas_m2": interface_areas_m2,
        "interface_ua_w_k": interface_ua_w_k,
        "ua_lid_w_k": ua_lid_w_k,
        "layer_ua_side_w_k": layer_ua_side_w_k,
        "ua_side_total_w_k": ua_side_total_w_k,
        "ua_bot_w_k": ua_bot_w_k,
        "ua_total_w_k": ua_total_w_k,
        "t_min_c": t_min_c,
        "t_max_c": t_max_c,
        "usable_capacity_kwh": usable_capacity_kwh,
        "thermal_time_constant_hours": tau_h,
        "equivalent_alpha": alpha_step,
        "daily_standby_loss_pct": daily_loss_pct,
        "water_cp_j_kg_k": cp,
    }


def build_stratified_ptes_ode_system(
    geometry: Mapping[str, Any],
    *,
    ambient_temp_c: float,
    ground_temp_c: float = _DEFAULT_GROUND_TEMP_C,
    layer_heat_input_kw: Sequence[float] | None = None,
    charge_flow_kg_s: float = 0.0,
    charge_inlet_temp_c: float = 85.0,
    discharge_flow_kg_s: float = 0.0,
    discharge_return_temp_c: float = 40.0,
) -> dict[str, Any]:
    """Build exact continuous linear ODE matrices (A, b) for dT/dt = A @ T + b.

    Units: T in degC, t in seconds, A in s^-1, b in degC/s.
    """
    n = int(geometry["n_layers"])
    caps: list[float] = [float(c) for c in geometry["layer_capacitances_j_k"]]
    ua_lid = float(geometry["ua_lid_w_k"])
    ua_side: list[float] = [float(u) for u in geometry["layer_ua_side_w_k"]]
    ua_bot = float(geometry["ua_bot_w_k"])
    ua_int: list[float] = [float(u) for u in geometry["interface_ua_w_k"]]
    cp = float(geometry.get("water_cp_j_kg_k", _DEFAULT_WATER_CP_J_KG_K))

    t_amb = _require_finite_float(ambient_temp_c, "ambient_temp_c")
    t_gnd = _require_finite_float(ground_temp_c, "ground_temp_c")
    m_ch = _require_finite_float(charge_flow_kg_s, "charge_flow_kg_s")
    m_dis = _require_finite_float(discharge_flow_kg_s, "discharge_flow_kg_s")
    if m_ch < 0.0 or m_dis < 0.0:
        raise ValueError("charge_flow_kg_s and discharge_flow_kg_s must be >= 0")

    q_layers_w = [0.0] * n
    if layer_heat_input_kw is not None:
        if len(layer_heat_input_kw) != n:
            raise ValueError(
                f"layer_heat_input_kw length ({len(layer_heat_input_kw)}) must equal n_layers ({n})"
            )
        q_layers_w = [
            _require_finite_float(q, f"layer_heat_input_kw[{i}]") * 1000.0
            for i, q in enumerate(layer_heat_input_kw)
        ]

    mat_a = [[0.0] * n for _ in range(n)]
    vec_b = [0.0] * n

    # Envelope UA losses + direct thermal sources
    for i in range(n):
        c_i = caps[i]
        diag_loss = ua_side[i]
        b_i = ua_side[i] * t_gnd + q_layers_w[i]
        if i == 0:
            diag_loss += ua_lid
            b_i += ua_lid * t_amb
        if i == n - 1:
            diag_loss += ua_bot
            b_i += ua_bot * t_gnd
        mat_a[i][i] -= diag_loss / c_i
        vec_b[i] += b_i / c_i

    # Symmetric inter-layer thermal conduction + eddy diffusivity
    for i in range(n - 1):
        g_int = ua_int[i]
        mat_a[i][i] -= g_int / caps[i]
        mat_a[i][i + 1] += g_int / caps[i]
        mat_a[i + 1][i + 1] -= g_int / caps[i + 1]
        mat_a[i + 1][i] += g_int / caps[i + 1]

    # Advective stratified flow:
    # Charging injects hot water at top (layer 0), flowing downward 0 -> 1 -> ... -> n-1.
    # Discharging returns cold water at bottom (layer n-1), flowing upward n-1 -> ... -> 0.
    mc_ch = m_ch * cp
    if mc_ch > 0.0:
        t_ch_in = _require_finite_float(charge_inlet_temp_c, "charge_inlet_temp_c")
        mat_a[0][0] -= mc_ch / caps[0]
        vec_b[0] += mc_ch * t_ch_in / caps[0]
        for i in range(1, n):
            mat_a[i][i - 1] += mc_ch / caps[i]
            mat_a[i][i] -= mc_ch / caps[i]

    mc_dis = m_dis * cp
    if mc_dis > 0.0:
        t_dis_ret = _require_finite_float(
            discharge_return_temp_c, "discharge_return_temp_c"
        )
        mat_a[n - 1][n - 1] -= mc_dis / caps[n - 1]
        vec_b[n - 1] += mc_dis * t_dis_ret / caps[n - 1]
        for i in range(n - 2, -1, -1):
            mat_a[i][i + 1] += mc_dis / caps[i]
            mat_a[i][i] -= mc_dis / caps[i]

    return {
        "matrix_a": mat_a,
        "vector_b": vec_b,
        "n_layers": n,
    }


def _apply_buoyancy_mixing(temps: list[float], caps: Sequence[float]) -> list[float]:
    """Enthalpy-conserving buoyant inversion equilibration enforcing T_0 >= T_1 >= ... >= T_{N-1}.

    Uses pool-adjacent-violators (isotonic regression weighted by layer capacitance C_i)
    so total internal energy sum(C_i * T_i) is conserved to machine precision.
    """
    # Maintain blocks of (weighted_temp_sum, total_cap, count) with decreasing mean T.
    blocks: list[list[float]] = []
    for t_val, c_val in zip(temps, caps):
        blocks.append([t_val * c_val, float(c_val), 1.0])
        while len(blocks) >= 2:
            mean_prev = blocks[-2][0] / blocks[-2][1]
            mean_curr = blocks[-1][0] / blocks[-1][1]
            if mean_curr > mean_prev:
                blocks[-2][0] = math.fsum([blocks[-2][0], blocks[-1][0]])
                blocks[-2][1] = math.fsum([blocks[-2][1], blocks[-1][1]])
                blocks[-2][2] += blocks[-1][2]
                blocks.pop()
            else:
                break

    out: list[float] = []
    for wt_sum, c_sum, count in blocks:
        mean_t = wt_sum / c_sum
        for _ in range(int(count)):
            out.append(mean_t)
    return out


def _stratified_plug_flow(
    temps: Sequence[float],
    caps: Sequence[float],
    energy_j: float,
    inlet_temp_c: float,
) -> list[float]:
    """Move ``energy_j`` of heat into (> 0) or out of (< 0) a layer column by plug flow.

    The column is ordered from the inflow end to the outflow end. Inflow at
    ``inlet_temp_c`` enters at the first layer that is not more extreme than the inlet
    (stratified inlet) and displaces the same heat capacity (mass) out of the far end,
    so each displaced J/K changes stored heat by ``T_in - T_out``. Flow stops when that
    no longer has the requested sign (column saturated at ``T_in``), so less than
    ``energy_j`` may be moved. Layers are re-binned by capacitance (fully mixed within a
    layer), which conserves enthalpy and keeps every layer inside the hull of the old
    profile and ``T_in``.
    """
    n = len(temps)
    sign = 1.0 if energy_j > 0.0 else -1.0
    entry = next((i for i in range(n) if sign * (inlet_temp_c - temps[i]) >= 0.0), None)
    if entry is None or energy_j == 0.0:
        return list(temps)

    remaining = abs(energy_j)
    displaced = 0.0
    for j in range(n - 1, entry - 1, -1):
        gain_per_cap = sign * (inlet_temp_c - temps[j])
        if gain_per_cap <= 0.0:
            break
        full_gain = caps[j] * gain_per_cap
        if full_gain >= remaining:
            displaced += remaining / gain_per_cap
            break
        displaced += caps[j]
        remaining -= full_gain
    if displaced <= 0.0:
        return list(temps)

    # Column after the shift: inflow parcel inserted at `entry`, `displaced` J/K
    # removed from the outflow end.
    parcels: list[list[float]] = [[caps[i], temps[i]] for i in range(n)]
    parcels.insert(entry, [displaced, inlet_temp_c])
    to_remove = displaced
    while to_remove > 0.0 and parcels:
        if parcels[-1][0] <= to_remove:
            to_remove -= parcels.pop()[0]
        else:
            parcels[-1][0] -= to_remove
            to_remove = 0.0

    out: list[float] = []
    idx = 0
    for layer in range(n):
        need = caps[layer]
        heat: list[float] = []
        taken: list[float] = []
        while idx < len(parcels) and (need > 0.0 or layer == n - 1):
            cap_p, t_p = parcels[idx]
            take = cap_p if layer == n - 1 else min(need, cap_p)
            heat.append(take * t_p)
            taken.append(take)
            need -= take
            parcels[idx][0] = cap_p - take
            if parcels[idx][0] <= 0.0 or layer == n - 1:
                idx += 1
        total_taken = math.fsum(taken)
        out.append(math.fsum(heat) / total_taken if total_taken > 0.0 else temps[layer])
    return out


def simulate_stratified_ptes(params: Mapping[str, Any]) -> dict[str, Any]:
    """Simulate N-layer stratified PTES thermal dynamics with exact matrix exponential.

    Integrates dT/dt = A T + b exactly over each step using Van Loan / Pade [6/6]
    block matrix exponentials (cached per unique advective flow rate) and computes
    exact time-integrated lid, sidewall, and bottom heat losses so energy conservation
    holds to machine precision.

    Args:
        params: Input dict containing PTES geometry keys (or precomputed "geometry"),
            plus:
            - initial_layer_temps_c (float | Sequence[float]): Initial layer temps (degC).
            - ambient_temp_c (float | Sequence[float]): Ambient air temp series (degC).
            - n_steps (int, optional): Number of steps (inferred from series if omitted).
            - dt_hours (float, optional): Step duration (h, default 1.0).
            - ground_temp_c (float | Sequence[float], optional): Ground temp (degC, default 10).
            - charge_power_kw (float | Sequence[float], optional): Stored heat added per step
              (kW_th) by stratified plug flow: inflow at charge_inlet_temp_c enters at the
              matching layer (top for T_in = t_max) and the return is drawn from the bottom.
            - discharge_power_kw (float | Sequence[float], optional): Stored heat extracted
              (kW_th) by plug flow from the top with the return at discharge_return_temp_c
              entering the matching layer from the bottom. Charge and discharge are netted per
              step; heat the column cannot take or give within its temperatures is reported
              as unserved.
            - layer_heat_input_kw (Sequence[Sequence[float]], optional): Direct per-layer power (kW_th).
            - charge_flow_kg_s (float | Sequence[float], optional): Stratified charging mass flow (kg/s).
            - charge_inlet_temp_c (float | Sequence[float], optional): Charging inlet temp
              (degC, default t_max_c).
            - discharge_flow_kg_s (float | Sequence[float], optional): Stratified discharge flow (kg/s).
            - discharge_return_temp_c (float | Sequence[float], optional): Discharge return temp
              (degC, default t_min_c).
            - enable_buoyancy_mixing (bool, optional): Enforce T_0 >= ... >= T_{N-1} post-step (default True).

    Returns:
        Dict with layer temperature trajectory, volume-weighted mean temperature,
        thermocline spread, exact lid/sidewall/bottom heat losses, effective thermal
        retention factor, and energy balance residual.
    """
    if "geometry" in params and isinstance(params["geometry"], Mapping):
        geom = dict(params["geometry"])
    else:
        geom = calculate_ptes_geometry(params)

    n_layers = int(geom["n_layers"])
    caps: list[float] = [float(c) for c in geom["layer_capacitances_j_k"]]
    total_cap = float(geom["total_capacitance_j_k"])
    ua_lid = float(geom["ua_lid_w_k"])
    ua_side: list[float] = [float(u) for u in geom["layer_ua_side_w_k"]]
    ua_side_tot = float(geom["ua_side_total_w_k"])
    ua_bot = float(geom["ua_bot_w_k"])
    cp = float(geom.get("water_cp_j_kg_k", _DEFAULT_WATER_CP_J_KG_K))

    dt_hours = _require_finite_float(params.get("dt_hours", 1.0), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("dt_hours must be > 0")
    dt_s = dt_hours * _SECONDS_PER_HOUR

    # Infer horizon length
    n_steps_raw = params.get("n_steps")
    if n_steps_raw is not None:
        if isinstance(n_steps_raw, bool) or not isinstance(n_steps_raw, int):
            raise ValueError("n_steps must be an integer")
        n_steps = n_steps_raw
    else:
        inferred: int | None = None
        for key in (
            "ambient_temp_c",
            "charge_power_kw",
            "discharge_power_kw",
            "layer_heat_input_kw",
            "charge_flow_kg_s",
            "discharge_flow_kg_s",
        ):
            val = params.get(key)
            if isinstance(val, Sequence) and not isinstance(val, (str, bytes)):
                inferred = len(val)
                break
        if inferred is None:
            raise ValueError("n_steps must be provided when all inputs are scalars")
        n_steps = inferred

    if n_steps <= 0:
        raise ValueError("n_steps must be >= 1")

    t_init_raw = params["initial_layer_temps_c"]
    temps = _as_series(t_init_raw, n_layers, "initial_layer_temps_c")

    t_amb = _as_series(params["ambient_temp_c"], n_steps, "ambient_temp_c")
    t_gnd = _as_series(
        params.get("ground_temp_c", _DEFAULT_GROUND_TEMP_C), n_steps, "ground_temp_c"
    )
    q_ch = _as_series(params.get("charge_power_kw", 0.0), n_steps, "charge_power_kw")
    q_dis = _as_series(
        params.get("discharge_power_kw", 0.0), n_steps, "discharge_power_kw"
    )
    m_ch = _as_series(params.get("charge_flow_kg_s", 0.0), n_steps, "charge_flow_kg_s")
    t_ch_in = _as_series(
        params.get("charge_inlet_temp_c", float(geom["t_max_c"])),
        n_steps,
        "charge_inlet_temp_c",
    )
    m_dis = _as_series(
        params.get("discharge_flow_kg_s", 0.0), n_steps, "discharge_flow_kg_s"
    )
    t_dis_ret = _as_series(
        params.get("discharge_return_temp_c", float(geom["t_min_c"])),
        n_steps,
        "discharge_return_temp_c",
    )

    custom_layer_q = params.get("layer_heat_input_kw")
    if custom_layer_q is not None:
        if not isinstance(custom_layer_q, Sequence) or len(custom_layer_q) != n_steps:
            raise ValueError("layer_heat_input_kw must be a sequence of length n_steps")

    enable_buoyancy = bool(params.get("enable_buoyancy_mixing", True))

    # Cache Van Loan (Phi1, Phi2, Phi3) by flow-rate pair (m_ch, m_dis)
    integrator_cache: dict[
        tuple[float, float],
        tuple[list[list[float]], list[list[float]], list[list[float]]],
    ] = {}

    layer_history: list[list[float]] = [temps[:]]
    mean_temps: list[float] = [
        math.fsum(c * tv for c, tv in zip(caps, temps)) / total_cap
    ]
    thermocline_spread: list[float] = [temps[0] - temps[-1]]
    loss_lid_kwh: list[float] = []
    loss_side_kwh: list[float] = []
    loss_bot_kwh: list[float] = []
    net_direct_in_kwh: list[float] = []
    net_advective_in_kwh: list[float] = []
    unserved_charge_kwh: list[float] = []
    unserved_discharge_kwh: list[float] = []

    for step in range(n_steps):
        if custom_layer_q is not None:
            q_vec_kw = _as_series(
                custom_layer_q[step], n_layers, f"layer_heat_input_kw[{step}]"
            )
        else:
            q_vec_kw = [0.0] * n_layers

        flow_key = (m_ch[step], m_dis[step])
        if flow_key not in integrator_cache:
            ode_zero = build_stratified_ptes_ode_system(
                geom,
                ambient_temp_c=0.0,
                ground_temp_c=0.0,
                charge_flow_kg_s=m_ch[step],
                charge_inlet_temp_c=0.0,
                discharge_flow_kg_s=m_dis[step],
                discharge_return_temp_c=0.0,
            )
            integrator_cache[flow_key] = _van_loan_integrators(
                ode_zero["matrix_a"], dt_s
            )

        phi1, phi2, phi3 = integrator_cache[flow_key]

        ode_step = build_stratified_ptes_ode_system(
            geom,
            ambient_temp_c=t_amb[step],
            ground_temp_c=t_gnd[step],
            layer_heat_input_kw=q_vec_kw,
            charge_flow_kg_s=m_ch[step],
            charge_inlet_temp_c=t_ch_in[step],
            discharge_flow_kg_s=m_dis[step],
            discharge_return_temp_c=t_dis_ret[step],
        )
        vec_b = ode_step["vector_b"]

        # Exact T(t + dt) = Phi1 @ T + Phi2 @ b
        t_part1 = _mat_vec_mul(phi1, temps)
        t_part2 = _mat_vec_mul(phi2, vec_b)
        temps_next = [a + b for a, b in zip(t_part1, t_part2)]

        # Exact integral_0^{dt} T(s) ds = Phi2 @ T + Phi3 @ b
        j_part1 = _mat_vec_mul(phi2, temps)
        j_part2 = _mat_vec_mul(phi3, vec_b)
        j_int = [a + b for a, b in zip(j_part1, j_part2)]

        # Exact integrated envelope losses (Joules -> kWh)
        l_lid_j = ua_lid * (j_int[0] - t_amb[step] * dt_s)
        l_side_j = (
            math.fsum(ua_side[i] * j_int[i] for i in range(n_layers))
            - ua_side_tot * t_gnd[step] * dt_s
        )
        l_bot_j = ua_bot * (j_int[n_layers - 1] - t_gnd[step] * dt_s)

        # Exact integrated advective net heat input (Joules -> kWh)
        adv_in_j = 0.0
        if m_ch[step] > 0.0:
            adv_in_j += m_ch[step] * cp * (t_ch_in[step] * dt_s - j_int[n_layers - 1])
        if m_dis[step] > 0.0:
            adv_in_j += m_dis[step] * cp * (t_dis_ret[step] * dt_s - j_int[0])

        # Charge/discharge power as stratified plug flow (losses act on the start-of-step
        # state first, matching the dispatch update soc' = alpha * soc + flows).
        plug_req_j = (q_ch[step] - q_dis[step]) * 1000.0 * dt_s
        plug_j = 0.0
        if plug_req_j != 0.0:
            if plug_req_j > 0.0:
                temps_plug = _stratified_plug_flow(
                    temps_next, caps, plug_req_j, t_ch_in[step]
                )
            else:
                temps_plug = _stratified_plug_flow(
                    temps_next[::-1], caps[::-1], plug_req_j, t_dis_ret[step]
                )[::-1]
            plug_j = math.fsum(
                c * (t_new - t_old)
                for c, t_new, t_old in zip(caps, temps_plug, temps_next)
            )
            temps_next = temps_plug
        adv_in_j += plug_j
        unserved_j = max(0.0, abs(plug_req_j) - abs(plug_j))
        unserved_charge_kwh.append(
            unserved_j / _JOULES_PER_KWH if plug_req_j > 0.0 else 0.0
        )
        unserved_discharge_kwh.append(
            unserved_j / _JOULES_PER_KWH if plug_req_j < 0.0 else 0.0
        )

        if enable_buoyancy and n_layers > 1:
            temps_next = _apply_buoyancy_mixing(temps_next, caps)

        temps = temps_next
        layer_history.append(temps[:])
        mean_temps.append(math.fsum(c * tv for c, tv in zip(caps, temps)) / total_cap)
        thermocline_spread.append(temps[0] - temps[-1])
        loss_lid_kwh.append(l_lid_j / _JOULES_PER_KWH)
        loss_side_kwh.append(l_side_j / _JOULES_PER_KWH)
        loss_bot_kwh.append(l_bot_j / _JOULES_PER_KWH)
        net_direct_in_kwh.append(math.fsum(q_vec_kw) * dt_hours)
        net_advective_in_kwh.append(adv_in_j / _JOULES_PER_KWH)

    delta_e_kwh = (
        math.fsum(
            c * (t_f - t_0)
            for c, t_0, t_f in zip(caps, layer_history[0], layer_history[-1])
        )
        / _JOULES_PER_KWH
    )
    tot_lid = math.fsum(loss_lid_kwh)
    tot_side = math.fsum(loss_side_kwh)
    tot_bot = math.fsum(loss_bot_kwh)
    tot_loss = math.fsum([tot_lid, tot_side, tot_bot])
    tot_direct_in = math.fsum(net_direct_in_kwh)
    tot_adv_in = math.fsum(net_advective_in_kwh)
    balance_err = abs(delta_e_kwh - (tot_direct_in + tot_adv_in - tot_loss))

    # Effective stratified 1-step retention factor from initial profile relative to env
    t_env_ref = 0.5 * (t_amb[0] + t_gnd[0])
    e0_above_env = math.fsum(
        c * (tv - t_env_ref) for c, tv in zip(caps, layer_history[0])
    )
    if e0_above_env > 1e-6:
        ode_free = build_stratified_ptes_ode_system(
            geom, ambient_temp_c=t_env_ref, ground_temp_c=t_env_ref
        )
        p1, p2, _ = _van_loan_integrators(ode_free["matrix_a"], dt_s)
        t_free = [
            a + b
            for a, b in zip(
                _mat_vec_mul(p1, layer_history[0]),
                _mat_vec_mul(p2, ode_free["vector_b"]),
            )
        ]
        e1_above_env = math.fsum(c * (tv - t_env_ref) for c, tv in zip(caps, t_free))
        strat_alpha = min(1.0, max(0.0, e1_above_env / e0_above_env))
    else:
        strat_alpha = float(geom["equivalent_alpha"])

    return {
        "geometry": geom,
        "dt_hours": dt_hours,
        "n_steps": n_steps,
        "layer_temperatures_c": layer_history,
        "mean_temperature_c": mean_temps,
        "thermocline_spread_c": thermocline_spread,
        "heat_loss_lid_kwh": loss_lid_kwh,
        "heat_loss_sidewall_kwh": loss_side_kwh,
        "heat_loss_bottom_kwh": loss_bot_kwh,
        "total_heat_loss_lid_kwh": tot_lid,
        "total_heat_loss_sidewall_kwh": tot_side,
        "total_heat_loss_bottom_kwh": tot_bot,
        "total_heat_loss_kwh": tot_loss,
        "total_direct_heat_in_kwh": tot_direct_in,
        "total_advective_heat_in_kwh": tot_adv_in,
        "unserved_charge_kwh": unserved_charge_kwh,
        "unserved_discharge_kwh": unserved_discharge_kwh,
        "total_unserved_charge_kwh": math.fsum(unserved_charge_kwh),
        "total_unserved_discharge_kwh": math.fsum(unserved_discharge_kwh),
        "energy_balance_error_kwh": balance_err,
        "equivalent_alpha": float(geom["equivalent_alpha"]),
        "stratified_alpha_effective": strat_alpha,
    }


# ---------------------------------------------------------------------------
# Booster Heat Pump COP Helper
# ---------------------------------------------------------------------------
def calculate_booster_hp_cop(
    source_temp_c: float,
    supply_temp_c: float,
    *,
    carnot_efficiency: float = _DEFAULT_CARNOT_EFFICIENCY,
    min_cop: float = _DEFAULT_HP_MIN_COP,
    max_cop: float = _DEFAULT_HP_MAX_COP,
) -> float:
    """Compute Lorentz/Carnot-based booster heat pump COP from source & supply temps.

    Args:
        source_temp_c: Heat source temperature (e.g., PTES discharge or ambient, degC).
        supply_temp_c: District heating supply temperature (degC).
        carnot_efficiency: Second-law Carnot efficiency factor in (0, 1] (default 0.50).
        min_cop: Lower COP clamp (>= 1.0, default 1.5).
        max_cop: Upper COP clamp (>= min_cop, default 6.5).

    Returns:
        Heat pump COP (dimensionless, kWh_th / kWh_e).
    """
    t_src = _require_finite_float(source_temp_c, "source_temp_c")
    t_sup = _require_finite_float(supply_temp_c, "supply_temp_c")
    eta_c = _require_finite_float(carnot_efficiency, "carnot_efficiency")
    c_min = _require_finite_float(min_cop, "min_cop")
    c_max = _require_finite_float(max_cop, "max_cop")
    if not (0.0 < eta_c <= 1.0):
        raise ValueError("carnot_efficiency must be in (0, 1]")
    if c_min < 1.0 or c_max < c_min:
        raise ValueError("Require 1.0 <= min_cop <= max_cop")

    t_sup_k = t_sup + 273.15
    if t_sup_k <= 0.0:
        raise ValueError("supply_temp_c must be above absolute zero")
    lift = t_sup - t_src
    if lift <= 1.0:
        return c_max
    cop_raw = eta_c * (t_sup_k / lift)
    return min(c_max, max(c_min, cop_raw))


# ---------------------------------------------------------------------------
# Subsystem 3: Unconditionally Stable Backward Slope Trick DP + Forward Rollout
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _StepSpec:
    demand_kwh: float
    sol_min_kwh: float
    sol_max_kwh: float
    hp_max_kwh: float
    boiler_max_kwh: float  # unbounded input => implied cap demand + ch_max
    ch_max_kwh: float
    dis_max_kwh: float
    c_sol: float
    c_hp: float
    c_boiler: float
    c_ch: float
    c_dis: float
    eta_c: float
    eta_d: float
    eta_rt: float
    # Precomputed merit-order stack for G_t(S)
    s_min: float
    s_max: float
    s_star: float  # optimal S minimizing G_t(S) + c_burn * S
    c_burn: float  # (c_ch + eta_rt * c_dis) / (1 - eta_rt), or math.inf if eta_rt == 1
    gen_order: tuple[tuple[str, float, float, float], ...]  # (name, cost, lo, hi)
    g_breaks: tuple[float, ...]  # finite breakpoints of G_t(S)


@dataclass(frozen=True, slots=True)
class _StepCostPWL:
    u_min: float
    u_max: float
    # Reflection g_t(v) = h_t(-v) on [v0, vK] with strictly increasing slopes
    v0: float
    g_segments: tuple[tuple[float, float], ...]  # (slope, width) in increasing slope


@dataclass(frozen=True, slots=True)
class _StepPolicy:
    v0: float
    # (x_v, width) for each segment of g_t, where x_v = L_V + prefix_width_lt(slope)
    entries: tuple[tuple[float, float], ...]


def _build_step_spec(
    *,
    demand_kwh: float,
    sol_avail_kwh: float,
    allow_solar_curtailment: bool,
    hp_max_kwh: float,
    boiler_max_kwh: float | None,
    ch_max_kwh: float,
    dis_max_kwh: float,
    c_sol: float,
    c_hp: float,
    c_boiler: float,
    c_ch: float,
    c_dis: float,
    eta_c: float,
    eta_d: float,
) -> _StepSpec:
    sol_min = 0.0 if allow_solar_curtailment else sol_avail_kwh
    sol_max = sol_avail_kwh
    eta_rt = eta_c * eta_d

    # An unbounded boiler is still bounded by the bus balance in every feasible
    # solution: q_boiler <= S = D + q_ch - q_dis <= D + ch_max.
    if boiler_max_kwh is None:
        boiler_max_kwh = demand_kwh + ch_max_kwh

    # Build merit-order generator list: (name, marginal_cost, lo, hi)
    # Fixed lower bound sol_min is always dispatched first; remaining capacity is variable.
    gens: list[tuple[str, float, float, float]] = [
        ("sol", c_sol, sol_min, sol_max),
        ("hp", c_hp, 0.0, hp_max_kwh),
        ("boiler", c_boiler, 0.0, boiler_max_kwh),
    ]
    gens.sort(key=lambda item: (item[1], item[0]))

    s_min = sol_min
    s_max = math.fsum([sol_max, hp_max_kwh, boiler_max_kwh])

    if 1.0 - eta_rt > 1e-15:
        c_burn = (c_ch + eta_rt * c_dis) / (1.0 - eta_rt)
    else:
        c_burn = math.inf

    # Breakpoints of G_t(S) and optimal burn target s_star
    breaks: list[float] = [s_min]
    cur_s = s_min
    s_star = s_min
    for _name, cost, lo, hi in gens:
        cap = hi - lo
        if cap <= 0.0:
            continue
        next_s = cur_s + cap
        if cost + c_burn < 0.0:
            s_star = next_s
        breaks.append(next_s)
        cur_s = next_s

    return _StepSpec(
        demand_kwh=demand_kwh,
        sol_min_kwh=sol_min,
        sol_max_kwh=sol_max,
        hp_max_kwh=hp_max_kwh,
        boiler_max_kwh=boiler_max_kwh,
        ch_max_kwh=ch_max_kwh,
        dis_max_kwh=dis_max_kwh,
        c_sol=c_sol,
        c_hp=c_hp,
        c_boiler=c_boiler,
        c_ch=c_ch,
        c_dis=c_dis,
        eta_c=eta_c,
        eta_d=eta_d,
        eta_rt=eta_rt,
        s_min=s_min,
        s_max=s_max,
        s_star=s_star,
        c_burn=c_burn,
        gen_order=tuple(gens),
        g_breaks=tuple(breaks),
    )


def _dispatch_generators_for_s(
    spec: _StepSpec, s_val: float
) -> tuple[float, float, float, float]:
    """Dispatch (q_sol, q_hp, q_boiler) in exact merit order for bus supply s_val.

    Returns (q_sol, q_hp, q_boiler, gen_cost_eur).
    """
    q_sol = spec.sol_min_kwh
    q_hp = 0.0
    q_boiler = 0.0
    rem = max(0.0, s_val - spec.s_min)

    for name, _cost, lo, hi in spec.gen_order:
        if rem <= 0.0:
            break
        cap = hi - lo
        if cap <= 0.0:
            continue
        take = min(rem, cap)
        if name == "sol":
            q_sol += take
        elif name == "hp":
            q_hp += take
        else:
            q_boiler += take
        rem -= take

    gen_cost = math.fsum(
        [
            spec.c_sol * q_sol,
            spec.c_hp * q_hp,
            spec.c_boiler * q_boiler,
        ]
    )
    return q_sol, q_hp, q_boiler, gen_cost


def _solve_step_primal(
    spec: _StepSpec, u_val: float, *, allow_simultaneous_burn: bool = True
) -> tuple[float, float, float, float, float, float]:
    """Solve exact single-step dispatch for fixed net storage change u_val.

    Returns (q_sol, q_hp, q_boiler, q_ch, q_dis, total_step_cost_eur).
    """
    if u_val >= 0.0:
        q_ch_base = u_val / spec.eta_c
        q_dis_base = 0.0
        delta_max = min(
            max(0.0, spec.ch_max_kwh - q_ch_base),
            spec.dis_max_kwh / spec.eta_rt,
        )
    else:
        q_ch_base = 0.0
        q_dis_base = -spec.eta_d * u_val
        delta_max = min(
            spec.ch_max_kwh,
            max(0.0, (spec.dis_max_kwh - q_dis_base) / spec.eta_rt),
        )

    s_base = spec.demand_kwh + q_ch_base - q_dis_base
    loss_frac = 1.0 - spec.eta_rt

    if loss_frac <= 1e-15 or delta_max <= 0.0:
        delta = 0.0
    else:
        target_s = spec.s_star if allow_simultaneous_burn else spec.s_min
        if s_base < target_s:
            delta = min(delta_max, (target_s - s_base) / loss_frac)
        else:
            delta = 0.0

    q_ch = q_ch_base + delta
    q_dis = q_dis_base + spec.eta_rt * delta
    s_val = spec.demand_kwh + q_ch - q_dis
    q_sol, q_hp, q_boiler, gen_cost = _dispatch_generators_for_s(spec, s_val)
    ptes_cost = math.fsum([spec.c_ch * q_ch, spec.c_dis * q_dis])
    total_cost = math.fsum([gen_cost, ptes_cost])
    return q_sol, q_hp, q_boiler, q_ch, q_dis, total_cost


def _build_step_cost_pwl(spec: _StepSpec) -> _StepCostPWL:
    """Construct exact convex piecewise-linear cost h_t(u) and its reflection g_t(v)."""
    u_box_min = -spec.dis_max_kwh / spec.eta_d
    u_box_max = spec.eta_c * spec.ch_max_kwh
    loss_frac = 1.0 - spec.eta_rt

    # Feasibility of u requires S_lo(u) <= s_max and S_hi(u) >= s_min.
    # For u >= 0 (q = u / eta_c in [0, ch_max]):
    #   S_lo(q) = D + q
    #   S_hi(q) = D + q + (1 - eta_rt) * min(ch_max - q, dis_max / eta_rt)
    # For u <= 0 (r = -eta_d * u in [0, dis_max]):
    #   S_lo(r) = D - r
    #   S_hi(r) = D - r + (1 - eta_rt) * min(ch_max, (dis_max - r) / eta_rt)
    def _s_range(u_val: float) -> tuple[float, float]:
        if u_val >= 0.0:
            q = u_val / spec.eta_c
            s_lo = spec.demand_kwh + q
            d_max = min(max(0.0, spec.ch_max_kwh - q), spec.dis_max_kwh / spec.eta_rt)
        else:
            r = -spec.eta_d * u_val
            s_lo = spec.demand_kwh - r
            d_max = min(spec.ch_max_kwh, max(0.0, (spec.dis_max_kwh - r) / spec.eta_rt))
        return s_lo, s_lo + loss_frac * d_max

    # Compute exact feasible bounds [u_feas_min, u_feas_max]
    # 1. Upper bound from S_lo(u) <= s_max:
    max_net_pos = spec.s_max - spec.demand_kwh
    if max_net_pos >= 0.0:
        u_upper_smax = spec.eta_c * max_net_pos
    else:
        # Must discharge at least -max_net_pos
        u_upper_smax = max_net_pos / spec.eta_d

    # 2. Lower bound from S_hi(u) >= s_min:
    # S_hi(u) is non-decreasing in u (slope >= eta_rt / eta_c > 0 on u>=0,
    # slope >= eta_d / eta_rt = 1/eta_c > 0 on u<=0). Solve exact crossing!
    # Check both pieces of S_hi(u) on u <= 0 and u >= 0:
    def _u_lower_for_smin() -> float:
        s_lo_min, s_hi_min = _s_range(u_box_min)
        if s_hi_min >= spec.s_min - 1e-12:
            return u_box_min
        _, s_hi_max = _s_range(u_box_max)
        if s_hi_max < spec.s_min - 1e-12:
            return u_box_max + 1.0  # infeasible sentinel

        # Check u = 0
        _, s_hi_zero = _s_range(0.0)
        if s_hi_zero >= spec.s_min:
            # Root lies in [u_box_min, 0]; solve for r = -eta_d * u in [0, dis_max]
            # S_hi(r) = D - r + loss_frac * min(ch_max, (dis_max - r) / eta_rt)
            r_kink = spec.dis_max_kwh - spec.eta_rt * spec.ch_max_kwh
            # Branch A (r <= r_kink): S_hi(r) = D - r + loss_frac * ch_max >= s_min
            # => r <= D + loss_frac * ch_max - s_min
            r_a = spec.demand_kwh + loss_frac * spec.ch_max_kwh - spec.s_min
            # Branch B (r >= r_kink): S_hi(r) = D + loss_frac*dis_max/eta_rt - r/eta_rt >= s_min
            # => r <= eta_rt * (D - s_min) + loss_frac * dis_max
            r_b = (
                spec.eta_rt * (spec.demand_kwh - spec.s_min)
                + loss_frac * spec.dis_max_kwh
            )
            r_max = min(spec.dis_max_kwh, max(0.0, min(r_a, r_b)))
            if r_kink <= 0.0:
                r_max = min(spec.dis_max_kwh, max(0.0, r_b))
            elif r_kink >= spec.dis_max_kwh:
                r_max = min(spec.dis_max_kwh, max(0.0, r_a))
            else:
                # At r_kink, S_hi(r_kink) = D - r_kink + loss_frac * ch_max
                s_hi_kink = spec.demand_kwh - r_kink + loss_frac * spec.ch_max_kwh
                if s_hi_kink >= spec.s_min:
                    r_max = min(spec.dis_max_kwh, max(r_kink, r_b))
                else:
                    r_max = min(r_kink, max(0.0, r_a))
            return -r_max / spec.eta_d

        # Root lies in (0, u_box_max]; solve for q = u / eta_c in [0, ch_max]
        # S_hi(q) = D + q + loss_frac * min(ch_max - q, dis_max / eta_rt)
        q_kink = spec.ch_max_kwh - spec.dis_max_kwh / spec.eta_rt
        # Branch A (q <= q_kink): S_hi(q) = D + q + loss_frac * dis_max / eta_rt >= s_min
        q_a = (
            spec.s_min - spec.demand_kwh - loss_frac * (spec.dis_max_kwh / spec.eta_rt)
        )
        # Branch B (q >= q_kink): S_hi(q) = D + loss_frac * ch_max + eta_rt * q >= s_min
        q_b = (spec.s_min - spec.demand_kwh - loss_frac * spec.ch_max_kwh) / spec.eta_rt
        if q_kink <= 0.0:
            q_min = max(0.0, min(spec.ch_max_kwh, q_b))
        elif q_kink >= spec.ch_max_kwh:
            q_min = max(0.0, min(spec.ch_max_kwh, q_a))
        else:
            s_hi_kink = (
                spec.demand_kwh + q_kink + loss_frac * (spec.dis_max_kwh / spec.eta_rt)
            )
            if s_hi_kink >= spec.s_min:
                q_min = max(0.0, min(q_kink, q_a))
            else:
                q_min = max(q_kink, min(spec.ch_max_kwh, q_b))
        return spec.eta_c * q_min

    u_feas_min = max(u_box_min, _u_lower_for_smin())
    u_feas_max = min(u_box_max, u_upper_smax)

    tol = 1e-11 * max(1.0, u_box_max - u_box_min)
    if u_feas_min > u_feas_max + tol:
        raise ValueError(
            "Infeasible single-step dispatch: thermal demand/solar cannot be balanced "
            "within generator and PTES power limits"
        )
    if u_feas_min > u_feas_max:
        mid = min(max(0.5 * (u_feas_min + u_feas_max), u_box_min), u_box_max)
        u_feas_min = mid
        u_feas_max = mid

    # Gather all exact candidate breakpoints of h_t(u) in [u_feas_min, u_feas_max]
    raw_u: list[float] = [u_feas_min, u_feas_max]
    if u_feas_min < 0.0 < u_feas_max:
        raw_u.append(0.0)

    # Kinks of delta_max(u)
    q_kink_pos = spec.ch_max_kwh - spec.dis_max_kwh / spec.eta_rt
    if 0.0 < q_kink_pos < spec.ch_max_kwh:
        raw_u.append(spec.eta_c * q_kink_pos)
    r_kink_neg = spec.dis_max_kwh - spec.eta_rt * spec.ch_max_kwh
    if 0.0 < r_kink_neg < spec.dis_max_kwh:
        raw_u.append(-r_kink_neg / spec.eta_d)

    # Breakpoints where S_lo(u) or S_hi(u) hits any breakpoint of G_t(S) or s_star
    s_targets = set(spec.g_breaks)
    s_targets.add(spec.s_star)

    for b_val in s_targets:
        # 1. S_lo(u) == b_val
        diff = b_val - spec.demand_kwh
        if diff >= 0.0:
            raw_u.append(spec.eta_c * diff)
        else:
            raw_u.append(diff / spec.eta_d)

        # 2. S_hi(u) == b_val (only relevant when loss_frac > 0)
        if loss_frac > 1e-15:
            # u >= 0, branch 1 (delta_max = dis_max / eta_rt):
            q1 = b_val - spec.demand_kwh - loss_frac * (spec.dis_max_kwh / spec.eta_rt)
            if 0.0 <= q1 <= spec.ch_max_kwh:
                raw_u.append(spec.eta_c * q1)
            # u >= 0, branch 2 (delta_max = ch_max - q):
            q2 = (b_val - spec.demand_kwh - loss_frac * spec.ch_max_kwh) / spec.eta_rt
            if 0.0 <= q2 <= spec.ch_max_kwh:
                raw_u.append(spec.eta_c * q2)
            # u <= 0, branch 1 (delta_max = ch_max):
            r1 = spec.demand_kwh + loss_frac * spec.ch_max_kwh - b_val
            if 0.0 <= r1 <= spec.dis_max_kwh:
                raw_u.append(-r1 / spec.eta_d)
            # u <= 0, branch 2 (delta_max = (dis_max - r) / eta_rt):
            r2 = spec.eta_rt * (spec.demand_kwh - b_val) + loss_frac * spec.dis_max_kwh
            if 0.0 <= r2 <= spec.dis_max_kwh:
                raw_u.append(-r2 / spec.eta_d)

    # Filter to [u_feas_min, u_feas_max], sort, and deduplicate
    filtered = sorted(u for u in raw_u if u_feas_min - tol <= u <= u_feas_max + tol)
    clamped = [min(max(u, u_feas_min), u_feas_max) for u in filtered]
    dedup_tol = 1e-12 * max(1.0, u_feas_max - u_feas_min)
    u_pts: list[float] = []
    for u in clamped:
        if not u_pts or u - u_pts[-1] > dedup_tol:
            u_pts.append(u)
    if u_pts[-1] < u_feas_max:
        if u_feas_max - u_pts[-1] <= dedup_tol:
            u_pts[-1] = u_feas_max
        else:
            u_pts.append(u_feas_max)

    if len(u_pts) == 1:
        return _StepCostPWL(
            u_min=u_feas_min,
            u_max=u_feas_max,
            v0=-u_feas_max,
            g_segments=(),
        )

    # Evaluate exact h_t(u) and take lower convex hull to eliminate any 1-ULP collinearity
    pts_uh: list[tuple[float, float]] = [
        (u, _solve_step_primal(spec, u)[5]) for u in u_pts
    ]

    hull: list[tuple[float, float]] = []
    for pt in pts_uh:
        while len(hull) >= 2:
            x1, y1 = hull[-2]
            x2, y2 = hull[-1]
            x3, y3 = pt
            # Cross product (p2 - p1) x (p3 - p2) <= 0 means non-strictly-convex (collinear or concave jitter)
            slope_prev = (y2 - y1) / (x2 - x1)
            slope_next = (y3 - y2) / (x3 - x2)
            slope_tol = 1e-12 * max(1.0, abs(slope_prev), abs(slope_next))
            if slope_next <= slope_prev + slope_tol:
                hull.pop()
            else:
                break
        hull.append(pt)

    # Build h_t segments (slope, width) in increasing u, then reflect to g_t(v) = h_t(-v)
    # For h_t: slopes m_1 < m_2 < ... < m_K with widths w_1, ..., w_K.
    # For g_t: v0 = -u_K, segments in increasing v have slopes -m_K < ... < -m_1 and widths w_K, ..., w_1.
    g_segs: list[tuple[float, float]] = []
    for idx in range(len(hull) - 1, 0, -1):
        u_lo, h_lo = hull[idx - 1]
        u_hi, h_hi = hull[idx]
        width = u_hi - u_lo
        if width <= 0.0:
            continue
        slope_h = (h_hi - h_lo) / width
        slope_g = -slope_h
        if slope_g == 0.0:
            slope_g = 0.0  # normalize -0.0
        g_segs.append((slope_g, width))

    return _StepCostPWL(
        u_min=hull[0][0],
        u_max=hull[-1][0],
        v0=-hull[-1][0],
        g_segments=tuple(g_segs),
    )


# ---------------------------------------------------------------------------
# Deterministic Treap for O(log N) Backward Slope Trick with Contractive Scaling
# ---------------------------------------------------------------------------
class _TreapNode:
    __slots__ = (
        "slope",
        "width",
        "sub_width",
        "lazy_alpha",
        "prio",
        "left",
        "right",
    )

    def __init__(self, slope: float, width: float, prio: int) -> None:
        self.slope: float = slope
        self.width: float = width
        self.sub_width: float = width
        self.lazy_alpha: float = 1.0
        self.prio: int = prio
        self.left: _TreapNode | None = None
        self.right: _TreapNode | None = None


class _SlopeTreap:
    """Deterministic Treap storing sorted (slope, width) pieces of convex PWL V_t."""

    __slots__ = ("root", "_seq")

    def __init__(self) -> None:
        self.root: _TreapNode | None = None
        self._seq: int = 0

    def _next_prio(self) -> int:
        self._seq += 1
        x = (self._seq + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        x = ((x ^ (x >> 30)) * 0xBF58476D1CE4E5B9) & 0xFFFFFFFFFFFFFFFF
        x = ((x ^ (x >> 27)) * 0x94D049BB133111EB) & 0xFFFFFFFFFFFFFFFF
        return (x ^ (x >> 31)) & 0xFFFFFFFFFFFFFFFF

    @staticmethod
    def _recalc(node: _TreapNode) -> None:
        lw = node.left.sub_width if node.left is not None else 0.0
        rw = node.right.sub_width if node.right is not None else 0.0
        node.sub_width = lw + node.width + rw

    @classmethod
    def _apply_scale(cls, node: _TreapNode, alpha: float) -> None:
        # Contractive slope scaling (alpha in (0, 1]) + bounded width expansion.
        s_new = node.slope * alpha
        node.slope = 0.0 if s_new == 0.0 else s_new
        node.width /= alpha
        node.sub_width /= alpha
        node.lazy_alpha *= alpha
        if node.lazy_alpha < _LAZY_PUSH_THRESHOLD and (
            node.left is not None or node.right is not None
        ):
            cls._push_down(node)

    @classmethod
    def _push_down(cls, node: _TreapNode) -> None:
        la = node.lazy_alpha
        if la != 1.0:
            if node.left is not None:
                cls._apply_scale(node.left, la)
            if node.right is not None:
                cls._apply_scale(node.right, la)
            node.lazy_alpha = 1.0

    @classmethod
    def _merge(
        cls, left: _TreapNode | None, right: _TreapNode | None
    ) -> _TreapNode | None:
        if left is None:
            return right
        if right is None:
            return left
        if left.prio > right.prio:
            cls._push_down(left)
            left.right = cls._merge(left.right, right)
            cls._recalc(left)
            return left
        cls._push_down(right)
        right.left = cls._merge(left, right.left)
        cls._recalc(right)
        return right

    @classmethod
    def _split_slope_lt(
        cls, node: _TreapNode | None, slope: float
    ) -> tuple[_TreapNode | None, _TreapNode | None]:
        """Split into (< slope) and (>= slope)."""
        if node is None:
            return None, None
        cls._push_down(node)
        if node.slope < slope:
            r1, r2 = cls._split_slope_lt(node.right, slope)
            node.right = r1
            cls._recalc(node)
            return node, r2
        l1, l2 = cls._split_slope_lt(node.left, slope)
        node.left = l2
        cls._recalc(node)
        return l1, node

    @classmethod
    def _split_slope_le(
        cls, node: _TreapNode | None, slope: float
    ) -> tuple[_TreapNode | None, _TreapNode | None]:
        """Split into (<= slope) and (> slope)."""
        if node is None:
            return None, None
        cls._push_down(node)
        if node.slope <= slope:
            r1, r2 = cls._split_slope_le(node.right, slope)
            node.right = r1
            cls._recalc(node)
            return node, r2
        l1, l2 = cls._split_slope_le(node.left, slope)
        node.left = l2
        cls._recalc(node)
        return l1, node

    def _split_by_width(
        self, node: _TreapNode | None, w: float
    ) -> tuple[_TreapNode | None, _TreapNode | None]:
        """Split off exact leftmost width w from node."""
        if node is None or w <= 0.0:
            return None, node
        if w >= node.sub_width:
            return node, None
        self._push_down(node)
        left_w = node.left.sub_width if node.left is not None else 0.0
        if w < left_w:
            l1, l2 = self._split_by_width(node.left, w)
            node.left = l2
            self._recalc(node)
            return l1, node
        if w == left_w:
            l1 = node.left
            node.left = None
            self._recalc(node)
            return l1, node
        mid_end = left_w + node.width
        if w < mid_end:
            take = w - left_w
            rem = node.width - take
            old_left = node.left
            node.left = None
            node.width = rem
            self._recalc(node)
            if take > 0.0:
                piece = _TreapNode(node.slope, take, self._next_prio())
                left_tree = self._merge(old_left, piece)
            else:
                left_tree = old_left
            return left_tree, node
        if w == mid_end:
            r2 = node.right
            node.right = None
            self._recalc(node)
            return node, r2
        r1, r2 = self._split_by_width(node.right, w - mid_end)
        node.right = r1
        self._recalc(node)
        return node, r2

    def total_width(self) -> float:
        return self.root.sub_width if self.root is not None else 0.0

    def reset_flat(self, width: float) -> None:
        if width > 0.0:
            self.root = _TreapNode(0.0, width, self._next_prio())
        else:
            self.root = None

    def insert(self, slope: float, width: float) -> None:
        if width <= 0.0:
            return
        s_norm = 0.0 if slope == 0.0 else slope
        left, ge_part = self._split_slope_lt(self.root, s_norm)
        mid, right = self._split_slope_le(ge_part, s_norm)
        merged_w = width + (mid.sub_width if mid is not None else 0.0)
        new_node = _TreapNode(s_norm, merged_w, self._next_prio())
        self.root = self._merge(self._merge(left, new_node), right)

    def prefix_width_lt(self, slope: float) -> float:
        """Exact sum of widths of all pieces strictly less than slope."""
        total = 0.0
        node = self.root
        while node is not None:
            self._push_down(node)
            if node.slope < slope:
                if node.left is not None:
                    total += node.left.sub_width
                total += node.width
                node = node.right
            else:
                node = node.left
        return total

    def trim_left(self, amount: float) -> None:
        if amount <= 0.0 or self.root is None:
            return
        _, self.root = self._split_by_width(self.root, amount)

    def trim_right_to_keep(self, keep_width: float) -> None:
        if self.root is None:
            return
        if keep_width <= 0.0:
            self.root = None
            return
        if keep_width >= self.root.sub_width:
            return
        self.root, _ = self._split_by_width(self.root, keep_width)

    def scale(self, alpha: float) -> None:
        if self.root is not None:
            self._apply_scale(self.root, alpha)


def _offset_step_pwl(pwl: _StepCostPWL, offset_kwh: float) -> _StepCostPWL:
    """Re-express a step cost in the SoC change u - d + f (constant standby loss d).

    The waived loss f lies between 0 and d and costs _STANDBY_WAIVER_PENALTY_EUR_PER_KWH
    per kWh; it is the steepest segment at the end of the range it extends, so it is
    used only when u alone cannot keep the SoC within its bounds.
    """
    penalty = _STANDBY_WAIVER_PENALTY_EUR_PER_KWH
    if offset_kwh > 0.0:
        return _StepCostPWL(
            u_min=pwl.u_min - offset_kwh,
            u_max=pwl.u_max,
            v0=-pwl.u_max,
            g_segments=((-penalty, offset_kwh), *pwl.g_segments),
        )
    if offset_kwh < 0.0:
        return _StepCostPWL(
            u_min=pwl.u_min,
            u_max=pwl.u_max - offset_kwh,
            v0=-(pwl.u_max - offset_kwh),
            g_segments=(*pwl.g_segments, (penalty, -offset_kwh)),
        )
    return pwl


def _split_offset_step(
    u_net: float, offset_kwh: float, u_min: float, u_max: float
) -> tuple[float, float]:
    """Split the SoC change u_net = u - d + f into the physical u and waived loss f."""
    u_phys = min(max(u_net + offset_kwh, u_min), u_max)
    return u_phys, u_net + offset_kwh - u_phys


def _compute_feasibility_envelopes(
    *,
    e0: float,
    e_min: float,
    e_max: float,
    alpha_eff: float,
    u_mins: Sequence[float],
    u_maxs: Sequence[float],
    terminal_mode: str,
    terminal_target_kwh: float | None,
    terminal_min_kwh: float | None,
    terminal_max_kwh: float | None,
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Compute forward reachability and forward-intersected backward feasibility envelopes."""
    n_steps = len(u_mins)
    span = max(1.0, e_max - e_min, abs(e_max))
    tol = 1e-9 * span

    # 1. Contractive forward reachability envelope [fwd_min[t], fwd_max[t]]
    fwd_min = [0.0] * (n_steps + 1)
    fwd_max = [0.0] * (n_steps + 1)
    fwd_min[0] = e0
    fwd_max[0] = e0

    for t in range(n_steps):
        lo = max(e_min, alpha_eff * fwd_min[t] + u_mins[t])
        hi = min(e_max, alpha_eff * fwd_max[t] + u_maxs[t])
        if lo > hi + tol:
            raise ValueError(
                f"Infeasible PTES state reachability at step {t + 1}: [{lo}, {hi}]"
            )
        if lo > hi:
            mid = min(max(0.5 * (lo + hi), e_min), e_max)
            lo = mid
            hi = mid
        fwd_min[t + 1] = lo
        fwd_max[t + 1] = hi

    # 2. Terminal SoC box intersected with forward reachability at T
    mode = terminal_mode.lower().strip()
    if mode == "free":
        t_lo_req, t_hi_req = e_min, e_max
    elif mode in ("cyclic_ge", "cyclic_at_least"):
        t_lo_req, t_hi_req = e0, e_max
    elif mode in ("cyclic_eq", "cyclic"):
        t_lo_req, t_hi_req = e0, e0
    elif mode == "fixed":
        if terminal_target_kwh is None:
            raise ValueError(
                "terminal_target_kwh is required for terminal_mode='fixed'"
            )
        tgt = _require_finite_float(terminal_target_kwh, "terminal_target_kwh")
        t_lo_req, t_hi_req = tgt, tgt
    elif mode == "range":
        t_lo_req = (
            e_min
            if terminal_min_kwh is None
            else _require_finite_float(terminal_min_kwh, "terminal_min_kwh")
        )
        t_hi_req = (
            e_max
            if terminal_max_kwh is None
            else _require_finite_float(terminal_max_kwh, "terminal_max_kwh")
        )
        if t_lo_req > t_hi_req:
            raise ValueError("terminal_min_kwh must be <= terminal_max_kwh")
    else:
        raise ValueError(
            f"Unsupported terminal_mode {terminal_mode!r}; expected one of "
            "'free', 'cyclic_ge', 'cyclic_eq', 'fixed', 'range'"
        )

    term_lo = max(t_lo_req, fwd_min[n_steps])
    term_hi = min(t_hi_req, fwd_max[n_steps])
    if term_lo > term_hi + tol:
        raise ValueError(
            f"Terminal SoC target [{t_lo_req}, {t_hi_req}] is unreachable; "
            f"forward-reachable range at T is [{fwd_min[n_steps]}, {fwd_max[n_steps]}]"
        )
    if term_lo > term_hi:
        mid = min(max(0.5 * (term_lo + term_hi), fwd_min[n_steps]), fwd_max[n_steps])
        term_lo = mid
        term_hi = mid

    # 3. Forward-intersected backward feasibility envelope (safe against tiny/zero alpha)
    feas_min = [0.0] * (n_steps + 1)
    feas_max = [0.0] * (n_steps + 1)
    feas_min[n_steps] = term_lo
    feas_max[n_steps] = term_hi

    for t in range(n_steps - 1, -1, -1):
        rhs_lo = feas_min[t + 1] - u_maxs[t]
        rhs_hi = feas_max[t + 1] - u_mins[t]
        if alpha_eff == 0.0:
            if rhs_lo > tol or rhs_hi < -tol:
                raise ValueError(
                    f"Infeasible backward reachability at step {t} with alpha=0"
                )
            feas_min[t] = fwd_min[t]
            feas_max[t] = fwd_max[t]
        else:
            y_fwd_lo = alpha_eff * fwd_min[t]
            y_fwd_hi = alpha_eff * fwd_max[t]
            inter_lo = max(y_fwd_lo, rhs_lo)
            inter_hi = min(y_fwd_hi, rhs_hi)
            if inter_lo > inter_hi + tol:
                raise ValueError(
                    f"Infeasible backward reachability at step {t}: [{inter_lo}, {inter_hi}]"
                )
            # Only divide by alpha_eff when strictly inside (y_fwd_lo, y_fwd_hi)
            if rhs_lo <= y_fwd_lo:
                lo_t = fwd_min[t]
            elif rhs_lo >= y_fwd_hi:
                lo_t = fwd_max[t]
            else:
                lo_t = min(fwd_max[t], max(fwd_min[t], rhs_lo / alpha_eff))

            if rhs_hi >= y_fwd_hi:
                hi_t = fwd_max[t]
            elif rhs_hi <= y_fwd_lo:
                hi_t = fwd_min[t]
            else:
                hi_t = max(fwd_min[t], min(fwd_max[t], rhs_hi / alpha_eff))

            if lo_t > hi_t:
                mid = min(max(0.5 * (lo_t + hi_t), fwd_min[t]), fwd_max[t])
                lo_t = mid
                hi_t = mid

            feas_min[t] = lo_t
            feas_max[t] = hi_t

    return fwd_min, fwd_max, feas_min, feas_max


def optimize_seasonal_ptes_dispatch(params: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact optimal seasonal SDH+PTES dispatch via Backward Slope Trick DP.

    Uses contractive Backward Slope Trick DP (scaling slopes by alpha <= 1) and
    contractive Forward Primal Rollout (E_{t+1} = alpha * E_t + u_t*) with zero
    /alpha blowup, zero slope overflow, and unified alpha == 0 / subnormal handling.
    Compares against a solar-first greedy baseline under the identical
    forward-intersected terminal feasibility envelope.

    Args:
        params: Input dict with keys:
            - demand_kw (Sequence[float]): District heating thermal demand (kW_th).
            - solar_available_kw (float | Sequence[float]): Available solar thermal power (kW_th).
            - electricity_price_eur_per_kwh (float | Sequence[float]): Electricity price (EUR/kWh_e).
            - backup_heat_price_eur_per_kwh (float | Sequence[float]): Backup heat price (EUR/kWh_th).
              Alternatively pass fuel_price_eur_per_kwh + backup_boiler_efficiency.
            - dt_hours (float, optional): Timestep duration (h, default 1.0).
            - ptes_capacity_kwh (float): Usable PTES capacity E_max (kWh_th, >= 0).
            - ptes_min_soc_kwh (float, optional): Minimum SoC E_min (kWh_th, default 0.0).
            - ptes_initial_soc_kwh (float, optional): Initial SoC E_0 (kWh_th, default 0.5*E_max).
            - ptes_max_charge_kw (float): Max PTES charging power (kW_th, >= 0).
            - ptes_max_discharge_kw (float): Max PTES discharging power (kW_th, >= 0).
            - eta_charge (float, optional): PTES charge HX efficiency in (0, 1] (default 0.98).
            - eta_discharge (float, optional): PTES discharge HX efficiency in (0, 1] (default 0.98).
            - alpha (float, optional): Per-step standby retention in [0, 1] (default 0.9999).
            - standby_offset_loss_kw (float | Sequence[float], optional): Constant standby
              loss on top of (1 - alpha) * E (kW_th, default 0): E' = alpha E + u - d. With E
              the heat above T_min this is the loss of a store at T_min to its surroundings.
              Where E would leave [E_min, E_max] and charge/discharge cannot prevent it, the
              loss is waived (store held at its floor) and reported as standby_loss_waived_kwh.
            - throughput_cost_eur_per_kwh (float, optional): Symmetric charge/discharge cost (EUR/kWh_th, default 0.0).
            - charge_cost_eur_per_kwh (float, optional): Charge throughput cost override (EUR/kWh_th).
            - discharge_cost_eur_per_kwh (float, optional): Discharge throughput cost override (EUR/kWh_th).
            - hp_max_thermal_kw (float, optional): Booster HP thermal capacity (kW_th, default 0.0).
            - hp_cop (float | Sequence[float], optional): Booster HP COP series (default 3.5).
            - hp_om_eur_per_kwh (float, optional): Variable HP O&M cost (EUR/kWh_th, default 0.0).
            - backup_max_power_kw (float | None, optional): Backup boiler capacity (kW_th, None=unbounded).
            - backup_om_eur_per_kwh (float, optional): Variable backup O&M cost (EUR/kWh_th, default 0.0).
            - solar_pump_electric_fraction (float, optional): Pump kWh_e/kWh_th solar (default 0.015).
            - solar_om_eur_per_kwh (float, optional): Variable solar O&M cost (EUR/kWh_th, default 0.0).
            - allow_solar_curtailment (bool, optional): Allow solar curtailment (default True).
            - terminal_mode (str, optional): "free" | "cyclic_ge" | "cyclic_eq" | "fixed" | "range".
            - terminal_target_kwh (float, optional): Target E_T for "fixed" mode.
            - terminal_min_kwh (float, optional): Lower E_T for "range" mode.
            - terminal_max_kwh (float, optional): Upper E_T for "range" mode.

    Returns:
        Dict with optimal and baseline trajectories, costs, savings, PTES utilization
        efficiency, solar curtailment, and exact energy-balance residuals.
    """
    raw_demand = params["demand_kw"]
    if not isinstance(raw_demand, Sequence) or isinstance(raw_demand, (str, bytes)):
        raise ValueError("demand_kw must be a non-empty sequence")
    n_steps = len(raw_demand)
    if n_steps == 0:
        raise ValueError("demand_kw must not be empty")

    dt_hours = _require_finite_float(params.get("dt_hours", 1.0), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("dt_hours must be > 0")

    demand_kw = _as_series(raw_demand, n_steps, "demand_kw")
    for idx, val in enumerate(demand_kw):
        if val < 0.0:
            raise ValueError(f"demand_kw[{idx}] must be >= 0")

    solar_avail_kw = _as_series(
        params.get("solar_available_kw", 0.0), n_steps, "solar_available_kw"
    )
    for idx, val in enumerate(solar_avail_kw):
        if val < 0.0:
            raise ValueError(f"solar_available_kw[{idx}] must be >= 0")

    elec_price = _as_series(
        params["electricity_price_eur_per_kwh"],
        n_steps,
        "electricity_price_eur_per_kwh",
    )

    if "backup_heat_price_eur_per_kwh" in params:
        backup_price = _as_series(
            params["backup_heat_price_eur_per_kwh"],
            n_steps,
            "backup_heat_price_eur_per_kwh",
        )
    else:
        fuel_price = _as_series(
            params.get("fuel_price_eur_per_kwh", 0.07),
            n_steps,
            "fuel_price_eur_per_kwh",
        )
        eta_b = _require_finite_float(
            params.get("backup_boiler_efficiency", _DEFAULT_GAS_BOILER_EFFICIENCY),
            "backup_boiler_efficiency",
        )
        if not (0.0 < eta_b <= 1.0):
            raise ValueError("backup_boiler_efficiency must be in (0, 1]")
        backup_price = [fp / eta_b for fp in fuel_price]

    e_max = _require_finite_float(params["ptes_capacity_kwh"], "ptes_capacity_kwh")
    e_min = _require_finite_float(
        params.get("ptes_min_soc_kwh", 0.0), "ptes_min_soc_kwh"
    )
    if e_min < 0.0 or e_max < e_min:
        raise ValueError("Require 0 <= ptes_min_soc_kwh <= ptes_capacity_kwh")

    e0_default = e_min + 0.5 * (e_max - e_min)
    e0 = _require_finite_float(
        params.get("ptes_initial_soc_kwh", e0_default), "ptes_initial_soc_kwh"
    )
    if not (e_min - 1e-9 <= e0 <= e_max + 1e-9):
        raise ValueError(
            "ptes_initial_soc_kwh must lie in [ptes_min_soc_kwh, ptes_capacity_kwh]"
        )
    e0 = min(max(e0, e_min), e_max)

    p_ch_max = _require_finite_float(params["ptes_max_charge_kw"], "ptes_max_charge_kw")
    p_dis_max = _require_finite_float(
        params["ptes_max_discharge_kw"], "ptes_max_discharge_kw"
    )
    if p_ch_max < 0.0 or p_dis_max < 0.0:
        raise ValueError("ptes_max_charge_kw and ptes_max_discharge_kw must be >= 0")

    eta_c = _require_finite_float(params.get("eta_charge", 0.98), "eta_charge")
    eta_d = _require_finite_float(params.get("eta_discharge", 0.98), "eta_discharge")
    if not (0.0 < eta_c <= 1.0) or not (0.0 < eta_d <= 1.0):
        raise ValueError("eta_charge and eta_discharge must be in (0, 1]")

    alpha_raw = _require_finite_float(params.get("alpha", 0.9999), "alpha")
    if not (0.0 <= alpha_raw <= 1.0):
        raise ValueError("alpha must be in [0, 1]")
    alpha_eff = 0.0 if alpha_raw < _ALPHA_ZERO_THRESHOLD else alpha_raw
    offset_kw = _as_series(
        params.get("standby_offset_loss_kw", 0.0), n_steps, "standby_offset_loss_kw"
    )
    offset_kwh = [d * dt_hours for d in offset_kw]

    tp_default = _require_finite_float(
        params.get("throughput_cost_eur_per_kwh", 0.0), "throughput_cost_eur_per_kwh"
    )
    c_ch = _require_finite_float(
        params.get("charge_cost_eur_per_kwh", tp_default), "charge_cost_eur_per_kwh"
    )
    c_dis = _require_finite_float(
        params.get("discharge_cost_eur_per_kwh", tp_default),
        "discharge_cost_eur_per_kwh",
    )
    if c_ch < 0.0 or c_dis < 0.0:
        raise ValueError("PTES throughput costs must be >= 0")

    hp_max_kw = _require_finite_float(
        params.get("hp_max_thermal_kw", 0.0), "hp_max_thermal_kw"
    )
    if hp_max_kw < 0.0:
        raise ValueError("hp_max_thermal_kw must be >= 0")
    hp_cop = _as_series(params.get("hp_cop", 3.5), n_steps, "hp_cop")
    for idx, val in enumerate(hp_cop):
        if val <= 0.0:
            raise ValueError(f"hp_cop[{idx}] must be > 0")
    hp_om = _require_finite_float(
        params.get("hp_om_eur_per_kwh", 0.0), "hp_om_eur_per_kwh"
    )

    backup_max_raw = params.get("backup_max_power_kw")
    backup_max_kwh: float | None = None
    if backup_max_raw is not None:
        b_kw = _require_finite_float(backup_max_raw, "backup_max_power_kw")
        if b_kw < 0.0:
            raise ValueError("backup_max_power_kw must be >= 0")
        backup_max_kwh = b_kw * dt_hours
    backup_om = _require_finite_float(
        params.get("backup_om_eur_per_kwh", 0.0), "backup_om_eur_per_kwh"
    )

    pump_frac = _require_finite_float(
        params.get("solar_pump_electric_fraction", _DEFAULT_PUMP_ELECTRIC_FRACTION),
        "solar_pump_electric_fraction",
    )
    if pump_frac < 0.0:
        raise ValueError("solar_pump_electric_fraction must be >= 0")
    solar_om = _require_finite_float(
        params.get("solar_om_eur_per_kwh", 0.0), "solar_om_eur_per_kwh"
    )
    allow_curtail = bool(params.get("allow_solar_curtailment", True))

    terminal_mode = str(params.get("terminal_mode", "free"))
    terminal_target_kwh = params.get("terminal_target_kwh")
    terminal_min_kwh = params.get("terminal_min_kwh")
    terminal_max_kwh = params.get("terminal_max_kwh")

    # Build per-step exact LP specifications & PWL cost reflections
    ch_max_kwh = p_ch_max * dt_hours
    dis_max_kwh = p_dis_max * dt_hours
    hp_max_kwh = hp_max_kw * dt_hours

    specs: list[_StepSpec] = []
    pwls: list[_StepCostPWL] = []
    u_mins: list[float] = []
    u_maxs: list[float] = []
    u_phys_mins: list[float] = []
    u_phys_maxs: list[float] = []

    for t in range(n_steps):
        c_sol_t = pump_frac * elec_price[t] + solar_om
        c_hp_t = elec_price[t] / hp_cop[t] + hp_om
        c_boiler_t = backup_price[t] + backup_om
        spec = _build_step_spec(
            demand_kwh=demand_kw[t] * dt_hours,
            sol_avail_kwh=solar_avail_kw[t] * dt_hours,
            allow_solar_curtailment=allow_curtail,
            hp_max_kwh=hp_max_kwh,
            boiler_max_kwh=backup_max_kwh,
            ch_max_kwh=ch_max_kwh,
            dis_max_kwh=dis_max_kwh,
            c_sol=c_sol_t,
            c_hp=c_hp_t,
            c_boiler=c_boiler_t,
            c_ch=c_ch,
            c_dis=c_dis,
            eta_c=eta_c,
            eta_d=eta_d,
        )
        pwl = _build_step_cost_pwl(spec)
        u_phys_mins.append(pwl.u_min)
        u_phys_maxs.append(pwl.u_max)
        pwl = _offset_step_pwl(pwl, offset_kwh[t])
        specs.append(spec)
        pwls.append(pwl)
        u_mins.append(pwl.u_min)
        u_maxs.append(pwl.u_max)

    # 1. Forward reachability & forward-intersected backward feasibility envelope
    fwd_min, fwd_max, feas_min, feas_max = _compute_feasibility_envelopes(
        e0=e0,
        e_min=e_min,
        e_max=e_max,
        alpha_eff=alpha_eff,
        u_mins=u_mins,
        u_maxs=u_maxs,
        terminal_mode=terminal_mode,
        terminal_target_kwh=terminal_target_kwh,
        terminal_min_kwh=terminal_min_kwh,
        terminal_max_kwh=terminal_max_kwh,
    )

    # 2. Backward Slope Trick DP (t = T-1 down to 0)
    span = max(1.0, e_max - e_min, abs(e_max))
    tol = 1e-9 * span

    treap = _SlopeTreap()
    l_v = feas_min[n_steps]
    treap.reset_flat(max(0.0, feas_max[n_steps] - feas_min[n_steps]))

    policies: list[_StepPolicy | None] = [None] * n_steps

    for t in range(n_steps - 1, -1, -1):
        pwl = pwls[t]

        # Record exact policy entries BEFORE inserting g_t pieces into V_{t+1}
        entries: list[tuple[float, float]] = []
        for s_g, w_g in pwl.g_segments:
            x_v = l_v + treap.prefix_width_lt(s_g)
            entries.append((x_v, w_g))
        policies[t] = _StepPolicy(v0=pwl.v0, entries=tuple(entries))

        # Infimal convolution W_t = V_{t+1} (+) g_t
        for s_g, w_g in pwl.g_segments:
            treap.insert(s_g, w_g)
        l_w = l_v + pwl.v0
        r_w = l_w + treap.total_width()

        # Contractive domain transition V_t(E) = W_t(alpha_eff * E) on [fwd_min[t], fwd_max[t]]
        if alpha_eff == 0.0:
            if 0.0 < l_w - tol or 0.0 > r_w + tol:
                raise ValueError(f"Infeasible DP state at step {t} with alpha=0")
            l_v = fwd_min[t]
            treap.reset_flat(max(0.0, fwd_max[t] - fwd_min[t]))
        else:
            y_box_lo = alpha_eff * fwd_min[t]
            y_box_hi = alpha_eff * fwd_max[t]
            y_lo = max(l_w, y_box_lo)
            y_hi = min(r_w, y_box_hi)
            if y_lo > y_hi + tol:
                raise ValueError(
                    f"Infeasible DP state at step {t}: y range [{y_lo}, {y_hi}]"
                )
            if y_lo > y_hi:
                mid_y = min(max(0.5 * (y_lo + y_hi), y_box_lo), y_box_hi)
                y_lo = mid_y
                y_hi = mid_y

            trim_left = max(0.0, y_lo - l_w)
            keep_w = max(0.0, y_hi - y_lo)
            treap.trim_left(trim_left)
            treap.trim_right_to_keep(keep_w)

            # Safe domain endpoint scaling without /alpha overflow
            if y_lo <= y_box_lo:
                l_new = fwd_min[t]
            elif y_lo >= y_box_hi:
                l_new = fwd_max[t]
            else:
                l_new = min(fwd_max[t], max(fwd_min[t], y_lo / alpha_eff))

            if y_hi >= y_box_hi:
                r_new = fwd_max[t]
            elif y_hi <= y_box_lo:
                r_new = fwd_min[t]
            else:
                r_new = max(fwd_min[t], min(fwd_max[t], y_hi / alpha_eff))

            if l_new >= r_new:
                mid_e = min(max(0.5 * (l_new + r_new), fwd_min[t]), fwd_max[t])
                l_v = mid_e
                treap.root = None
            else:
                l_v = l_new
                treap.scale(alpha_eff)
                # Ensure tree width never exceeds [l_new, r_new] by float ULP
                treap.trim_right_to_keep(r_new - l_new)

    # 3. Contractive Forward Primal Rollout (t = 0 to T-1)
    soc_opt: list[float] = [e0]
    sol_used_kw_opt: list[float] = []
    sol_curt_kw_opt: list[float] = []
    hp_kw_opt: list[float] = []
    boiler_kw_opt: list[float] = []
    ch_kw_opt: list[float] = []
    dis_kw_opt: list[float] = []
    step_cost_opt: list[float] = []
    hp_elec_kwh_opt: list[float] = []
    pump_elec_kwh_opt: list[float] = []
    standby_loss_kwh_opt: list[float] = []
    waived_kwh_opt: list[float] = []
    conv_loss_kwh_opt: list[float] = []
    max_bus_err = 0.0

    e_curr = e0
    for t in range(n_steps):
        pol = policies[t]
        assert pol is not None
        y = alpha_eff * e_curr

        v = pol.v0
        for x_v, w_g in pol.entries:
            a_pt = x_v + v
            if y <= a_pt:
                break
            b_pt = a_pt + w_g
            if y <= b_pt:
                v += y - a_pt
                break
            v += w_g
        u_raw = -v

        # Clamp strictly into exact step + forward-backward feasibility envelope
        e_lo_step = max(feas_min[t + 1], y + u_mins[t])
        e_hi_step = min(feas_max[t + 1], y + u_maxs[t])
        if e_lo_step > e_hi_step:
            mid = min(
                max(0.5 * (e_lo_step + e_hi_step), feas_min[t + 1]), feas_max[t + 1]
            )
            e_lo_step = mid
            e_hi_step = mid
        e_next = min(max(y + u_raw, e_lo_step), e_hi_step)
        u_star = min(max(e_next - y, u_mins[t]), u_maxs[t])
        e_next = y + u_star

        spec = specs[t]
        u_phys, waived = _split_offset_step(
            u_star, offset_kwh[t], u_phys_mins[t], u_phys_maxs[t]
        )
        q_sol, q_hp, q_boiler, q_ch, q_dis, c_step = _solve_step_primal(
            spec, u_phys, allow_simultaneous_burn=True
        )
        bus_err = abs(
            math.fsum([q_sol, q_hp, q_boiler, q_dis, -q_ch, -spec.demand_kwh])
        )
        if bus_err > max_bus_err:
            max_bus_err = bus_err

        sol_used_kw_opt.append(q_sol / dt_hours)
        sol_curt_kw_opt.append(max(0.0, spec.sol_max_kwh - q_sol) / dt_hours)
        hp_kw_opt.append(q_hp / dt_hours)
        boiler_kw_opt.append(q_boiler / dt_hours)
        ch_kw_opt.append(q_ch / dt_hours)
        dis_kw_opt.append(q_dis / dt_hours)
        step_cost_opt.append(c_step)
        hp_elec_kwh_opt.append(q_hp / hp_cop[t])
        pump_elec_kwh_opt.append(pump_frac * q_sol)
        standby_loss_kwh_opt.append(
            math.fsum([(1.0 - alpha_eff) * e_curr, offset_kwh[t], -waived])
        )
        waived_kwh_opt.append(waived)
        conv_loss_kwh_opt.append(
            math.fsum([(1.0 - eta_c) * q_ch, (1.0 / eta_d - 1.0) * q_dis])
        )
        e_curr = e_next
        soc_opt.append(e_curr)

    # 4. Naive Solar-First Greedy Baseline under the same SoC and terminal constraints
    soc_base: list[float] = [e0]
    sol_used_kw_base: list[float] = []
    hp_kw_base: list[float] = []
    boiler_kw_base: list[float] = []
    ch_kw_base: list[float] = []
    dis_kw_base: list[float] = []
    step_cost_base: list[float] = []
    waived_kwh_base: list[float] = []

    # The baseline stays inside the envelope reachable without waived standby loss when
    # the horizon has one; otherwise it shares the optimizer's envelope (waivers included).
    base_u_mins: Sequence[float] = u_mins
    base_u_maxs: Sequence[float] = u_maxs
    base_feas_min, base_feas_max = feas_min, feas_max
    if any(d != 0.0 for d in offset_kwh):
        u_net_mins = [lo - d for lo, d in zip(u_phys_mins, offset_kwh)]
        u_net_maxs = [hi - d for hi, d in zip(u_phys_maxs, offset_kwh)]
        try:
            _, _, base_feas_min, base_feas_max = _compute_feasibility_envelopes(
                e0=e0,
                e_min=e_min,
                e_max=e_max,
                alpha_eff=alpha_eff,
                u_mins=u_net_mins,
                u_maxs=u_net_maxs,
                terminal_mode=terminal_mode,
                terminal_target_kwh=terminal_target_kwh,
                terminal_min_kwh=terminal_min_kwh,
                terminal_max_kwh=terminal_max_kwh,
            )
            base_u_mins, base_u_maxs = u_net_mins, u_net_maxs
        except ValueError:
            pass

    e_b = e0
    for t in range(n_steps):
        spec = specs[t]
        y_b = alpha_eff * e_b
        u_lo_b = max(base_u_mins[t], base_feas_min[t + 1] - y_b)
        u_hi_b = min(base_u_maxs[t], base_feas_max[t + 1] - y_b)
        if u_lo_b > u_hi_b:
            mid_u = min(max(0.5 * (u_lo_b + u_hi_b), base_u_mins[t]), base_u_maxs[t])
            u_lo_b = mid_u
            u_hi_b = mid_u

        surplus = spec.sol_max_kwh - spec.demand_kwh
        if surplus > 0.0:
            u_greedy = eta_c * min(surplus, ch_max_kwh)
        elif surplus < 0.0:
            u_greedy = -min(-surplus, dis_max_kwh) / eta_d
        else:
            u_greedy = 0.0

        # Like the optimizer, waive standby loss only when no physical u keeps E feasible.
        u_net_lo = max(u_lo_b, u_phys_mins[t] - offset_kwh[t])
        u_net_hi = min(u_hi_b, u_phys_maxs[t] - offset_kwh[t])
        if u_net_lo <= u_net_hi:
            u_b = min(max(u_greedy - offset_kwh[t], u_net_lo), u_net_hi)
        else:
            # Nearest envelope point to the physical range: the smallest waiver.
            phys_hi = u_phys_maxs[t] - offset_kwh[t]
            u_b = u_lo_b if u_lo_b > phys_hi else u_hi_b
        e_b_next = y_b + u_b
        u_b_phys, waived_b = _split_offset_step(
            u_b, offset_kwh[t], u_phys_mins[t], u_phys_maxs[t]
        )
        waived_kwh_base.append(waived_b)

        q_sol_b, q_hp_b, q_boiler_b, q_ch_b, q_dis_b, c_step_b = _solve_step_primal(
            spec, u_b_phys, allow_simultaneous_burn=False
        )
        sol_used_kw_base.append(q_sol_b / dt_hours)
        hp_kw_base.append(q_hp_b / dt_hours)
        boiler_kw_base.append(q_boiler_b / dt_hours)
        ch_kw_base.append(q_ch_b / dt_hours)
        dis_kw_base.append(q_dis_b / dt_hours)
        step_cost_base.append(c_step_b)
        e_b = e_b_next
        soc_base.append(e_b)

    # Aggregate totals via math.fsum
    opt_cost = math.fsum(step_cost_opt)
    base_cost = math.fsum(step_cost_base)
    base_waived_kwh = math.fsum(waived_kwh_base)
    cost_savings = base_cost - opt_cost
    cost_savings_pct = (
        (cost_savings / abs(base_cost)) * 100.0 if abs(base_cost) > 1e-12 else 0.0
    )

    tot_demand_kwh = math.fsum(demand_kw) * dt_hours
    tot_sol_avail_kwh = math.fsum(solar_avail_kw) * dt_hours
    tot_sol_used_kwh = math.fsum(sol_used_kw_opt) * dt_hours
    tot_sol_curt_kwh = math.fsum(sol_curt_kw_opt) * dt_hours
    tot_hp_kwh = math.fsum(hp_kw_opt) * dt_hours
    tot_boiler_kwh = math.fsum(boiler_kw_opt) * dt_hours
    tot_ch_kwh = math.fsum(ch_kw_opt) * dt_hours
    tot_dis_kwh = math.fsum(dis_kw_opt) * dt_hours
    tot_hp_elec_kwh = math.fsum(hp_elec_kwh_opt)
    tot_pump_elec_kwh = math.fsum(pump_elec_kwh_opt)
    tot_standby_loss_kwh = math.fsum(standby_loss_kwh_opt)
    tot_conv_loss_kwh = math.fsum(conv_loss_kwh_opt)

    ptes_util_eff = tot_dis_kwh / tot_ch_kwh if tot_ch_kwh > 0.0 else 0.0
    storage_bal_err = abs(
        (soc_opt[-1] - soc_opt[0])
        - math.fsum(
            [tot_ch_kwh, -tot_dis_kwh, -tot_conv_loss_kwh, -tot_standby_loss_kwh]
        )
    )
    sys_bal_err = abs(
        (soc_opt[-1] - soc_opt[0])
        - math.fsum(
            [
                tot_sol_used_kwh,
                tot_hp_kwh,
                tot_boiler_kwh,
                -tot_demand_kwh,
                -tot_conv_loss_kwh,
                -tot_standby_loss_kwh,
            ]
        )
    )

    return {
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "alpha_effective": alpha_eff,
        "optimized_cost_eur": opt_cost,
        "baseline_cost_eur": base_cost,
        "cost_savings_eur": cost_savings,
        "cost_savings_pct": cost_savings_pct,
        "soc_kwh": soc_opt,
        "baseline_soc_kwh": soc_base,
        "solar_used_kw": sol_used_kw_opt,
        "solar_curtailed_kw": sol_curt_kw_opt,
        "hp_thermal_kw": hp_kw_opt,
        "backup_thermal_kw": boiler_kw_opt,
        "ptes_charge_kw": ch_kw_opt,
        "ptes_discharge_kw": dis_kw_opt,
        "step_cost_eur": step_cost_opt,
        "baseline_step_cost_eur": step_cost_base,
        "baseline_solar_used_kw": sol_used_kw_base,
        "baseline_hp_thermal_kw": hp_kw_base,
        "baseline_backup_thermal_kw": boiler_kw_base,
        "baseline_ptes_charge_kw": ch_kw_base,
        "baseline_ptes_discharge_kw": dis_kw_base,
        "baseline_standby_loss_waived_kwh": waived_kwh_base,
        "total_baseline_standby_loss_waived_kwh": base_waived_kwh,
        "forward_min_soc_kwh": fwd_min,
        "forward_max_soc_kwh": fwd_max,
        "feasible_min_soc_kwh": feas_min,
        "feasible_max_soc_kwh": feas_max,
        "total_demand_kwh": tot_demand_kwh,
        "total_solar_available_kwh": tot_sol_avail_kwh,
        "total_solar_used_kwh": tot_sol_used_kwh,
        "total_solar_curtailed_kwh": tot_sol_curt_kwh,
        "total_hp_thermal_kwh": tot_hp_kwh,
        "total_backup_thermal_kwh": tot_boiler_kwh,
        "total_ptes_charged_kwh": tot_ch_kwh,
        "total_ptes_discharged_kwh": tot_dis_kwh,
        "total_hp_electricity_kwh": tot_hp_elec_kwh,
        "total_pump_electricity_kwh": tot_pump_elec_kwh,
        "total_standby_loss_kwh": tot_standby_loss_kwh,
        "standby_offset_loss_kw": offset_kw,
        "standby_loss_waived_kwh": waived_kwh_opt,
        "total_standby_loss_waived_kwh": math.fsum(waived_kwh_opt),
        "total_conversion_loss_kwh": tot_conv_loss_kwh,
        "ptes_utilization_efficiency": ptes_util_eff,
        "ptes_utilization_efficiency_pct": ptes_util_eff * 100.0,
        "max_bus_balance_error_kwh": max_bus_err,
        "storage_balance_error_kwh": storage_bal_err,
        "system_energy_balance_error_kwh": sys_bal_err,
    }


# ---------------------------------------------------------------------------
# Subsystem 4: Integrated Solar Thermal + PTES District Heating Engine & KPIs
# ---------------------------------------------------------------------------
def _capital_recovery_factor(discount_rate: float, lifetime_years: int) -> float:
    if lifetime_years <= 0:
        raise ValueError("project_lifetime_years must be >= 1")
    if discount_rate < 0.0:
        raise ValueError("discount_rate must be >= 0")
    if discount_rate == 0.0:
        return 1.0 / lifetime_years
    factor = (1.0 + discount_rate) ** lifetime_years
    return discount_rate * factor / (factor - 1.0)


def calculate_solar_thermal_ptes(params: Mapping[str, Any]) -> dict[str, Any]:
    """Run integrated ISO 9806 solar thermal + stratified PTES seasonal district heating engine.

    Combines:
    1. ISO 9806 solar thermal collector field yield (IAM, stagnation clipping, pumping),
    2. Stratified N-layer PTES geometry & equivalent retention factor alpha
       (plus optional full N-layer stratified thermal simulation),
    3. Temperature-dependent booster heat pump COP schedule,
    4. Exact Backward Slope Trick DP optimal seasonal dispatch vs solar-first greedy baseline,
    5. Seasonal solar fraction, PTES seasonal utilization efficiency, LCOH (EUR/MWh_th),
       CO2 savings vs gas boiler baseline, and exact energy-balance conservation.

    Args:
        params: Top-level dict with nested or flat config sections:
            - collector (Mapping[str, Any]): Passed to calculate_solar_collector_field.
            - ptes (Mapping[str, Any]): Passed to calculate_ptes_geometry + dispatch PTES limits
              (ptes_max_charge_kw, ptes_max_discharge_kw, eta_charge, eta_discharge,
              initial_soc_fraction / ptes_initial_soc_kwh, ptes_min_soc_kwh, alpha override).
            - demand_kw (Sequence[float]): District heating load (kW_th).
            - electricity_price_eur_per_kwh (float | Sequence[float]): Electricity tariff.
            - backup_heat_price_eur_per_kwh (float | Sequence[float], optional): Backup heat cost.
            - fuel_price_eur_per_kwh (float | Sequence[float], optional): Gas fuel price if backup price omitted.
            - dt_hours (float, optional): Step duration (h, default 1.0).
            - heat_pump (Mapping[str, Any], optional): Booster HP config
              (max_thermal_kw, source_temp_c, supply_temp_c, carnot_efficiency, min_cop, max_cop, om_eur_per_kwh).
            - backup (Mapping[str, Any], optional): Backup boiler/grid config
              (max_power_kw, efficiency, emission_factor_kg_per_kwh_fuel, om_eur_per_kwh).
            - economics (Mapping[str, Any], optional): CAPEX/OPEX/CO2 parameters
              (collector_capex_eur_per_m2, ptes_capex_eur_per_m3, hp_capex_eur_per_kw,
              backup_capex_eur, fixed_om_eur_per_year, discount_rate, project_lifetime_years,
              grid_emission_factor_kg_per_kwh, gas_baseline_efficiency,
              gas_baseline_emission_factor_kg_per_kwh).
            - terminal_mode / terminal_target_kwh / terminal_min_kwh / terminal_max_kwh (optional).
            - run_stratified_simulation (bool, optional): Simulate N-layer PTES profile (default True).

    Returns:
        Comprehensive dict containing collector, ptes_geometry, stratified_ptes (if enabled),
        dispatch, and kpis (solar fraction, PTES utilization efficiency, LCOH, CO2 savings,
        and exact energy balance residuals).
    """
    dt_hours = _require_finite_float(params.get("dt_hours", 1.0), "dt_hours")
    if dt_hours <= 0.0:
        raise ValueError("dt_hours must be > 0")

    raw_demand = params["demand_kw"]
    if not isinstance(raw_demand, Sequence) or isinstance(raw_demand, (str, bytes)):
        raise ValueError("demand_kw must be a non-empty sequence")
    n_steps = len(raw_demand)
    if n_steps == 0:
        raise ValueError("demand_kw must not be empty")

    # 1. Collector field
    collector_in = dict(params["collector"])
    collector_in.setdefault("dt_hours", dt_hours)
    collector_res = calculate_solar_collector_field(collector_in)
    if len(collector_res["useful_thermal_power_kw"]) != n_steps:
        raise ValueError("Collector irradiance length must match demand_kw length")

    # 2. PTES geometry & equivalent retention alpha
    ptes_in = dict(params["ptes"])
    ptes_in.setdefault("dt_hours", dt_hours)
    geom = calculate_ptes_geometry(ptes_in)

    e_max = float(ptes_in.get("ptes_capacity_kwh", geom["usable_capacity_kwh"]))
    e_min = _require_finite_float(
        ptes_in.get("ptes_min_soc_kwh", 0.0), "ptes_min_soc_kwh"
    )
    if "ptes_initial_soc_kwh" in ptes_in:
        e0 = _require_finite_float(
            ptes_in["ptes_initial_soc_kwh"], "ptes_initial_soc_kwh"
        )
    else:
        init_frac = _require_finite_float(
            ptes_in.get("initial_soc_fraction", 0.5), "initial_soc_fraction"
        )
        if not (0.0 <= init_frac <= 1.0):
            raise ValueError("initial_soc_fraction must be in [0, 1]")
        e0 = e_min + init_frac * (e_max - e_min)

    alpha_dispatch = _require_finite_float(
        ptes_in.get("alpha", geom["equivalent_alpha"]), "alpha"
    )
    # The pit loses UA (T - T_env) to air (lid) and ground; with E = C (T - T_min) the
    # exact lumped step is E' = alpha E - (1 - alpha) C (T_min - T_env), so the dispatch
    # gets the T_min-to-surroundings part as a constant standby loss.
    ua_total = float(geom["ua_total_w_k"])
    standby_offset_kw = [0.0] * n_steps
    if ua_total > 0.0:
        t_amb_series = _as_series(
            collector_in["ambient_temp_c"], n_steps, "collector.ambient_temp_c"
        )
        t_gnd_series = _as_series(
            ptes_in.get("ground_temp_c", _DEFAULT_GROUND_TEMP_C),
            n_steps,
            "ptes.ground_temp_c",
        )
        ua_lid = float(geom["ua_lid_w_k"])
        ua_ground = ua_total - ua_lid
        offset_scale = (
            (1.0 - alpha_dispatch)
            * float(geom["total_capacitance_j_k"])
            / _JOULES_PER_KWH
            / dt_hours
        )
        standby_offset_kw = [
            offset_scale
            * (
                float(geom["t_min_c"])
                - (ua_lid * t_amb_series[t] + ua_ground * t_gnd_series[t]) / ua_total
            )
            for t in range(n_steps)
        ]

    # 3. Booster HP COP schedule
    hp_cfg = dict(params.get("heat_pump", {}))
    hp_max_kw = _require_finite_float(
        hp_cfg.get("max_thermal_kw", 0.0), "heat_pump.max_thermal_kw"
    )
    if "cop" in hp_cfg:
        hp_cop_series = _as_series(hp_cfg["cop"], n_steps, "heat_pump.cop")
    else:
        t_src_series = _as_series(
            hp_cfg.get(
                "source_temp_c", 0.5 * (float(geom["t_min_c"]) + float(geom["t_max_c"]))
            ),
            n_steps,
            "heat_pump.source_temp_c",
        )
        t_sup_series = _as_series(
            hp_cfg.get("supply_temp_c", 75.0),
            n_steps,
            "heat_pump.supply_temp_c",
        )
        carnot_eff = _require_finite_float(
            hp_cfg.get("carnot_efficiency", _DEFAULT_CARNOT_EFFICIENCY),
            "heat_pump.carnot_efficiency",
        )
        min_cop = _require_finite_float(
            hp_cfg.get("min_cop", _DEFAULT_HP_MIN_COP), "heat_pump.min_cop"
        )
        max_cop = _require_finite_float(
            hp_cfg.get("max_cop", _DEFAULT_HP_MAX_COP), "heat_pump.max_cop"
        )
        hp_cop_series = [
            calculate_booster_hp_cop(
                t_src_series[t],
                t_sup_series[t],
                carnot_efficiency=carnot_eff,
                min_cop=min_cop,
                max_cop=max_cop,
            )
            for t in range(n_steps)
        ]

    # 4. Optimal seasonal dispatch
    backup_cfg = dict(params.get("backup", {}))
    backup_eff = _require_finite_float(
        backup_cfg.get("efficiency", _DEFAULT_GAS_BOILER_EFFICIENCY),
        "backup.efficiency",
    )
    if not (0.0 < backup_eff <= 1.0):
        raise ValueError("backup.efficiency must be in (0, 1]")

    dispatch_in: dict[str, Any] = {
        "demand_kw": raw_demand,
        "solar_available_kw": collector_res["useful_thermal_power_kw"],
        "electricity_price_eur_per_kwh": params["electricity_price_eur_per_kwh"],
        "dt_hours": dt_hours,
        "ptes_capacity_kwh": e_max,
        "ptes_min_soc_kwh": e_min,
        "ptes_initial_soc_kwh": e0,
        "ptes_max_charge_kw": ptes_in.get(
            "ptes_max_charge_kw", ptes_in.get("max_charge_kw", 0.0)
        ),
        "ptes_max_discharge_kw": ptes_in.get(
            "ptes_max_discharge_kw", ptes_in.get("max_discharge_kw", 0.0)
        ),
        "eta_charge": ptes_in.get("eta_charge", 0.98),
        "eta_discharge": ptes_in.get("eta_discharge", 0.98),
        "alpha": alpha_dispatch,
        "standby_offset_loss_kw": standby_offset_kw,
        "throughput_cost_eur_per_kwh": ptes_in.get("throughput_cost_eur_per_kwh", 0.0),
        "hp_max_thermal_kw": hp_max_kw,
        "hp_cop": hp_cop_series,
        "hp_om_eur_per_kwh": hp_cfg.get("om_eur_per_kwh", 0.0),
        "backup_max_power_kw": backup_cfg.get("max_power_kw"),
        "backup_boiler_efficiency": backup_eff,
        "backup_om_eur_per_kwh": backup_cfg.get("om_eur_per_kwh", 0.0),
        "solar_pump_electric_fraction": collector_in.get(
            "pump_electric_fraction", _DEFAULT_PUMP_ELECTRIC_FRACTION
        ),
        "solar_om_eur_per_kwh": collector_in.get("om_eur_per_kwh", 0.0),
        "allow_solar_curtailment": params.get("allow_solar_curtailment", True),
        "terminal_mode": params.get("terminal_mode", "free"),
        "terminal_target_kwh": params.get("terminal_target_kwh"),
        "terminal_min_kwh": params.get("terminal_min_kwh"),
        "terminal_max_kwh": params.get("terminal_max_kwh"),
    }
    if "charge_cost_eur_per_kwh" in ptes_in:
        dispatch_in["charge_cost_eur_per_kwh"] = ptes_in["charge_cost_eur_per_kwh"]
    if "discharge_cost_eur_per_kwh" in ptes_in:
        dispatch_in["discharge_cost_eur_per_kwh"] = ptes_in[
            "discharge_cost_eur_per_kwh"
        ]
    if "backup_heat_price_eur_per_kwh" in params:
        dispatch_in["backup_heat_price_eur_per_kwh"] = params[
            "backup_heat_price_eur_per_kwh"
        ]
    elif "fuel_price_eur_per_kwh" in params:
        dispatch_in["fuel_price_eur_per_kwh"] = params["fuel_price_eur_per_kwh"]

    dispatch_res = optimize_seasonal_ptes_dispatch(dispatch_in)

    # 5. Optional multi-layer stratified PTES thermal simulation driven by optimal dispatch
    strat_res: dict[str, Any] | None = None
    if bool(params.get("run_stratified_simulation", True)):
        n_layers = int(geom["n_layers"])
        t_min_c = float(geom["t_min_c"])
        t_max_c = float(geom["t_max_c"])
        if "initial_layer_temps_c" in ptes_in:
            init_temps = ptes_in["initial_layer_temps_c"]
        else:
            frac = (e0 - e_min) / (e_max - e_min) if e_max > e_min else 0.5
            t_mean_init = t_min_c + frac * (t_max_c - t_min_c)
            # Mild linear stratification around t_mean_init
            half_spread = min(10.0, t_mean_init - t_min_c, t_max_c - t_mean_init)
            if n_layers == 1:
                init_temps = [t_mean_init]
            else:
                # Linear offsets re-centred on the capacitance-weighted mean, so the
                # stored heat matches the dispatch initial SoC (layers differ in volume).
                layer_caps = [float(c) for c in geom["layer_capacitances_j_k"]]
                raw = [1.0 - 2.0 * i / (n_layers - 1) for i in range(n_layers)]
                shift = math.fsum(c * o for c, o in zip(layer_caps, raw)) / math.fsum(
                    layer_caps
                )
                offsets = [o - shift for o in raw]
                spread = half_spread
                if offsets[0] > 0.0:
                    spread = min(spread, (t_max_c - t_mean_init) / offsets[0])
                if offsets[-1] < 0.0:
                    spread = min(spread, (t_mean_init - t_min_c) / -offsets[-1])
                init_temps = [t_mean_init + spread * o for o in offsets]
        strat_res = simulate_stratified_ptes(
            {
                "geometry": geom,
                "n_steps": n_steps,
                "dt_hours": dt_hours,
                "initial_layer_temps_c": init_temps,
                "ambient_temp_c": collector_in["ambient_temp_c"],
                "ground_temp_c": ptes_in.get("ground_temp_c", _DEFAULT_GROUND_TEMP_C),
                "charge_power_kw": [
                    q * float(dispatch_in["eta_charge"])
                    for q in dispatch_res["ptes_charge_kw"]
                ],
                "discharge_power_kw": [
                    q / float(dispatch_in["eta_discharge"])
                    for q in dispatch_res["ptes_discharge_kw"]
                ],
                "enable_buoyancy_mixing": ptes_in.get("enable_buoyancy_mixing", True),
            }
        )

    # 6. Seasonal Solar Fraction, LCOH, CO2 savings vs gas boiler baseline
    econ = dict(params.get("economics", {}))
    area_m2 = float(collector_res["collector_area_m2"])
    vol_m3 = float(geom["volume_m3"])

    col_capex = area_m2 * _require_finite_float(
        econ.get("collector_capex_eur_per_m2", 250.0),
        "economics.collector_capex_eur_per_m2",
    )
    ptes_capex = vol_m3 * _require_finite_float(
        econ.get("ptes_capex_eur_per_m3", 45.0),
        "economics.ptes_capex_eur_per_m3",
    )
    hp_capex = hp_max_kw * _require_finite_float(
        econ.get("hp_capex_eur_per_kw", 650.0),
        "economics.hp_capex_eur_per_kw",
    )
    backup_capex = _require_finite_float(
        econ.get("backup_capex_eur", 0.0), "economics.backup_capex_eur"
    )
    total_capex_eur = math.fsum([col_capex, ptes_capex, hp_capex, backup_capex])

    discount_rate = _require_finite_float(
        econ.get("discount_rate", _DEFAULT_DISCOUNT_RATE), "economics.discount_rate"
    )
    lifetime_raw = econ.get("project_lifetime_years", _DEFAULT_LIFETIME_YEARS)
    if isinstance(lifetime_raw, bool) or not isinstance(lifetime_raw, int):
        raise ValueError("economics.project_lifetime_years must be an integer")
    crf = _capital_recovery_factor(discount_rate, lifetime_raw)

    horizon_years = (n_steps * dt_hours) / _HOURS_PER_YEAR
    annualized_capex_eur = total_capex_eur * crf * horizon_years
    fixed_om_eur = (
        _require_finite_float(
            econ.get("fixed_om_eur_per_year", 0.015 * total_capex_eur),
            "economics.fixed_om_eur_per_year",
        )
        * horizon_years
    )

    tot_demand_kwh = float(dispatch_res["total_demand_kwh"])
    tot_demand_mwh = tot_demand_kwh / 1000.0
    opt_opex = float(dispatch_res["optimized_cost_eur"])
    base_opex = float(dispatch_res["baseline_cost_eur"])

    if tot_demand_mwh > 0.0:
        lcoh_opt = (
            math.fsum([annualized_capex_eur, fixed_om_eur, opt_opex]) / tot_demand_mwh
        )
        lcoh_base = (
            math.fsum([annualized_capex_eur, fixed_om_eur, base_opex]) / tot_demand_mwh
        )
    else:
        lcoh_opt = 0.0
        lcoh_base = 0.0

    # Solar fractions
    tot_sol_used = float(dispatch_res["total_solar_used_kwh"])
    tot_hp = float(dispatch_res["total_hp_thermal_kwh"])
    tot_backup = float(dispatch_res["total_backup_thermal_kwh"])
    tot_supply = math.fsum([tot_sol_used, tot_hp, tot_backup])
    solar_fraction_pct = (
        (tot_sol_used / tot_supply) * 100.0 if tot_supply > 0.0 else 0.0
    )
    net_demand_sf_pct = (
        min(100.0, max(0.0, (1.0 - (tot_hp + tot_backup) / tot_demand_kwh) * 100.0))
        if tot_demand_kwh > 0.0
        else 0.0
    )

    # CO2 emissions vs gas boiler baseline
    grid_ef = _as_series(
        econ.get(
            "grid_emission_factor_kg_per_kwh", _DEFAULT_GRID_EMISSION_FACTOR_KG_KWH
        ),
        n_steps,
        "economics.grid_emission_factor_kg_per_kwh",
    )
    backup_ef = _require_finite_float(
        backup_cfg.get(
            "emission_factor_kg_per_kwh_fuel", _DEFAULT_GAS_EMISSION_FACTOR_KG_KWH
        ),
        "backup.emission_factor_kg_per_kwh_fuel",
    )
    gas_ref_eff = _require_finite_float(
        econ.get("gas_baseline_efficiency", _DEFAULT_GAS_BOILER_EFFICIENCY),
        "economics.gas_baseline_efficiency",
    )
    gas_ref_ef = _require_finite_float(
        econ.get(
            "gas_baseline_emission_factor_kg_per_kwh",
            _DEFAULT_GAS_EMISSION_FACTOR_KG_KWH,
        ),
        "economics.gas_baseline_emission_factor_kg_per_kwh",
    )
    if not (0.0 < gas_ref_eff <= 1.0):
        raise ValueError("economics.gas_baseline_efficiency must be in (0, 1]")

    pump_frac = float(dispatch_in["solar_pump_electric_fraction"])
    co2_elec_kg = math.fsum(
        (
            (dispatch_res["hp_thermal_kw"][t] * dt_hours / hp_cop_series[t])
            + pump_frac * dispatch_res["solar_used_kw"][t] * dt_hours
        )
        * grid_ef[t]
        for t in range(n_steps)
    )
    co2_backup_kg = (tot_backup / backup_eff) * backup_ef
    co2_system_kg = math.fsum([co2_elec_kg, co2_backup_kg])
    co2_gas_baseline_kg = (tot_demand_kwh / gas_ref_eff) * gas_ref_ef
    co2_savings_kg = co2_gas_baseline_kg - co2_system_kg
    co2_reduction_pct = (
        (co2_savings_kg / co2_gas_baseline_kg) * 100.0
        if co2_gas_baseline_kg > 0.0
        else 0.0
    )

    kpis: dict[str, Any] = {
        "solar_fraction_pct": solar_fraction_pct,
        "net_demand_solar_fraction_pct": net_demand_sf_pct,
        "ptes_utilization_efficiency": float(
            dispatch_res["ptes_utilization_efficiency"]
        ),
        "ptes_utilization_efficiency_pct": float(
            dispatch_res["ptes_utilization_efficiency_pct"]
        ),
        "lcoh_eur_per_mwh": lcoh_opt,
        "baseline_lcoh_eur_per_mwh": lcoh_base,
        "total_capex_eur": total_capex_eur,
        "annualized_capex_horizon_eur": annualized_capex_eur,
        "fixed_om_horizon_eur": fixed_om_eur,
        "optimized_opex_eur": opt_opex,
        "baseline_opex_eur": base_opex,
        "opex_savings_eur": float(dispatch_res["cost_savings_eur"]),
        "co2_system_kg": co2_system_kg,
        "co2_gas_baseline_kg": co2_gas_baseline_kg,
        "co2_savings_kg": co2_savings_kg,
        "co2_savings_tonnes": co2_savings_kg / 1000.0,
        "co2_reduction_pct": co2_reduction_pct,
        "max_bus_balance_error_kwh": float(dispatch_res["max_bus_balance_error_kwh"]),
        "storage_balance_error_kwh": float(dispatch_res["storage_balance_error_kwh"]),
        "system_energy_balance_error_kwh": float(
            dispatch_res["system_energy_balance_error_kwh"]
        ),
    }

    return {
        "collector": collector_res,
        "ptes_geometry": geom,
        "stratified_ptes": strat_res,
        "hp_cop_series": hp_cop_series,
        "dispatch": dispatch_res,
        "kpis": kpis,
    }
