"""Unit, property, HiGHS LP cross-check, fuzz, and annual stress tests for BIPV smart glazing."""

from __future__ import annotations

import ast
import copy
import inspect
import math
import random
from pathlib import Path
from typing import Any

import numpy as np
import pvlib.irradiance as pvlib_irr  # type: ignore[import-untyped]
import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import bipv_smart_glazing as bsg
from app.services.calculations.bipv_smart_glazing import (
    DEFAULT_ELECTROCHROMIC_STATES,
    PEREZ_1990_CLEARNESS_BINS,
    PEREZ_1990_COEFFICIENTS,
    compute_perez_facade_irradiance,
    compute_solar_position,
    evaluate_electrochromic_glazing,
    simulate_bipv_facade,
    simulate_bipv_smart_glazing,
)


# ---------------------------------------------------------------------------
# Helpers: synthetic weather & independent dense HiGHS LP reference solver
# ---------------------------------------------------------------------------
def _make_synthetic_year(
    n_steps: int,
    dt_hours: float,
    *,
    latitude_deg: float = 51.44,
) -> dict[str, Any]:
    """Build deterministic multi-season weather, solar, occupancy, and tariff series."""
    day_of_year: list[float] = []
    solar_hour: list[float] = []
    for t in range(n_steps):
        hr_total = (t + 0.5) * dt_hours
        doy = 1.0 + (int(hr_total // 24.0) % 365)
        hr = hr_total % 24.0
        day_of_year.append(float(doy))
        solar_hour.append(hr)

    sol = compute_solar_position(
        {
            "latitude_deg": latitude_deg,
            "day_of_year": day_of_year,
            "solar_hour": solar_hour,
        }
    )
    zeniths: list[float] = sol["solar_zenith_deg"]
    azimuths: list[float] = sol["solar_azimuth_deg"]
    dni_extra: list[float] = sol["dni_extra_w_m2"]
    airmass: list[float] = sol["airmass_relative"]

    dni: list[float] = [0.0] * n_steps
    dhi: list[float] = [0.0] * n_steps
    outdoor_temp: list[float] = [0.0] * n_steps
    wind_speed: list[float] = [0.0] * n_steps
    occupancy: list[float] = [0.0] * n_steps
    import_price: list[float] = [0.0] * n_steps
    export_price: list[float] = [0.0] * n_steps
    internal_gain: list[float] = [0.0] * n_steps
    base_load: list[float] = [0.0] * n_steps

    for t in range(n_steps):
        doy = day_of_year[t]
        hr = solar_hour[t]
        z = zeniths[t]
        season_phase = 2.0 * math.pi * (doy - 20.0) / 365.0
        diurnal_phase = 2.0 * math.pi * (hr - 9.0) / 24.0

        # Clearness weather wave (mix of clear, partly cloudy, and overcast days)
        cloud_wave = 0.5 + 0.5 * math.sin(2.0 * math.pi * doy / 7.3 + 0.4)
        if z < 89.5:
            cos_z = math.cos(math.radians(z))
            am = airmass[t]
            tau_b = 0.68 ** (am**0.678)
            clear_dni = dni_extra[t] * tau_b
            dni[t] = max(0.0, clear_dni * (0.15 + 0.85 * cloud_wave))
            dhi[t] = max(
                0.0,
                dni_extra[t] * cos_z * (0.10 + 0.28 * (1.0 - cloud_wave)),
            )

        outdoor_temp[t] = (
            12.0 - 9.5 * math.cos(season_phase) + 4.5 * math.sin(diurnal_phase)
        )
        wind_speed[t] = 2.5 + 1.5 * math.sin(2.0 * math.pi * doy / 5.0 + hr * 0.2)

        is_weekday = (int(doy) % 7) < 5
        is_work_hr = 8.0 <= hr < 18.0
        occ = 1.0 if (is_weekday and is_work_hr) else 0.0
        occupancy[t] = occ
        internal_gain[t] = 4.5 if occ > 0.0 else 0.8
        base_load[t] = 6.0 if occ > 0.0 else 1.5

        # EPEX-like ToU + occasional spring midday negative prices
        if 11.0 <= hr <= 15.0 and 110.0 <= doy <= 165.0 and cloud_wave > 0.78:
            p_imp = -0.04
            p_exp = -0.06
        elif 17.0 <= hr <= 21.0:
            p_imp = 0.34
            p_exp = 0.09
        elif 10.0 <= hr <= 16.0:
            p_imp = 0.14
            p_exp = 0.05
        else:
            p_imp = 0.20
            p_exp = 0.06
        import_price[t] = p_imp
        export_price[t] = p_exp

    return {
        "dni_w_m2": dni,
        "dhi_w_m2": dhi,
        "solar_zenith_deg": zeniths,
        "solar_azimuth_deg": azimuths,
        "dni_extra_w_m2": dni_extra,
        "outdoor_temp_c": outdoor_temp,
        "wind_speed_m_s": wind_speed,
        "dt_hours": dt_hours,
        "occupancy": occupancy,
        "internal_heat_gain_kw": internal_gain,
        "base_electric_load_kw": base_load,
        "import_price_eur_per_kwh": import_price,
        "export_price_eur_per_kwh": export_price,
    }


def _solve_reference_highs_lp(params: dict[str, Any]) -> float:
    """Independent dense scipy.optimize.linprog (HiGHS) reference for coupled glazing+HVAC+BIPV."""
    perez = compute_perez_facade_irradiance(params)
    n_steps = len(perez["poa_total_w_m2"])
    bipv_res = simulate_bipv_facade(params)
    bipv_ac: list[float] = list(bipv_res["ac_power_kw"])

    ec_states_raw = params.get("ec_states", DEFAULT_ELECTROCHROMIC_STATES)
    n_states = len(ec_states_raw)

    dt_raw = params.get("dt_hours", 1.0)
    dt_seq = (
        [float(dt_raw)] * n_steps
        if isinstance(dt_raw, (int, float))
        else [float(x) for x in dt_raw]
    )
    t_out = [float(x) for x in params["outdoor_temp_c"]]

    def _expand(key: str, default: float) -> list[float]:
        val = params.get(key, default)
        if isinstance(val, (int, float)):
            return [float(val)] * n_steps
        return [float(x) for x in val]

    imp_p = _expand("import_price_eur_per_kwh", 0.20)
    if (
        "export_price_eur_per_kwh" in params
        and params["export_price_eur_per_kwh"] is not None
    ):
        exp_p = _expand("export_price_eur_per_kwh", 0.0)
    else:
        exp_p = [min(0.0, x) for x in imp_p]
    occ_seq = _expand("occupancy", 1.0)
    q_int = _expand("internal_heat_gain_kw", 0.0)
    base_el = _expand("base_electric_load_kw", 0.0)
    t_min = _expand("t_min_c", 20.0)
    t_max = _expand("t_max_c", 25.0)
    cop_c = _expand("cop_cool", 3.5)
    cop_h = _expand("cop_heat", 3.0)

    win_area = float(params.get("window_area_m2", 60.0))
    frame_frac = float(params.get("window_frame_fraction", 0.10))
    glazed_area = win_area * (1.0 - frame_frac)
    lum_eff = float(params.get("luminous_efficacy_lm_per_w", 105.0))
    df_room = float(params.get("daylight_transfer_factor", 0.15))
    target_lux = float(params.get("target_illuminance_lux", 500.0))
    glare_lux = float(params.get("glare_illuminance_threshold_lux", 2500.0))
    floor_area = float(params.get("floor_area_m2", 300.0))
    lpd = float(params.get("lighting_power_density_w_m2", 8.0))
    lt_min_frac = float(params.get("lighting_min_power_fraction", 0.0))
    lt_heat_frac = float(params.get("lighting_heat_gain_fraction", 1.0))
    enforce_glare = bool(params.get("enforce_glare_limit", False))
    glare_pen = float(params.get("glare_penalty_eur_per_klux_h", 0.0))

    c_th = float(params.get("c_thermal_kwh_per_k", 25.0))
    ua_op = float(params.get("ua_opaque_kw_per_k", 0.35))
    u_base = float(ec_states_raw[0]["u_value_w_m2k"])
    ua_tot = ua_op + (win_area * u_base) / 1000.0
    t_init = float(params.get("t_init_c", 22.0))
    q_c_max = float(params.get("q_cool_max_kw", 25.0))
    q_h_max = float(params.get("q_heat_max_kw", 25.0))
    term_mode = str(params.get("terminal_mode", "free"))
    allow_curt = bool(params.get("allow_bipv_curtailment", True))

    poa_eff: list[float] = perez["poa_effective_w_m2"]
    max_lt_base = (lpd * floor_area) / 1000.0

    # Variable block per step t:
    # [lam_0..lam_{K-1}, q_heat, q_cool, p_imp, p_exp, p_curt, T_t]
    stride = n_states + 6
    n_vars = n_steps * stride

    c_obj = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float | None, float | None]] = [(0.0, None)] * n_vars

    a_eq_rows: list[np.ndarray] = []
    b_eq_vals: list[float] = []

    decay_rate = ua_tot / c_th

    for t in range(n_steps):
        base = t * stride
        dt_t = dt_seq[t]
        z = -decay_rate * dt_t
        if z < -230.25850929940458:
            gamma_t = 0.0
            one_minus_g = 1.0
            beta_t = 1.0 / ua_tot
        else:
            gamma_t = math.exp(z)
            one_minus_g = -math.expm1(z)
            beta_t = (dt_t / c_th) * (
                1.0 + z * (0.5 + z * (1.0 / 6.0 + z / 24.0))
                if abs(z) < 1e-3
                else math.expm1(z) / z
            )
            if gamma_t <= 1e-100:
                gamma_t = 0.0

        drift_t = one_minus_g * t_out[t] + beta_t * q_int[t]
        g_eff = poa_eff[t]
        occ = occ_seq[t]
        ext_lux = g_eff * lum_eff
        p_lt_full = max_lt_base * occ
        t_mid = 0.5 * (t_min[t] + t_max[t])

        illums: list[float] = []
        g_th_k: list[float] = []
        lt_k: list[float] = []
        gc_k: list[float] = []

        for k in range(n_states):
            st = ec_states_raw[k]
            e_int = ext_lux * float(st["t_vis"]) * df_room
            illums.append(e_int)
            if occ > 0.0 and p_lt_full > 0.0:
                df_ratio = min(1.0, e_int / target_lux)
                p_lt = p_lt_full * (
                    lt_min_frac + (1.0 - lt_min_frac) * (1.0 - df_ratio)
                )
            else:
                p_lt = 0.0
            q_shg = (glazed_area * float(st["shgc"]) * g_eff) / 1000.0
            dq_cond = (
                win_area * (float(st["u_value_w_m2k"]) - u_base) * (t_out[t] - t_mid)
            ) / 1000.0
            g_th_k.append(q_shg + lt_heat_frac * p_lt + dq_cond)
            lt_k.append(p_lt)
            excess_lux = max(0.0, e_int - glare_lux) if occ > 0.0 else 0.0
            gc_k.append(glare_pen * (excess_lux / 1000.0))

        if enforce_glare and occ > 0.0:
            compliant = {k for k in range(n_states) if illums[k] <= glare_lux + 1e-9}
            if not compliant:
                compliant = {min(range(n_states), key=lambda k: illums[k])}
        else:
            compliant = set(range(n_states))

        for k in range(n_states):
            c_obj[base + k] = gc_k[k] * dt_t
            bounds[base + k] = (0.0, 1.0) if k in compliant else (0.0, 0.0)

        idx_qh = base + n_states
        idx_qc = base + n_states + 1
        idx_imp = base + n_states + 2
        idx_exp = base + n_states + 3
        idx_curt = base + n_states + 4
        idx_temp = base + n_states + 5

        bounds[idx_qh] = (0.0, q_h_max)
        bounds[idx_qc] = (0.0, q_c_max)
        bounds[idx_imp] = (0.0, None)
        bounds[idx_exp] = (0.0, None)
        bounds[idx_curt] = (0.0, bipv_ac[t]) if allow_curt else (0.0, 0.0)

        lo_t = t_min[t]
        hi_t = t_max[t]
        if t == n_steps - 1:
            if term_mode == "equal_initial":
                lo_t = t_init
                hi_t = t_init
            elif term_mode == "at_most_initial":
                hi_t = min(hi_t, t_init)
            elif term_mode == "at_least_initial":
                lo_t = max(lo_t, t_init)
        bounds[idx_temp] = (lo_t, hi_t)

        c_obj[idx_imp] = imp_p[t] * dt_t
        c_obj[idx_exp] = -exp_p[t] * dt_t

        # Eq 1: sum_k lam_{t,k} = 1
        row_lam = np.zeros(n_vars, dtype=np.float64)
        for k in range(n_states):
            row_lam[base + k] = 1.0
        a_eq_rows.append(row_lam)
        b_eq_vals.append(1.0)

        # Eq 2: Thermal state transition
        # T_t - gamma_t * T_{t-1} - beta_t * (sum_k g_th_k * lam_k + q_h - q_c) = drift_t (+ gamma_0*T_init)
        row_th = np.zeros(n_vars, dtype=np.float64)
        row_th[idx_temp] = 1.0
        rhs_th = drift_t
        if gamma_t > 0.0:
            if t == 0:
                rhs_th += gamma_t * t_init
            else:
                row_th[(t - 1) * stride + n_states + 5] = -gamma_t
        for k in range(n_states):
            row_th[base + k] = -beta_t * g_th_k[k]
        row_th[idx_qh] = -beta_t
        row_th[idx_qc] = beta_t
        a_eq_rows.append(row_th)
        b_eq_vals.append(rhs_th)

        # Eq 3: Electrical power balance
        # p_imp - p_exp - p_curt - sum_k lt_k * lam_k - q_h/cop_h - q_c/cop_c = base_el - bipv_ac
        row_el = np.zeros(n_vars, dtype=np.float64)
        row_el[idx_imp] = 1.0
        row_el[idx_exp] = -1.0
        row_el[idx_curt] = -1.0
        for k in range(n_states):
            row_el[base + k] = -lt_k[k]
        row_el[idx_qh] = -1.0 / cop_h[t]
        row_el[idx_qc] = -1.0 / cop_c[t]
        a_eq_rows.append(row_el)
        b_eq_vals.append(base_el[t] - bipv_ac[t])

    res = linprog(
        c=c_obj,
        A_eq=np.vstack(a_eq_rows),
        b_eq=np.array(b_eq_vals, dtype=np.float64),
        bounds=bounds,
        method="highs",
        options={
            "primal_feasibility_tolerance": 1e-10,
            "dual_feasibility_tolerance": 1e-10,
        },
    )
    assert res.success, f"Reference HiGHS LP failed: {res.message}"
    return float(res.fun)


# ---------------------------------------------------------------------------
# 1. AST Purity, Allowed Imports & Zero Bare sum() Check
# ---------------------------------------------------------------------------
def test_ast_purity_stdlib_only_and_no_bare_sum() -> None:
    """Module must import only approved stdlib modules and never call bare sum()."""
    source_path = Path(inspect.getfile(bsg))
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    allowed_imports = {
        "__future__",
        "collections.abc",
        "dataclasses",
        "heapq",
        "math",
        "typing",
    }
    found_imports: set[str] = set()
    bare_sum_lines: list[int] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found_imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            found_imports.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "sum":
                bare_sum_lines.append(node.lineno)

    assert found_imports <= allowed_imports, (
        f"Disallowed imports: {found_imports - allowed_imports}"
    )
    assert not bare_sum_lines, f"Bare sum() found at lines: {bare_sum_lines}"


# ---------------------------------------------------------------------------
# 2. Perez (1990) 8-Bin Irradiance Cross-Check vs pvlib + Shading + IAM
# ---------------------------------------------------------------------------
def test_perez_1990_matches_pvlib_across_all_8_bins_and_orientations() -> None:
    """Verify exact parity with pvlib Perez (1990) allsitescomposite1990 across all 8 bins."""
    # Construct 8 clearness regimes spanning bins 1..8 (overcast to ultra-clear)
    cases = [
        # (dni, dhi, solar_zenith, solar_azimuth) -> targets bins 1..8
        (0.0, 220.0, 45.0, 180.0),  # bin 1: eps = 1.000
        (35.0, 220.0, 45.0, 175.0),  # bin 2: eps ~ 1.10
        (95.0, 210.0, 42.0, 165.0),  # bin 3: eps ~ 1.32
        (210.0, 200.0, 38.0, 150.0),  # bin 4: eps ~ 1.78
        (360.0, 180.0, 35.0, 140.0),  # bin 5: eps ~ 2.58
        (560.0, 140.0, 30.0, 180.0),  # bin 6: eps in [2.8, 4.5)
        (580.0, 115.0, 28.0, 210.0),  # bin 7: eps in [4.5, 6.2)
        (920.0, 85.0, 25.0, 235.0),  # bin 8: eps >= 6.20
    ]
    dni = [c[0] for c in cases]
    dhi = [c[1] for c in cases]
    zen = [c[2] for c in cases]
    az = [c[3] for c in cases]
    dni_extra = 1367.0

    # Check all 8 bins are exercised
    base_res = compute_perez_facade_irradiance(
        {
            "dni_w_m2": dni,
            "dhi_w_m2": dhi,
            "solar_zenith_deg": zen,
            "solar_azimuth_deg": az,
            "dni_extra_w_m2": dni_extra,
            "facade_azimuth_deg": 180.0,
            "facade_tilt_deg": 90.0,
        }
    )
    assert set(base_res["perez_bin"]) == {1, 2, 3, 4, 5, 6, 7, 8}
    assert len(PEREZ_1990_CLEARNESS_BINS) == 7
    assert len(PEREZ_1990_COEFFICIENTS) == 8

    # Cross-check against pvlib across multiple facade orientations & tilts (incl. 90 deg vertical)
    for tilt_deg in (0.0, 35.0, 65.0, 90.0):
        for az_deg in (0.0, 90.0, 180.0, 270.0, 315.0):
            res = compute_perez_facade_irradiance(
                {
                    "dni_w_m2": dni,
                    "dhi_w_m2": dhi,
                    "solar_zenith_deg": zen,
                    "solar_azimuth_deg": az,
                    "dni_extra_w_m2": dni_extra,
                    "facade_azimuth_deg": az_deg,
                    "facade_tilt_deg": tilt_deg,
                    "ground_albedo": 0.25,
                }
            )
            for t in range(len(cases)):
                am = 1.0 / (
                    math.cos(math.radians(zen[t]))
                    + 0.50572 * ((96.07995 - zen[t]) ** -1.6364)
                )
                ref = pvlib_irr.perez(
                    surface_tilt=tilt_deg,
                    surface_azimuth=az_deg,
                    dhi=dhi[t],
                    dni=dni[t],
                    dni_extra=dni_extra,
                    solar_zenith=zen[t],
                    solar_azimuth=az[t],
                    airmass=am,
                    model="allsitescomposite1990",
                    return_components=True,
                )
                assert (
                    abs(res["poa_sky_diffuse_w_m2"][t] - float(ref["poa_sky_diffuse"]))
                    < 1e-10
                )
                assert (
                    abs(res["poa_diffuse_iso_w_m2"][t] - float(ref["poa_isotropic"]))
                    < 1e-10
                )
                assert (
                    abs(res["poa_diffuse_circ_w_m2"][t] - float(ref["poa_circumsolar"]))
                    < 1e-10
                )
                assert (
                    abs(res["poa_diffuse_horizon_w_m2"][t] - float(ref["poa_horizon"]))
                    < 1e-10
                )


def test_perez_nighttime_pure_beam_overhang_horizon_and_iam() -> None:
    """Verify nighttime zeroing, pure-beam handling, Hottel SVF, overhang, horizon, and IAM models."""
    # Nighttime, grazing zenith, pure beam (dhi=0), and high-sun overhead
    res_mr = compute_perez_facade_irradiance(
        {
            "dni_w_m2": [0.0, 500.0, 800.0, 700.0],
            "dhi_w_m2": [0.0, 0.0, 120.0, 100.0],
            "solar_zenith_deg": [105.0, 88.5, 45.0, 30.0],
            "solar_azimuth_deg": [0.0, 180.0, 180.0, 180.0],
            "facade_azimuth_deg": 180.0,
            "facade_tilt_deg": 90.0,
            "iam_model": "martin_ruiz",
            "overhang_depth_m": 3.0,
            "overhang_gap_m": 0.0,
            "facade_height_m": 3.0,
            "horizon_elevation_deg": 5.0,
        }
    )
    # Step 0: nighttime -> all zero
    assert res_mr["poa_total_w_m2"][0] == 0.0
    assert res_mr["perez_bin"][0] == 0
    # Step 1: altitude = 1.5 deg <= horizon 5.0 deg -> beam fully occluded
    assert res_mr["beam_shading_factor"][1] == 0.0
    assert res_mr["poa_beam_w_m2"][1] == 0.0
    assert res_mr["perez_bin"][1] == 8
    # Exact Hottel crossed-string SVF for G=0, D=H on vertical wall: sqrt(2) - 1
    assert abs(res_mr["sky_view_factor"] - (math.sqrt(2.0) - 1.0)) < 1e-12
    # Step 2: altitude 45 deg, D=3, H=3, G=0 -> shadow_drop = 3*tan(45) = 3m -> 100% shaded
    assert abs(res_mr["beam_shading_factor"][2] - 0.0) < 1e-12

    # Compare Martin-Ruiz vs ASHRAE IAM at normal & oblique incidence
    res_ash = compute_perez_facade_irradiance(
        {
            "dni_w_m2": [800.0, 800.0],
            "dhi_w_m2": [100.0, 100.0],
            "ghi_w_m2": [500.0, 500.0],
            "solar_zenith_deg": [90.0 - 0.5, 60.0],
            "solar_azimuth_deg": [180.0, 120.0],
            "facade_azimuth_deg": 180.0,
            "facade_tilt_deg": 90.0,
            "iam_model": "ashrae",
            "iam_b0": 0.05,
        }
    )
    assert res_ash["iam_beam"][0] > res_ash["iam_beam"][1] > 0.0
    assert res_ash["poa_effective_w_m2"][0] <= res_ash["poa_total_w_m2"][0]

    # Overhang with sun behind facade normal plane on tilted surface + overhang_depth=0
    res_tilted = compute_perez_facade_irradiance(
        {
            "dni_w_m2": [600.0],
            "dhi_w_m2": [80.0],
            "solar_zenith_deg": [35.0],
            "solar_azimuth_deg": [0.0],
            "facade_azimuth_deg": 180.0,
            "facade_tilt_deg": 20.0,
            "overhang_depth_m": 1.0,
            "facade_height_m": 2.0,
        }
    )
    assert res_tilted["beam_shading_factor"][0] == 1.0


def test_bipv_insulated_back_faiman_vs_noct_and_clipping() -> None:
    """Insulated-back BIPV runs hotter than open-rack; NOCT and inverter clipping behave accurately."""
    base_p: dict[str, Any] = {
        "dni_w_m2": [0.0, 600.0, 900.0],
        "dhi_w_m2": [0.0, 120.0, 100.0],
        "solar_zenith_deg": [100.0, 60.0, 75.0],
        "solar_azimuth_deg": [0.0, 180.0, 180.0],
        "outdoor_temp_c": [15.0, 28.0, 30.0],
        "wind_speed_m_s": [1.5, 1.5, 1.5],
        "facade_azimuth_deg": 180.0,
        "facade_tilt_deg": 90.0,
        "bipv_area_m2": 100.0,
        "bipv_efficiency_stc": 0.18,
    }
    bipv_insul = simulate_bipv_facade({**base_p, "faiman_u0": 15.0, "faiman_u1": 3.5})
    bipv_open = simulate_bipv_facade({**base_p, "faiman_u0": 25.0, "faiman_u1": 6.84})
    bipv_noct = simulate_bipv_facade(
        {**base_p, "bipv_thermal_model": "noct", "bipv_inoct_c": 55.0}
    )
    bipv_clip = simulate_bipv_facade({**base_p, "inverter_ac_limit_kw": 5.0})

    # Insulated-back runs hotter and generates slightly less than open-rack
    assert bipv_insul["max_cell_temp_c"] > bipv_open["max_cell_temp_c"]
    assert bipv_insul["total_generation_kwh"] < bipv_open["total_generation_kwh"]
    # NOCT exact check at step 2
    g_eff_2 = bipv_noct["poa_effective_w_m2"][2]
    expected_t_noct = 30.0 + ((55.0 - 20.0) / 800.0) * g_eff_2
    assert abs(bipv_noct["cell_temp_c"][2] - expected_t_noct) < 1e-12
    # Clipping cap honored
    assert bipv_clip["peak_ac_kw"] <= 5.0 + 1e-12
    assert bipv_clip["peak_ac_kw"] < bipv_insul["peak_ac_kw"]


def test_electrochromic_glazing_daylight_dimming_and_glare() -> None:
    """Verify EC states illuminance, DGP proxy, dimming savings, and SHGC ordering."""
    res = evaluate_electrochromic_glazing(
        {
            "poa_effective_w_m2": [0.0, 200.0, 700.0],
            "occupancy": [1.0, 1.0, 0.0],
            "window_area_m2": 60.0,
            "floor_area_m2": 300.0,
            "lighting_power_density_w_m2": 8.0,
            "target_illuminance_lux": 500.0,
            "glare_illuminance_threshold_lux": 2500.0,
        }
    )
    st_clear = res["states"]["clear"]
    st_dark = res["states"]["dark_tint"]

    # Nighttime occupied: full lighting power (8 * 300 / 1000 = 2.4 kW), zero savings
    assert abs(st_clear["lighting_power_kw"][0] - 2.4) < 1e-12
    assert abs(st_clear["lighting_savings_kw"][0] - 0.0) < 1e-12
    # Daytime occupied (200 W/m2): clear achieves full daylighting, dark needs makeup lighting
    assert st_clear["interior_illuminance_lux"][1] > 500.0
    assert abs(st_clear["lighting_power_kw"][1] - 0.0) < 1e-12
    assert st_dark["lighting_power_kw"][1] > 0.0
    assert st_dark["solar_heat_gain_kw"][1] < st_clear["solar_heat_gain_kw"][1]
    # Unoccupied step 2: zero artificial lighting and glare flag False
    assert st_clear["lighting_power_kw"][2] == 0.0
    assert st_clear["glare_exceeded"][2] is False


# ---------------------------------------------------------------------------
# 3. Independent Dense scipy.optimize.linprog (HiGHS) Cross-Check (>= 80 trials)
# ---------------------------------------------------------------------------
def test_slope_trick_dp_matches_highs_linprog_100_randomized_trials() -> None:
    """Cross-check O(T log T) two-heap DP against dense HiGHS LP across 100 trials to < 1e-9 EUR."""
    rng = random.Random(20260317)
    terminal_modes = ("free", "equal_initial", "at_most_initial", "at_least_initial")

    for trial in range(100):
        n_steps = rng.randint(6, 24)
        # Mix uniform & variable dt_hours (including 0.25, 0.5, 1.0, 2.0)
        if trial % 4 == 0:
            dt_hours: Any = [rng.choice((0.25, 0.5, 1.0, 2.0)) for _ in range(n_steps)]
        else:
            dt_hours = rng.choice((0.25, 0.5, 1.0))

        # Mix clear, overcast, nighttime, and bright solar conditions
        dni = [
            0.0 if rng.random() < 0.3 else rng.uniform(50.0, 900.0)
            for _ in range(n_steps)
        ]
        dhi = [
            0.0 if dni[t] == 0.0 and rng.random() < 0.5 else rng.uniform(20.0, 260.0)
            for t in range(n_steps)
        ]
        zen = [
            rng.uniform(95.0, 120.0)
            if (dni[t] == 0.0 and dhi[t] == 0.0)
            else rng.uniform(18.0, 82.0)
            for t in range(n_steps)
        ]
        az = [rng.uniform(60.0, 300.0) for _ in range(n_steps)]
        t_out = [rng.uniform(-5.0, 38.0) for _ in range(n_steps)]

        # Mix positive, flat/degenerate, and negative spot tariffs
        if trial % 7 == 0:
            # Flat tariff (heavy LP degeneracy / ties)
            imp_p: Any = [0.22] * n_steps
            exp_p: Any = [0.08] * n_steps
        else:
            imp_p = [
                rng.uniform(-0.12, 0.45)
                if rng.random() < 0.25
                else rng.uniform(0.05, 0.45)
                for _ in range(n_steps)
            ]
            exp_p = [imp_p[t] - rng.uniform(0.0, 0.15) for t in range(n_steps)]

        occ = [rng.choice((0.0, 0.5, 1.0)) for _ in range(n_steps)]
        q_int = [rng.uniform(0.0, 5.0) for _ in range(n_steps)]
        base_el = [rng.uniform(0.0, 8.0) for _ in range(n_steps)]
        cop_c = [rng.uniform(2.5, 5.0) for _ in range(n_steps)]
        cop_h = [rng.uniform(2.0, 4.5) for _ in range(n_steps)]

        t_min = [rng.uniform(18.0, 20.5) for _ in range(n_steps)]
        t_max = [rng.uniform(23.5, 26.5) for _ in range(n_steps)]
        t_init = rng.uniform(21.0, 23.0)

        term_mode = terminal_modes[trial % 4]
        allow_curt = (trial % 5) != 0
        enforce_glare = (trial % 6) == 0
        glare_pen = rng.uniform(0.01, 0.15) if (trial % 5) == 2 else 0.0

        # Test state-varying U-values on a subset of trials
        ec_states: Any = (
            [
                {"name": "clear", "shgc": 0.44, "t_vis": 0.62, "u_value_w_m2k": 1.20},
                {"name": "mid", "shgc": 0.20, "t_vis": 0.18, "u_value_w_m2k": 1.15},
                {"name": "dark", "shgc": 0.08, "t_vis": 0.02, "u_value_w_m2k": 1.05},
            ]
            if trial % 9 == 0
            else DEFAULT_ELECTROCHROMIC_STATES
        )

        # Include extreme gamma -> 0 decoupling on a subset of trials
        c_th = 0.002 if trial % 13 == 0 else rng.uniform(8.0, 45.0)
        ua_op = 1.5 if trial % 13 == 0 else rng.uniform(0.15, 0.80)

        params: dict[str, Any] = {
            "dni_w_m2": dni,
            "dhi_w_m2": dhi,
            "solar_zenith_deg": zen,
            "solar_azimuth_deg": az,
            "outdoor_temp_c": t_out,
            "wind_speed_m_s": rng.uniform(0.5, 6.0),
            "dt_hours": dt_hours,
            "import_price_eur_per_kwh": imp_p,
            "export_price_eur_per_kwh": exp_p,
            "occupancy": occ,
            "internal_heat_gain_kw": q_int,
            "base_electric_load_kw": base_el,
            "t_min_c": t_min,
            "t_max_c": t_max,
            "t_init_c": t_init,
            "cop_cool": cop_c,
            "cop_heat": cop_h,
            "c_thermal_kwh_per_k": c_th,
            "ua_opaque_kw_per_k": ua_op,
            "q_cool_max_kw": 120.0,
            "q_heat_max_kw": 120.0,
            "facade_azimuth_deg": rng.uniform(0.0, 360.0),
            "facade_tilt_deg": rng.choice((30.0, 60.0, 90.0)),
            "bipv_area_m2": rng.uniform(0.0, 150.0),
            "window_area_m2": rng.uniform(20.0, 90.0),
            "ec_states": ec_states,
            "terminal_mode": term_mode,
            "allow_bipv_curtailment": allow_curt,
            "enforce_glare_limit": enforce_glare,
            "glare_penalty_eur_per_klux_h": glare_pen,
        }

        dp_out = simulate_bipv_smart_glazing(params)
        lp_cost = _solve_reference_highs_lp(params)

        dp_cost = dp_out["optimized"]["total_cost_eur"]
        dp_bellman = dp_out["diagnostics"]["dp_objective_eur"]
        parity_err = dp_out["diagnostics"]["dispatch_economics_parity_error_eur"]
        bal_err = dp_out["diagnostics"]["max_thermal_balance_error_c"]

        assert abs(dp_cost - lp_cost) < 1e-9, (
            f"Trial {trial}: DP={dp_cost:.12f} vs HiGHS={lp_cost:.12f}, "
            f"diff={abs(dp_cost - lp_cost):.3e}"
        )
        assert abs(dp_bellman - lp_cost) < 1e-9, (
            f"Trial {trial}: Bellman={dp_bellman} vs LP={lp_cost}"
        )
        assert parity_err < 1e-9, f"Trial {trial}: parity_err={parity_err:.3e}"
        assert bal_err < 1e-9, f"Trial {trial}: thermal balance err={bal_err:.3e}"
        assert dp_out["optimized"]["max_comfort_violation_c"] < 1e-8
        assert dp_out["bipv"]["energy_balance_error_kwh"] < 1e-9


# ---------------------------------------------------------------------------
# 4. Exact gamma == 0 Decoupling & Scale Renormalization Stress Checks
# ---------------------------------------------------------------------------
def test_exact_gamma_zero_decoupling_and_renormalization_match_highs() -> None:
    """Explicitly exercise exact gamma == 0 decoupling and multi-pass DEPQ renormalization."""
    # Test A: Interleaved coupled and exact gamma == 0 decoupled steps via variable dt_hours
    dt_mixed = [1.0, 500.0, 1.0, 1.0, 600.0, 0.5, 1.0, 500.0, 1.0, 1.0, 1.0, 1.0]
    params_dec: dict[str, Any] = {
        "dni_w_m2": [
            0.0,
            400.0,
            700.0,
            500.0,
            100.0,
            0.0,
            600.0,
            800.0,
            300.0,
            0.0,
            200.0,
            500.0,
        ],
        "dhi_w_m2": [
            0.0,
            120.0,
            150.0,
            100.0,
            80.0,
            0.0,
            110.0,
            140.0,
            90.0,
            0.0,
            70.0,
            100.0,
        ],
        "solar_zenith_deg": [
            110.0,
            50.0,
            35.0,
            45.0,
            70.0,
            105.0,
            40.0,
            30.0,
            60.0,
            115.0,
            65.0,
            42.0,
        ],
        "solar_azimuth_deg": [
            0.0,
            140.0,
            180.0,
            220.0,
            250.0,
            0.0,
            150.0,
            180.0,
            210.0,
            0.0,
            130.0,
            190.0,
        ],
        "outdoor_temp_c": [
            14.0,
            24.0,
            31.0,
            29.0,
            18.0,
            12.0,
            26.0,
            33.0,
            25.0,
            15.0,
            20.0,
            28.0,
        ],
        "dt_hours": dt_mixed,
        "import_price_eur_per_kwh": [
            0.15,
            0.25,
            0.35,
            -0.05,
            0.20,
            0.12,
            0.30,
            0.40,
            0.18,
            0.10,
            0.22,
            0.28,
        ],
        "export_price_eur_per_kwh": [
            0.05,
            0.08,
            0.10,
            -0.08,
            0.06,
            0.04,
            0.09,
            0.12,
            0.05,
            0.03,
            0.07,
            0.08,
        ],
        "c_thermal_kwh_per_k": 1.0,
        "ua_opaque_kw_per_k": 0.6,
        "q_cool_max_kw": 50.0,
        "q_heat_max_kw": 50.0,
        "t_init_c": 22.0,
        "terminal_mode": "equal_initial",
    }
    res_dec = simulate_bipv_smart_glazing(params_dec)
    lp_dec = _solve_reference_highs_lp(params_dec)
    assert res_dec["diagnostics"]["decoupled_steps"] == 3
    assert abs(res_dec["optimized"]["total_cost_eur"] - lp_dec) < 1e-9
    assert res_dec["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert res_dec["baseline"]["thermal_feasible"] is True
    assert (
        res_dec["optimized"]["total_cost_eur"]
        <= res_dec["baseline"]["total_cost_eur"] + 1e-9
    )

    # Test B: Trigger >= 5 DEPQ scale renormalizations (gamma ~ 0.135 per step -> renorm every ~57 steps)
    n_renorm = 320
    params_renorm: dict[str, Any] = {
        "dni_w_m2": [
            500.0 if (t % 24) in range(8, 17) else 0.0 for t in range(n_renorm)
        ],
        "dhi_w_m2": [
            120.0 if (t % 24) in range(8, 17) else 0.0 for t in range(n_renorm)
        ],
        "solar_zenith_deg": [
            40.0 if (t % 24) in range(8, 17) else 110.0 for t in range(n_renorm)
        ],
        "solar_azimuth_deg": [180.0 for _ in range(n_renorm)],
        "outdoor_temp_c": [
            20.0 + 10.0 * math.sin(2.0 * math.pi * t / 24.0) for t in range(n_renorm)
        ],
        "import_price_eur_per_kwh": [
            0.18 + 0.12 * math.cos(2.0 * math.pi * t / 24.0) for t in range(n_renorm)
        ],
        "export_price_eur_per_kwh": [0.05 for _ in range(n_renorm)],
        "c_thermal_kwh_per_k": 0.5,
        "ua_opaque_kw_per_k": 1.0,
        "q_cool_max_kw": 50.0,
        "q_heat_max_kw": 50.0,
        "t_init_c": 22.0,
    }
    res_renorm = simulate_bipv_smart_glazing(params_renorm)
    lp_renorm = _solve_reference_highs_lp(params_renorm)
    assert res_renorm["diagnostics"]["solver_renormalizations"] >= 5
    assert abs(res_renorm["optimized"]["total_cost_eur"] - lp_renorm) < 1e-9
    assert res_renorm["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9


def test_depq_renormalization_overflow_counterexamples_1a_1b_1c() -> None:
    """Regression tests for DEPQ subnormal-width / slope-overflow collapse (1A, 1B, 1C)."""
    # Counterexample 1A: 4,300-step lightweight curtain-wall office (dt = 1.0 h)
    n_1a = 4300
    params_1a: dict[str, Any] = {
        "dni_w_m2": [0.0] * n_1a,
        "dhi_w_m2": [0.0] * n_1a,
        "solar_zenith_deg": [110.0] * n_1a,
        "solar_azimuth_deg": [0.0] * n_1a,
        "outdoor_temp_c": [
            21.5 + math.sin(2.0 * math.pi * t / 24.0) for t in range(n_1a)
        ],
        "dt_hours": 1.0,
        "import_price_eur_per_kwh": [
            0.20 + 0.05 * math.cos(2.0 * math.pi * t / 24.0) for t in range(n_1a)
        ],
        "c_thermal_kwh_per_k": 3.0,
        "ua_opaque_kw_per_k": 0.45,
        "window_area_m2": 60.0,
        "t_min_c": 18.0,
        "t_max_c": 26.0,
        "q_cool_max_kw": 2.0,
        "q_heat_max_kw": 2.0,
    }
    res_1a = simulate_bipv_smart_glazing(params_1a)
    assert math.isfinite(res_1a["diagnostics"]["dp_objective_eur"])
    assert math.isfinite(res_1a["optimized"]["total_cost_eur"])
    assert res_1a["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert res_1a["diagnostics"]["max_thermal_balance_error_c"] < 1e-9
    assert all(math.isfinite(x) for x in res_1a["timeseries"]["shadow_price_eur_per_k"])
    assert res_1a["baseline"]["thermal_feasible"] is True
    assert (
        res_1a["optimized"]["total_cost_eur"]
        <= res_1a["baseline"]["total_cost_eur"] + 1e-9
    )

    # Counterexample 1B: 410-step trim after long unconstrained decay (exact HiGHS parity)
    n_1b = 410
    params_1b: dict[str, Any] = {
        "dni_w_m2": [0.0] * n_1b,
        "dhi_w_m2": [0.0] * n_1b,
        "solar_zenith_deg": [110.0] * n_1b,
        "solar_azimuth_deg": [0.0] * n_1b,
        "outdoor_temp_c": [22.0] * 405 + [30.0] * 5,
        "dt_hours": 1.0,
        "t_min_c": [5.0] * 405 + [20.0] * 5,
        "t_max_c": [45.0] * 405 + [24.0] * 5,
        "import_price_eur_per_kwh": [0.20] * 405 + [0.10, 0.50, 0.50, 0.50, 0.50],
        "c_thermal_kwh_per_k": 0.5,
        "ua_opaque_kw_per_k": 1.0,
        "window_area_m2": 0.0,
    }
    res_1b = simulate_bipv_smart_glazing(params_1b)
    lp_1b = _solve_reference_highs_lp(params_1b)
    assert math.isfinite(res_1b["diagnostics"]["dp_objective_eur"])
    assert abs(res_1b["optimized"]["total_cost_eur"] - lp_1b) < 1e-9
    assert abs(res_1b["diagnostics"]["dp_objective_eur"] - lp_1b) < 1e-9
    assert res_1b["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert all(math.isfinite(x) for x in res_1b["timeseries"]["shadow_price_eur_per_k"])
    assert res_1b["baseline"]["thermal_feasible"] is True
    assert (
        res_1b["optimized"]["total_cost_eur"]
        <= res_1b["baseline"]["total_cost_eur"] + 1e-9
    )

    # Counterexample 1C: 6-step equal_initial with gamma = exp(-180) (~6.71e-79)
    params_1c: dict[str, Any] = {
        "dni_w_m2": [0.0] * 6,
        "dhi_w_m2": [0.0] * 6,
        "solar_zenith_deg": [110.0] * 6,
        "solar_azimuth_deg": [0.0] * 6,
        "outdoor_temp_c": [22.0] * 6,
        "dt_hours": [180.0] * 6,
        "occupancy": 0.0,
        "import_price_eur_per_kwh": [0.20] * 6,
        "export_price_eur_per_kwh": [0.05] * 6,
        "c_thermal_kwh_per_k": 1.0,
        "ua_opaque_kw_per_k": 1.0,
        "window_area_m2": 0.0,
        "q_cool_max_kw": 5.0,
        "q_heat_max_kw": 5.0,
        "t_init_c": 17.0,
        "t_min_c": 0.0,
        "t_max_c": 50.0,
        "terminal_mode": "equal_initial",
    }
    res_1c = simulate_bipv_smart_glazing(params_1c)
    lp_1c = _solve_reference_highs_lp(params_1c)
    expected_1c = (5.0 / 3.5) * 0.20 * 180.0  # 51.42857142857143 EUR
    assert abs(lp_1c - expected_1c) < 1e-9
    assert abs(res_1c["optimized"]["total_cost_eur"] - lp_1c) < 1e-9
    assert abs(res_1c["diagnostics"]["dp_objective_eur"] - lp_1c) < 1e-9
    assert res_1c["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert all(math.isfinite(x) for x in res_1c["timeseries"]["shadow_price_eur_per_k"])
    assert res_1c["baseline"]["thermal_feasible"] is True
    assert (
        res_1c["optimized"]["total_cost_eur"]
        <= res_1c["baseline"]["total_cost_eur"] + 1e-9
    )


def test_unified_gamma_decoupling_counterexamples_2a_2b() -> None:
    """Regression tests for unified single-step gamma decoupling (Counterexamples 2A & 2B)."""
    # Counterexample 2A: dt1 in (30, 34, 35, 36, 50) across free and equal_initial modes
    for terminal_mode in ("free", "equal_initial"):
        for dt1 in (30.0, 34.0, 35.0, 36.0, 50.0):
            t_min_1 = 20.0 if terminal_mode == "free" else 18.0
            params_2a: dict[str, Any] = {
                "dni_w_m2": [0.0, 0.0],
                "dhi_w_m2": [0.0, 0.0],
                "solar_zenith_deg": [110.0, 110.0],
                "solar_azimuth_deg": [0.0, 0.0],
                "outdoor_temp_c": [18.0, 15.0],
                "dt_hours": [1.0, dt1],
                "occupancy": 0.0,
                "import_price_eur_per_kwh": [0.30, 0.30],
                "c_thermal_kwh_per_k": 1.0,
                "ua_opaque_kw_per_k": 1.0,
                "window_area_m2": 0.0,
                "q_cool_max_kw": 5.0,
                "q_heat_max_kw": 5.0,
                "t_init_c": 18.0,
                "t_min_c": [18.0, t_min_1],
                "t_max_c": [25.0, 25.0],
                "terminal_mode": terminal_mode,
            }
            res_2a = simulate_bipv_smart_glazing(params_2a)
            lp_2a = _solve_reference_highs_lp(params_2a)
            assert res_2a["diagnostics"]["decoupled_steps"] == 1
            assert abs(res_2a["optimized"]["total_cost_eur"] - lp_2a) < 1e-9
            assert abs(res_2a["diagnostics"]["dp_objective_eur"] - lp_2a) < 1e-9
            assert res_2a["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
            assert res_2a["diagnostics"]["max_thermal_balance_error_c"] < 1e-9
            assert all(
                math.isfinite(x) for x in res_2a["timeseries"]["shadow_price_eur_per_k"]
            )
            assert res_2a["baseline"]["thermal_feasible"] is True
            assert (
                res_2a["optimized"]["total_cost_eur"]
                <= res_2a["baseline"]["total_cost_eur"] + 1e-9
            )

    # Counterexample 2B: Pure EC glazing (q_heat=q_cool=0, glare_penalty=5.0) across gamma_1 in [1e-28, 1e-12]
    ua_tot_2b = 0.35 + (60.0 * 1.10) / 1000.0
    c_th_2b = 1.0
    decay_2b = ua_tot_2b / c_th_2b
    for target_gamma in (1e-28, 1e-20, 9.9e-16, 1e-13, 1e-12):
        dt1_2b = -math.log(target_gamma) / decay_2b
        params_2b: dict[str, Any] = {
            "dni_w_m2": [750.0, 0.0],
            "dhi_w_m2": [120.0, 0.0],
            "solar_zenith_deg": [40.0, 110.0],
            "solar_azimuth_deg": [180.0, 0.0],
            "outdoor_temp_c": [20.0, 20.0],
            "dt_hours": [1.0, dt1_2b],
            "occupancy": [1.0, 0.0],
            "import_price_eur_per_kwh": [0.0, 0.0],
            "export_price_eur_per_kwh": [0.0, 0.0],
            "c_thermal_kwh_per_k": c_th_2b,
            "ua_opaque_kw_per_k": 0.35,
            "window_area_m2": 60.0,
            "bipv_area_m2": 0.0,
            "q_cool_max_kw": 0.0,
            "q_heat_max_kw": 0.0,
            "t_init_c": 20.0,
            "t_min_c": [15.0, 0.0],
            "t_max_c": [50.0, 50.0],
            "glare_penalty_eur_per_klux_h": 5.0,
        }
        res_2b = simulate_bipv_smart_glazing(params_2b)
        lp_2b = _solve_reference_highs_lp(params_2b)
        assert res_2b["diagnostics"]["decoupled_steps"] == 1
        assert abs(res_2b["optimized"]["total_cost_eur"] - lp_2b) < 1e-9
        assert abs(res_2b["diagnostics"]["dp_objective_eur"] - lp_2b) < 1e-9
        assert res_2b["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert res_2b["diagnostics"]["max_thermal_balance_error_c"] < 1e-9
        assert all(
            math.isfinite(x) for x in res_2b["timeseries"]["shadow_price_eur_per_k"]
        )
        assert res_2b["baseline"]["thermal_feasible"] is True
        assert (
            res_2b["optimized"]["total_cost_eur"]
            <= res_2b["baseline"]["total_cost_eur"] + 1e-9
        )


# ---------------------------------------------------------------------------
# 5. Glare Elimination, Discrete Control Mode, Chiller Downsizing & Fuzzing
# ---------------------------------------------------------------------------
def test_summer_glare_elimination_discrete_mode_and_multi_facade() -> None:
    """Verify glare elimination, discrete tint mode, multi-facade BIPV, and CO2 reduction."""
    weather = _make_synthetic_year(48, 1.0)
    # Force warm sunny summer days
    weather["outdoor_temp_c"] = [
        26.0 + 6.0 * math.sin(2.0 * math.pi * (t % 24 - 9) / 24.0) for t in range(48)
    ]
    weather["dni_w_m2"] = [780.0 if 8 <= (t % 24) <= 17 else 0.0 for t in range(48)]
    weather["dhi_w_m2"] = [110.0 if 8 <= (t % 24) <= 17 else 0.0 for t in range(48)]
    weather["solar_zenith_deg"] = [
        35.0 if 8 <= (t % 24) <= 17 else 110.0 for t in range(48)
    ]
    weather["solar_azimuth_deg"] = [
        120.0 + 12.0 * (t % 24 - 8) if 8 <= (t % 24) <= 17 else 0.0 for t in range(48)
    ]
    weather["occupancy"] = [1.0 if 8 <= (t % 24) < 18 else 0.0 for t in range(48)]

    params: dict[str, Any] = {
        **weather,
        "facade_azimuth_deg": 180.0,
        "facade_tilt_deg": 90.0,
        "bipv_area_m2": 120.0,
        "window_area_m2": 80.0,
        "enforce_glare_limit": True,
        "glare_illuminance_threshold_lux": 2200.0,
        "additional_bipv_facades": [
            {"facade_azimuth_deg": 90.0, "facade_tilt_deg": 90.0, "bipv_area_m2": 60.0},
            {
                "facade_azimuth_deg": 270.0,
                "facade_tilt_deg": 90.0,
                "bipv_area_m2": 60.0,
            },
        ],
    }
    res_cont = simulate_bipv_smart_glazing(params)
    assert res_cont["baseline"]["glare_hours"] > 0.0
    assert res_cont["optimized"]["glare_hours"] == 0.0
    assert (
        res_cont["kpis"]["glare_hours_eliminated"]
        == res_cont["baseline"]["glare_hours"]
    )
    assert res_cont["kpis"]["cooling_electric_savings_kwh"] > 0.0
    assert res_cont["kpis"]["net_electricity_bill_savings_eur"] > 0.0
    assert res_cont["kpis"]["co2_reduction_kg"] > 0.0
    assert len(res_cont["bipv"]["additional_facades"]) == 2
    assert res_cont["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9

    # Discrete pure-state control mode: every step has a pure 1.0 state weight
    res_disc = simulate_bipv_smart_glazing(
        {**params, "glazing_control_mode": "discrete"}
    )
    for weights in res_disc["timeseries"]["optimized_state_weights"]:
        assert max(weights) == 1.0
        assert abs(math.fsum(weights) - 1.0) < 1e-12
    assert res_disc["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
    # Discrete cost is >= continuous relaxation cost
    assert (
        res_disc["optimized"]["total_cost_eur"]
        >= res_cont["optimized"]["total_cost_eur"] - 1e-9
    )


def test_smart_glazing_keeps_comfort_when_static_clear_is_thermally_infeasible() -> (
    None
):
    """High solar load + undersized chiller: clear baseline violates T_max while EC glazing stays feasible."""
    n = 12
    params: dict[str, Any] = {
        "dni_w_m2": [850.0] * n,
        "dhi_w_m2": [120.0] * n,
        "solar_zenith_deg": [65.0] * n,
        "solar_azimuth_deg": [180.0] * n,
        "outdoor_temp_c": [34.0] * n,
        "import_price_eur_per_kwh": [0.25] * n,
        "facade_azimuth_deg": 180.0,
        "facade_tilt_deg": 90.0,
        "window_area_m2": 100.0,
        "window_frame_fraction": 0.05,
        "c_thermal_kwh_per_k": 15.0,
        "ua_opaque_kw_per_k": 0.25,
        "q_cool_max_kw": 15.0,
        "q_heat_max_kw": 15.0,
        "t_init_c": 23.0,
        "t_min_c": 20.0,
        "t_max_c": 24.5,
    }
    res = simulate_bipv_smart_glazing(params)
    assert res["baseline"]["thermal_feasible"] is False
    assert res["baseline"]["max_comfort_violation_c"] > 1.0
    assert res["optimized"]["max_comfort_violation_c"] < 1e-8
    assert res["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9


def test_220_randomized_fuzz_trials_dominance_and_parity() -> None:
    """220 randomized fuzz trials verifying unconditional dominance, energy conservation, and parity."""
    rng = random.Random(3172026)
    terminal_modes = ("free", "equal_initial", "at_most_initial", "at_least_initial")

    for trial in range(220):
        n_steps = rng.randint(4, 36)
        dt_h = rng.choice((0.25, 0.5, 1.0))
        dni = [
            0.0 if rng.random() < 0.35 else rng.uniform(0.0, 950.0)
            for _ in range(n_steps)
        ]
        dhi = [
            0.0 if dni[t] == 0.0 and rng.random() < 0.5 else rng.uniform(0.0, 280.0)
            for t in range(n_steps)
        ]
        zen = [
            rng.uniform(90.0, 140.0)
            if (dni[t] == 0.0 and dhi[t] == 0.0)
            else rng.uniform(10.0, 88.0)
            for t in range(n_steps)
        ]
        az = [rng.uniform(0.0, 360.0) for _ in range(n_steps)]
        t_out = [rng.uniform(-15.0, 42.0) for _ in range(n_steps)]
        imp_p = [
            rng.uniform(-0.15, 0.50) if rng.random() < 0.2 else rng.uniform(0.0, 0.50)
            for _ in range(n_steps)
        ]
        exp_p = [imp_p[t] - rng.uniform(0.0, 0.12) for t in range(n_steps)]
        t_min = rng.uniform(18.0, 21.0)
        t_max = t_min + rng.uniform(2.5, 6.0)
        t_init = rng.uniform(t_min + 0.2, t_max - 0.2)

        params: dict[str, Any] = {
            "dni_w_m2": dni,
            "dhi_w_m2": dhi,
            "solar_zenith_deg": zen,
            "solar_azimuth_deg": az,
            "outdoor_temp_c": t_out,
            "wind_speed_m_s": rng.uniform(0.0, 12.0),
            "dt_hours": dt_h,
            "import_price_eur_per_kwh": imp_p,
            "export_price_eur_per_kwh": exp_p,
            "occupancy": [rng.choice((0.0, 0.5, 1.0)) for _ in range(n_steps)],
            "internal_heat_gain_kw": rng.uniform(0.0, 6.0),
            "base_electric_load_kw": rng.uniform(0.0, 10.0),
            "t_min_c": t_min,
            "t_max_c": t_max,
            "t_init_c": t_init,
            "baseline_heat_setpoint_c": rng.choice((None, t_min + 0.5)),
            "baseline_cool_setpoint_c": rng.choice((None, t_max - 0.5)),
            "c_thermal_kwh_per_k": rng.uniform(5.0, 60.0),
            "ua_opaque_kw_per_k": rng.uniform(0.1, 1.2),
            "q_cool_max_kw": 80.0,
            "q_heat_max_kw": 80.0,
            "cop_cool": rng.uniform(2.2, 5.5),
            "cop_heat": rng.uniform(1.8, 4.5),
            "facade_azimuth_deg": rng.uniform(0.0, 360.0),
            "facade_tilt_deg": rng.uniform(0.0, 90.0),
            "iam_model": rng.choice(("martin_ruiz", "ashrae")),
            "bipv_thermal_model": rng.choice(("faiman", "noct")),
            "overhang_depth_m": rng.uniform(0.0, 2.0),
            "horizon_elevation_deg": rng.uniform(0.0, 15.0),
            "bipv_area_m2": rng.uniform(0.0, 200.0),
            "window_area_m2": rng.uniform(0.0, 80.0),
            "glare_penalty_eur_per_klux_h": rng.choice((0.0, 0.05)),
            "terminal_mode": terminal_modes[trial % 4],
            "include_timeseries": False,
        }
        res = simulate_bipv_smart_glazing(params)

        assert res["baseline"]["thermal_feasible"] is True, (
            f"Trial {trial} baseline infeasible"
        )
        assert (
            res["optimized"]["total_cost_eur"]
            <= res["baseline"]["total_cost_eur"] + 1e-9
        ), (
            f"Trial {trial}: opt={res['optimized']['total_cost_eur']} > base={res['baseline']['total_cost_eur']}"
        )
        assert res["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
        assert res["diagnostics"]["max_thermal_balance_error_c"] < 1e-9
        assert res["bipv"]["energy_balance_error_kwh"] < 1e-9
        assert res["optimized"]["max_comfort_violation_c"] < 1e-8
        assert 0.0 <= res["bipv"]["self_consumption_ratio"] <= 1.0 + 1e-12
        assert 0.0 <= res["bipv"]["self_sufficiency_ratio"] <= 1.0 + 1e-12
        state_hrs = math.fsum(res["optimized"]["glazing_state_hours"].values())
        assert abs(state_hrs - res["total_hours"]) < 1e-9


# ---------------------------------------------------------------------------
# 6. Annual 8,760h & 35,040-Step (15-min MTU) Zero-Drift Stress Runs
# ---------------------------------------------------------------------------
def test_annual_8760h_zero_drift_multi_facade_stress_run() -> None:
    """Full 8,760h annual co-simulation: zero drift, dominance, BIPV & glare KPIs."""
    weather = _make_synthetic_year(8760, 1.0, latitude_deg=51.44)
    params: dict[str, Any] = {
        **weather,
        "facade_azimuth_deg": 180.0,
        "facade_tilt_deg": 90.0,
        "bipv_area_m2": 120.0,
        "window_area_m2": 70.0,
        "overhang_depth_m": 0.4,
        "facade_height_m": 3.0,
        "c_thermal_kwh_per_k": 30.0,
        "ua_opaque_kw_per_k": 0.35,
        "q_cool_max_kw": 35.0,
        "q_heat_max_kw": 35.0,
        "t_init_c": 22.0,
        "t_min_c": 20.0,
        "t_max_c": 25.0,
        "terminal_mode": "equal_initial",
        "additional_bipv_facades": [
            {"facade_azimuth_deg": 90.0, "facade_tilt_deg": 90.0, "bipv_area_m2": 60.0},
            {
                "facade_azimuth_deg": 270.0,
                "facade_tilt_deg": 90.0,
                "bipv_area_m2": 60.0,
            },
        ],
        "include_timeseries": False,
    }
    res = simulate_bipv_smart_glazing(params)

    assert res["n_steps"] == 8760
    assert abs(res["total_hours"] - 8760.0) < 1e-9
    assert res["baseline"]["thermal_feasible"] is True
    assert res["optimized"]["total_cost_eur"] < res["baseline"]["total_cost_eur"]
    assert res["bipv"]["generation_kwh"] > 10_000.0
    assert res["kpis"]["net_electricity_bill_savings_eur"] > 0.0
    assert res["kpis"]["co2_reduction_kg"] > 0.0
    assert res["kpis"]["glare_hours_eliminated"] > 0.0
    assert res["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert res["diagnostics"]["max_thermal_balance_error_c"] < 1e-9
    assert res["bipv"]["energy_balance_error_kwh"] < 1e-9
    assert res["diagnostics"]["solver_renormalizations"] >= 1


def test_annual_35040_15min_mtu_zero_drift_stress_run() -> None:
    """Full 35,040-step (15-min MTU) annual co-simulation with exact < 1e-9 EUR parity."""
    weather = _make_synthetic_year(35_040, 0.25, latitude_deg=51.44)
    params: dict[str, Any] = {
        **weather,
        "facade_azimuth_deg": 180.0,
        "facade_tilt_deg": 90.0,
        "bipv_area_m2": 100.0,
        "window_area_m2": 65.0,
        "c_thermal_kwh_per_k": 25.0,
        "ua_opaque_kw_per_k": 0.35,
        "q_cool_max_kw": 35.0,
        "q_heat_max_kw": 35.0,
        "t_init_c": 22.0,
        "t_min_c": 20.0,
        "t_max_c": 25.0,
        "include_timeseries": False,
    }
    res = simulate_bipv_smart_glazing(params)

    assert res["n_steps"] == 35_040
    assert abs(res["total_hours"] - 8760.0) < 1e-9
    assert res["baseline"]["thermal_feasible"] is True
    assert res["optimized"]["total_cost_eur"] < res["baseline"]["total_cost_eur"]
    assert res["diagnostics"]["dispatch_economics_parity_error_eur"] < 1e-9
    assert res["diagnostics"]["max_thermal_balance_error_c"] < 1e-9
    assert res["bipv"]["energy_balance_error_kwh"] < 1e-9


# ---------------------------------------------------------------------------
# 7. Caller Immutability & Exhaustive Validation Tests
# ---------------------------------------------------------------------------
def test_caller_immutability_across_all_public_functions() -> None:
    """No public API function may mutate caller-supplied dicts or nested lists."""
    sol_in: dict[str, Any] = {
        "latitude_deg": 51.44,
        "day_of_year": [1, 172, 355],
        "solar_hour": [9.0, 12.0, 16.0],
    }
    sol_snap = copy.deepcopy(sol_in)
    compute_solar_position(sol_in)
    assert sol_in == sol_snap

    sim_in: dict[str, Any] = {
        "dni_w_m2": [0.0, 600.0, 750.0, 200.0],
        "dhi_w_m2": [0.0, 120.0, 140.0, 90.0],
        "solar_zenith_deg": [110.0, 45.0, 35.0, 70.0],
        "solar_azimuth_deg": [0.0, 150.0, 180.0, 230.0],
        "outdoor_temp_c": [16.0, 25.0, 29.0, 22.0],
        "import_price_eur_per_kwh": [0.18, 0.22, 0.30, 0.20],
        "export_price_eur_per_kwh": [0.05, 0.06, 0.08, 0.05],
        "ec_states": [dict(s) for s in DEFAULT_ELECTROCHROMIC_STATES],
        "additional_bipv_facades": [
            {"facade_azimuth_deg": 90.0, "facade_tilt_deg": 90.0, "bipv_area_m2": 40.0}
        ],
    }
    sim_snap = copy.deepcopy(sim_in)
    compute_perez_facade_irradiance(sim_in)
    simulate_bipv_facade(sim_in)
    simulate_bipv_smart_glazing(sim_in)
    assert sim_in == sim_snap

    ec_in: dict[str, Any] = {
        "poa_effective_w_m2": [100.0, 500.0],
        "occupancy": [1.0, 0.5],
        "ec_states": [dict(s) for s in DEFAULT_ELECTROCHROMIC_STATES],
    }
    ec_snap = copy.deepcopy(ec_in)
    evaluate_electrochromic_glazing(ec_in)
    assert ec_in == ec_snap


def test_exhaustive_input_validation_nan_inf_bool_and_ranges() -> None:
    """Reject NaN, +/-Inf, bools, empty/mismatched lists, bad enums, and infeasible bounds."""
    valid_base: dict[str, Any] = {
        "dni_w_m2": [500.0, 600.0],
        "dhi_w_m2": [100.0, 120.0],
        "solar_zenith_deg": [40.0, 35.0],
        "solar_azimuth_deg": [160.0, 180.0],
        "outdoor_temp_c": [22.0, 24.0],
        "import_price_eur_per_kwh": [0.20, 0.25],
    }

    bad_payloads: list[dict[str, Any]] = [
        # NaN / +/-Inf / bool in sequences & scalars
        {**valid_base, "dni_w_m2": [math.nan, 100.0]},
        {**valid_base, "dhi_w_m2": [math.inf, 100.0]},
        {**valid_base, "outdoor_temp_c": [-math.inf, 20.0]},
        {**valid_base, "dni_w_m2": [True, 100.0]},
        {**valid_base, "dt_hours": True},
        {**valid_base, "c_thermal_kwh_per_k": False},
        {**valid_base, "enforce_glare_limit": 1},
        # Empty / mismatched sequence lengths / non-sequence
        {**valid_base, "dni_w_m2": []},
        {**valid_base, "dhi_w_m2": [100.0]},
        {**valid_base, "dni_w_m2": "not-a-seq"},
        # Out-of-range physical parameters
        {**valid_base, "dni_w_m2": [-1.0, 100.0]},
        {**valid_base, "solar_zenith_deg": [185.0, 35.0]},
        {**valid_base, "facade_tilt_deg": 95.0},
        {**valid_base, "facade_azimuth_deg": -5.0},
        {**valid_base, "ground_albedo": 1.2},
        {**valid_base, "iam_model": "invalid_iam"},
        {**valid_base, "bipv_thermal_model": "invalid_model"},
        {**valid_base, "terminal_mode": "bad_mode"},
        {**valid_base, "glazing_control_mode": "bad_mode"},
        {**valid_base, "c_thermal_kwh_per_k": 0.0},
        {**valid_base, "cop_cool": 0.0},
        {**valid_base, "dt_hours": 0.0},
        # Arbitrage (export > import) & inverted temperature bounds / setpoints
        {**valid_base, "export_price_eur_per_kwh": [0.30, 0.20]},
        {**valid_base, "t_min_c": 26.0, "t_max_c": 24.0},
        {
            **valid_base,
            "baseline_heat_setpoint_c": 25.0,
            "baseline_cool_setpoint_c": 21.0,
        },
        # Bad EC states
        {**valid_base, "ec_states": []},
        {**valid_base, "ec_states": "bad"},
        {
            **valid_base,
            "ec_states": [
                {"name": "", "shgc": 0.4, "t_vis": 0.6, "u_value_w_m2k": 1.1}
            ],
        },
        {
            **valid_base,
            "ec_states": [
                {"name": "dup", "shgc": 0.4, "t_vis": 0.6, "u_value_w_m2k": 1.1},
                {"name": "dup", "shgc": 0.1, "t_vis": 0.1, "u_value_w_m2k": 1.1},
            ],
        },
        {
            **valid_base,
            "ec_states": [
                {"name": "bad", "shgc": 1.5, "t_vis": 0.6, "u_value_w_m2k": 1.1}
            ],
        },
        # Bad additional_bipv_facades
        {**valid_base, "additional_bipv_facades": "bad"},
        # Infeasible terminal modes & thermal bounds
        {
            **valid_base,
            "t_init_c": 18.0,
            "t_min_c": 20.0,
            "t_max_c": 25.0,
            "terminal_mode": "at_most_initial",
        },
        {
            **valid_base,
            "t_init_c": 27.0,
            "t_min_c": 20.0,
            "t_max_c": 25.0,
            "terminal_mode": "at_least_initial",
        },
        {
            **valid_base,
            "q_cool_max_kw": 0.0,
            "q_heat_max_kw": 0.0,
            "outdoor_temp_c": [45.0, 45.0],
            "t_init_c": 24.5,
            "t_min_c": 20.0,
            "t_max_c": 24.6,
        },
        {
            **valid_base,
            "q_cool_max_kw": 0.0,
            "q_heat_max_kw": 0.0,
            "outdoor_temp_c": [35.0, 35.0],
            "t_init_c": 22.0,
            "t_min_c": 20.0,
            "t_max_c": 30.0,
            "terminal_mode": "equal_initial",
        },
    ]

    for idx, bad in enumerate(bad_payloads):
        with pytest.raises(ValueError, match=r".+"):
            simulate_bipv_smart_glazing(bad)
        assert idx >= 0

    # Non-mapping top-level inputs
    with pytest.raises(ValueError, match="mapping"):
        simulate_bipv_smart_glazing("not-a-dict")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-empty"):
        compute_solar_position(
            {"latitude_deg": 51.4, "day_of_year": [], "solar_hour": []}
        )

    # Verify scalar solar position works cleanly too
    single_sol = compute_solar_position(
        {"latitude_deg": 0.0, "day_of_year": 81, "solar_hour": 12.0}
    )
    assert len(single_sol["solar_zenith_deg"]) == 1
    assert single_sol["solar_zenith_deg"][0] < 2.0
