"""Comprehensive tests and centralized HiGHS LP cross-checks for ADMM LEC coordination."""

from __future__ import annotations

import ast
import copy
import inspect
import math
import random
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import admm_lec_coordination as mod
from app.services.calculations.admm_lec_coordination import (
    calculate_admm_lec_coordination,
    solve_admm_lec_coordination,
    solve_rolling_admm_lec,
)

# ---------------------------------------------------------------------------
# Independent Centralized SciPy HiGHS LP Oracle (Test Reference Only)
# ---------------------------------------------------------------------------


def _solve_centralized_highs_lp(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Solve the exact centralized LEC global LP via SciPy HiGHS.

    Returns optimal objective value, status, aggregate net power, and dual
    shadow prices on the community balance / feeder capacity constraints.
    """
    dt = float(payload.get("dt_hours", 1.0))
    c_imp = [float(x) for x in payload["import_price_eur_per_kwh"]]
    horizon = len(c_imp)
    raw_exp = payload.get("export_price_eur_per_kwh")
    c_exp = (
        [min(0.0, p) for p in c_imp] if raw_exp is None else [float(x) for x in raw_exp]
    )
    p2p_fee = float(payload.get("p2p_sharing_fee_eur_per_kwh", 0.0))
    peak_charge = float(payload.get("peak_demand_charge_eur_per_kw", 0.0))
    ov_pen_raw = payload.get("overload_penalty_eur_per_kwh")
    ov_pen: float | None = None if ov_pen_raw is None else float(ov_pen_raw)
    p_imp_max = float(payload["feeder_import_limit_kw"])
    p_exp_max = float(payload.get("feeder_export_limit_kw", p_imp_max))
    buildings: Sequence[Mapping[str, Any]] = payload["buildings"]
    m_count = len(buildings)

    # Per building: p_ch, p_dis, p_curt, p_shed, p_pos, p_neg, e_next (7 * T)
    # Community: P_imp, P_exp, ov_imp, ov_exp (4 * T) + s_peak (1)
    nb = 7 * horizon
    off_g = m_count * nb
    n_vars = off_g + 4 * horizon + 1
    c = np.zeros(n_vars, dtype=np.float64)
    bounds: list[tuple[float | None, float | None]] = []
    half_p2p = 0.5 * p2p_fee

    for m, b in enumerate(buildings):
        off = m * nb
        bess: Mapping[str, Any] = b.get("bess") or b
        cap = float(bess.get("capacity_kwh", 0.0))
        pch = float(bess.get("max_charge_kw", 0.0))
        pdis = float(bess.get("max_discharge_kw", 0.0))
        smin = float(bess.get("soc_min", 0.1))
        smax = float(bess.get("soc_max", 0.9))
        sinit = float(bess.get("soc_init", 0.5))
        raw_sterm = bess.get("soc_terminal")
        sterm = sinit if raw_sterm is None else float(raw_sterm)
        deg = float(bess.get("degradation_eur_per_kwh", 0.0))
        cyc = bool(bess.get("enforce_terminal_soc", False))
        allow_curt = bool(b.get("allow_pv_curtailment", False))
        c_curt = float(b.get("pv_curtailment_cost_eur_per_kwh", 0.0))
        c_shed = float(b.get("load_curtailment_cost_eur_per_kwh", 0.0))
        d_kw = [float(x) for x in b["demand_kw"]]
        raw_pv = b.get("pv_kw")
        pv_kw = [0.0] * horizon if raw_pv is None else [float(x) for x in raw_pv]
        raw_shed = b.get("max_load_curtailment_kw", 0.0)
        if isinstance(raw_shed, int | float):
            shed_max = [min(float(raw_shed), d_kw[t]) for t in range(horizon)]
        else:
            shed_max = [min(float(raw_shed[t]), d_kw[t]) for t in range(horizon)]

        for t in range(horizon):
            c[off + t] = dt * deg
            bounds.append((0.0, pch if cap > 0.0 else 0.0))
        for t in range(horizon):
            c[off + horizon + t] = dt * deg
            bounds.append((0.0, pdis if cap > 0.0 else 0.0))
        for t in range(horizon):
            c[off + 2 * horizon + t] = dt * c_curt
            bounds.append((0.0, pv_kw[t] if allow_curt else 0.0))
        for t in range(horizon):
            c[off + 3 * horizon + t] = dt * c_shed
            bounds.append((0.0, shed_max[t]))
        for t in range(horizon):
            c[off + 4 * horizon + t] = dt * half_p2p
            bounds.append((0.0, None))
        for t in range(horizon):
            c[off + 5 * horizon + t] = dt * half_p2p
            bounds.append((0.0, None))
        for t in range(horizon):
            if cap <= 0.0:
                bounds.append((0.0, 0.0))
            elif cyc and t == horizon - 1:
                bounds.append((sterm * cap, sterm * cap))
            else:
                bounds.append((smin * cap, smax * cap))

    for t in range(horizon):
        c[off_g + t] = dt * (c_imp[t] - half_p2p)
        bounds.append((0.0, p_imp_max if ov_pen is None else None))
    for t in range(horizon):
        c[off_g + horizon + t] = -dt * (c_exp[t] + half_p2p)
        bounds.append((0.0, p_exp_max if ov_pen is None else None))
    for t in range(horizon):
        c[off_g + 2 * horizon + t] = dt * ov_pen if ov_pen is not None else 0.0
        bounds.append((0.0, None if ov_pen is not None else 0.0))
    for t in range(horizon):
        c[off_g + 3 * horizon + t] = dt * ov_pen if ov_pen is not None else 0.0
        bounds.append((0.0, None if ov_pen is not None else 0.0))
    c[off_g + 4 * horizon] = peak_charge
    bounds.append((0.0, None))

    a_eq_rows: list[np.ndarray[Any, np.dtype[np.float64]]] = []
    b_eq_vals: list[float] = []
    a_ub_rows: list[np.ndarray[Any, np.dtype[np.float64]]] = []
    b_ub_vals: list[float] = []

    for m, b in enumerate(buildings):
        off = m * nb
        bess = b.get("bess") or b
        cap = float(bess.get("capacity_kwh", 0.0))
        sinit = float(bess.get("soc_init", 0.5))
        ec = float(bess.get("eta_charge", 0.95))
        ed = float(bess.get("eta_discharge", 0.95))
        d_kw = [float(x) for x in b["demand_kw"]]
        raw_pv = b.get("pv_kw")
        pv_kw = [0.0] * horizon if raw_pv is None else [float(x) for x in raw_pv]
        for t in range(horizon):
            row = np.zeros(n_vars, dtype=np.float64)
            row[off + 6 * horizon + t] = 1.0
            if t > 0:
                row[off + 6 * horizon + t - 1] = -1.0
            row[off + t] = -dt * ec
            row[off + horizon + t] = dt / ed
            a_eq_rows.append(row)
            b_eq_vals.append(sinit * cap if t == 0 else 0.0)

            row2 = np.zeros(n_vars, dtype=np.float64)
            row2[off + 4 * horizon + t] = 1.0
            row2[off + 5 * horizon + t] = -1.0
            row2[off + t] = -1.0
            row2[off + horizon + t] = 1.0
            row2[off + 2 * horizon + t] = -1.0
            row2[off + 3 * horizon + t] = 1.0
            a_eq_rows.append(row2)
            b_eq_vals.append(d_kw[t] - pv_kw[t])

    for t in range(horizon):
        row = np.zeros(n_vars, dtype=np.float64)
        row[off_g + t] = 1.0
        row[off_g + horizon + t] = -1.0
        for m in range(m_count):
            off = m * nb
            row[off + 4 * horizon + t] = -1.0
            row[off + 5 * horizon + t] = 1.0
        a_eq_rows.append(row)
        b_eq_vals.append(0.0)

        rp = np.zeros(n_vars, dtype=np.float64)
        rp[off_g + t] = 1.0
        rp[off_g + 4 * horizon] = -1.0
        a_ub_rows.append(rp)
        b_ub_vals.append(0.0)

        if ov_pen is not None:
            r1 = np.zeros(n_vars, dtype=np.float64)
            r1[off_g + t] = 1.0
            r1[off_g + 2 * horizon + t] = -1.0
            a_ub_rows.append(r1)
            b_ub_vals.append(p_imp_max)

            r2 = np.zeros(n_vars, dtype=np.float64)
            r2[off_g + horizon + t] = 1.0
            r2[off_g + 3 * horizon + t] = -1.0
            a_ub_rows.append(r2)
            b_ub_vals.append(p_exp_max)

    res = linprog(
        c,
        A_ub=np.asarray(a_ub_rows, dtype=np.float64),
        b_ub=np.asarray(b_ub_vals, dtype=np.float64),
        A_eq=np.asarray(a_eq_rows, dtype=np.float64),
        b_eq=np.asarray(b_eq_vals, dtype=np.float64),
        bounds=bounds,
        method="highs",
    )
    agg_net: list[float] = []
    if res.status == 0 and res.x is not None:
        agg_net = [
            float(res.x[off_g + t] - res.x[off_g + horizon + t]) for t in range(horizon)
        ]
    return {
        "status": int(res.status),
        "fun": float(res.fun) if res.fun is not None else math.nan,
        "agg_net_kw": agg_net,
    }


def _make_sample_payload(
    *,
    m_buildings: int = 3,
    horizon: int = 24,
    feeder_import_limit_kw: float = 12.0,
    feeder_export_limit_kw: float = 8.0,
) -> dict[str, Any]:
    """Build a deterministic realistic multi-building LEC test payload."""
    buildings: list[dict[str, Any]] = []
    for m in range(m_buildings):
        demand = [
            2.0
            + (2.5 + 0.5 * m) * (1.0 if 17 <= (t % 24) <= 20 else 0.0)
            + 0.4 * math.sin(t * 0.5 + m)
            for t in range(horizon)
        ]
        pv = [
            max(0.0, (5.5 + 1.2 * m) * math.sin(((t % 24) - 6.0) * math.pi / 12.0))
            if 6 <= (t % 24) <= 18
            else 0.0
            for t in range(horizon)
        ]
        buildings.append(
            {
                "building_id": f"building_{m}",
                "demand_kw": demand,
                "pv_kw": pv,
                "bess": {
                    "capacity_kwh": 12.0 + 3.0 * m,
                    "max_charge_kw": 3.5 + 0.5 * m,
                    "max_discharge_kw": 3.5 + 0.5 * m,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.45,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.94,
                    "degradation_eur_per_kwh": 0.01 + 0.004 * m,
                    "enforce_terminal_soc": (m % 2 == 0),
                },
            }
        )
    return {
        "dt_hours": 1.0,
        "feeder_import_limit_kw": feeder_import_limit_kw,
        "feeder_export_limit_kw": feeder_export_limit_kw,
        "import_price_eur_per_kwh": [
            0.12 + 0.25 * (1.0 if 17 <= (t % 24) <= 20 else 0.0) for t in range(horizon)
        ],
        "export_price_eur_per_kwh": [0.05] * horizon,
        "buildings": buildings,
    }


# ---------------------------------------------------------------------------
# 1. Purity & Module Standards Verification
# ---------------------------------------------------------------------------


def test_module_uses_only_stdlib_and_zero_bare_sum() -> None:
    """Verify pure stdlib imports and exclusive math.fsum usage via AST."""
    src_path = Path(inspect.getfile(mod))
    tree = ast.parse(src_path.read_text(encoding="utf-8"))

    allowed_roots = {"__future__", "math", "dataclasses", "collections", "typing"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                assert root in allowed_roots, f"Disallowed import: {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            assert node.module is not None
            root = node.module.split(".")[0]
            assert root in allowed_roots, f"Disallowed from-import: {node.module}"
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id != "sum", "Bare sum() is forbidden; use math.fsum()"


# ---------------------------------------------------------------------------
# 2. Centralized SciPy HiGHS LP Equivalence (35+ Diverse Multi-Building Scenarios)
# ---------------------------------------------------------------------------


def test_centralized_lp_equivalence_35_scenarios() -> None:
    """Cross-check ADMM against centralized SciPy HiGHS LP on 35 diverse scenarios."""
    rng = random.Random(20260271)
    max_rel_gap = 0.0
    max_feeder_viol = 0.0

    for sc in range(35):
        m_count = rng.randint(2, 6)
        horizon = rng.choice([8, 12, 24, 24])
        dt = rng.choice([0.25, 0.5, 1.0])
        has_neg = sc % 6 == 0
        c_imp = [rng.uniform(-0.06 if has_neg else 0.08, 0.45) for _ in range(horizon)]
        c_exp = [c_imp[t] - rng.uniform(0.0, 0.14) for t in range(horizon)]

        min_spread = min(c_imp[t] - c_exp[t] for t in range(horizon))
        p2p_fee = (
            rng.uniform(0.0, 0.4 * min_spread)
            if (sc % 5 == 1 and min_spread > 0.02)
            else 0.0
        )
        peak_charge = rng.uniform(0.2, 0.8) if (sc % 7 == 2) else 0.0

        buildings: list[dict[str, Any]] = []
        agg_base = [0.0] * horizon
        tot_dis = 0.0
        tot_ch = 0.0
        for m in range(m_count):
            demand = [rng.uniform(0.5, 6.5) for _ in range(horizon)]
            pv = [
                rng.uniform(0.0, 8.0) if (t % 24) in range(6, 19) else 0.0
                for t in range(horizon)
            ]
            for t in range(horizon):
                agg_base[t] += demand[t] - pv[t]

            has_bess = (m == 0) or rng.random() > 0.2
            cap = rng.uniform(8.0, 26.0) if has_bess else 0.0
            p_ch = rng.uniform(2.0, 6.0) if has_bess else 0.0
            p_dis = rng.uniform(2.0, 6.0) if has_bess else 0.0
            tot_ch += p_ch
            tot_dis += p_dis
            smin = rng.uniform(0.05, 0.2)
            smax = rng.uniform(0.8, 0.95)
            sinit = rng.uniform(smin, smax)

            b_dict: dict[str, Any] = {
                "building_id": f"sc{sc}_b{m}",
                "demand_kw": demand,
                "pv_kw": pv,
            }
            if has_bess:
                b_dict["bess"] = {
                    "capacity_kwh": cap,
                    "max_charge_kw": p_ch,
                    "max_discharge_kw": p_dis,
                    "soc_min": smin,
                    "soc_max": smax,
                    "soc_init": sinit,
                    "eta_charge": rng.uniform(0.88, 1.0),
                    "eta_discharge": rng.uniform(0.88, 1.0),
                    "degradation_eur_per_kwh": rng.choice([0.0, 0.008, 0.02, 0.035]),
                    "enforce_terminal_soc": rng.choice([True, False]),
                }
            if sc % 5 == 3:
                b_dict["allow_pv_curtailment"] = True
                b_dict["pv_curtailment_cost_eur_per_kwh"] = rng.uniform(0.0, 0.04)
            if sc % 5 == 4:
                b_dict["max_load_curtailment_kw"] = rng.uniform(0.5, 2.0)
                b_dict["load_curtailment_cost_eur_per_kwh"] = rng.uniform(0.4, 0.9)
            buildings.append(b_dict)

        max_b = max(agg_base)
        min_b = min(agg_base)
        p_imp_max = max(
            1.0, max_b - rng.uniform(0.0, 0.3 * min(max(0.0, max_b), tot_dis))
        )
        p_exp_max = max(
            1.0, -min_b - rng.uniform(0.0, 0.3 * min(max(0.0, -min_b), tot_ch))
        )

        payload: dict[str, Any] = {
            "dt_hours": dt,
            "feeder_import_limit_kw": p_imp_max,
            "feeder_export_limit_kw": p_exp_max,
            "import_price_eur_per_kwh": c_imp,
            "export_price_eur_per_kwh": c_exp,
            "p2p_sharing_fee_eur_per_kwh": p2p_fee,
            "peak_demand_charge_eur_per_kw": peak_charge,
            "buildings": buildings,
            "max_iter": 2500,
            "abs_tol": 1e-6,
            "rel_tol": 1e-5,
            "feeder_tol_kw": 1e-5,
        }

        lp = _solve_centralized_highs_lp(payload)
        if lp["status"] != 0:
            payload["feeder_import_limit_kw"] = max(1.0, max_b + 0.1)
            payload["feeder_export_limit_kw"] = max(1.0, -min_b + 0.1)
            lp = _solve_centralized_highs_lp(payload)
        assert lp["status"] == 0, f"LP oracle failed on scenario {sc}"

        res = solve_admm_lec_coordination(payload)
        assert res["feasible"] is True, f"Scenario {sc} reported infeasible"
        comm = res["community"]
        admm_obj = float(comm["total_cost_eur"])
        lp_obj = float(lp["fun"])
        rel_gap = abs(admm_obj - lp_obj) / max(1.0, abs(lp_obj))
        viol = float(comm["max_feeder_violation_kw"])

        max_rel_gap = max(max_rel_gap, rel_gap)
        max_feeder_viol = max(max_feeder_viol, viol)

        assert rel_gap < 1e-3, (
            f"Scenario {sc}: rel_gap={rel_gap:.2e} (ADMM={admm_obj:.6f}, LP={lp_obj:.6f})"
        )
        assert viol <= 1e-4, f"Scenario {sc}: feeder violation={viol:.2e} kW"

        cons = res["conservation"]
        assert cons["community_kirchhoff_max_error_kw"] < 1e-10
        assert cons["building_kirchhoff_max_error_kw"] < 1e-10
        assert cons["soc_conservation_max_error_kwh"] < 1e-10
        assert cons["global_energy_balance_error_kwh"] < 1e-9

    assert max_rel_gap < 1e-3
    assert max_feeder_viol <= 1e-4


def test_tight_tolerance_lp_gap_under_1e_4_and_all_features() -> None:
    """Verify < 1e-4 relative LP gap with tight tolerances across all feature modes."""
    base = _make_sample_payload(
        m_buildings=3,
        horizon=24,
        feeder_import_limit_kw=11.0,
        feeder_export_limit_kw=6.0,
    )
    variants: list[dict[str, Any]] = [
        copy.deepcopy(base),
        {**copy.deepcopy(base), "p2p_sharing_fee_eur_per_kwh": 0.03},
        {**copy.deepcopy(base), "peak_demand_charge_eur_per_kw": 0.6},
        {
            **copy.deepcopy(base),
            "feeder_import_limit_kw": 5.0,
            "overload_penalty_eur_per_kwh": 1.2,
        },
        {
            **copy.deepcopy(base),
            "feeder_import_limit_kw": 5.0,
            "overload_penalty_eur_per_kwh": 1.2,
            "peak_demand_charge_eur_per_kw": 0.5,
        },
    ]
    # PV curtailment + load shedding combined
    flex = copy.deepcopy(base)
    flex["feeder_import_limit_kw"] = 8.5
    flex["feeder_export_limit_kw"] = 3.0
    flex["buildings"][0]["allow_pv_curtailment"] = True
    flex["buildings"][0]["pv_curtailment_cost_eur_per_kwh"] = 0.02
    flex["buildings"][1]["max_load_curtailment_kw"] = [2.5] * 24
    flex["buildings"][1]["load_curtailment_cost_eur_per_kwh"] = 0.55
    flex["buildings"].append(
        {
            "building_id": "no_bess_curt",
            "demand_kw": [1.5] * 24,
            "pv_kw": [4.0 if 8 <= t <= 16 else 0.0 for t in range(24)],
            "allow_pv_curtailment": True,
            "pv_curtailment_cost_eur_per_kwh": 0.01,
        }
    )
    variants.append(flex)

    for idx, pl in enumerate(variants):
        pl["abs_tol"] = 1e-7
        pl["rel_tol"] = 1e-6
        pl["feeder_tol_kw"] = 1e-6
        pl["max_iter"] = 2500
        res = solve_admm_lec_coordination(pl)
        lp = _solve_centralized_highs_lp(pl)
        assert lp["status"] == 0
        assert res["status"] == "optimal", f"Variant {idx} status={res['status']}"
        rel_gap = abs(res["community"]["total_cost_eur"] - lp["fun"]) / max(
            1.0, abs(lp["fun"])
        )
        assert rel_gap < 1e-4, f"Variant {idx}: rel_gap={rel_gap:.2e}"


# ---------------------------------------------------------------------------
# 3. Shadow-Price Complementarity (Import & Export Congestion)
# ---------------------------------------------------------------------------


def test_shadow_price_complementarity_import_and_export_congestion() -> None:
    """Verify lambda_feeder > 0 on import congestion, < 0 on export, 0 interior."""
    horizon = 6
    # Step 0-1: heavy surplus PV -> binding export cap (lambda < 0)
    # Step 2-3: moderate load -> strictly interior (lambda == 0)
    # Step 4-5: heavy peak load -> binding import cap (lambda > 0)
    payload: dict[str, Any] = {
        "dt_hours": 1.0,
        "feeder_import_limit_kw": 8.0,
        "feeder_export_limit_kw": 4.0,
        "import_price_eur_per_kwh": [0.20] * horizon,
        "export_price_eur_per_kwh": [0.05] * horizon,
        "abs_tol": 1e-7,
        "rel_tol": 1e-6,
        "feeder_tol_kw": 1e-6,
        "buildings": [
            {
                "building_id": "b1",
                "demand_kw": [1.0, 1.0, 3.0, 3.0, 10.0, 10.0],
                "pv_kw": [11.0, 11.0, 1.0, 1.0, 0.0, 0.0],
                "bess": {
                    "capacity_kwh": 20.0,
                    "max_charge_kw": 4.0,
                    "max_discharge_kw": 4.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.02,
                },
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.10,
            },
            {
                "building_id": "b2",
                "demand_kw": [1.0, 1.0, 2.0, 2.0, 9.0, 9.0],
                "pv_kw": [4.0, 4.0, 0.5, 0.5, 0.0, 0.0],
                "bess": {
                    "capacity_kwh": 16.0,
                    "max_charge_kw": 3.0,
                    "max_discharge_kw": 3.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.02,
                },
                "max_load_curtailment_kw": 5.0,
                "load_curtailment_cost_eur_per_kwh": 0.50,
            },
        ],
    }

    res = solve_admm_lec_coordination(payload)
    assert res["status"] == "optimal"
    assert res["feasible"] is True

    comm = res["community"]
    net_p = comm["net_power_kw"]
    lam = comm["lambda_feeder_eur_per_kwh"]

    for t in range(horizon):
        if net_p[t] < 8.0 - 1e-3 and net_p[t] > -4.0 + 1e-3:
            assert abs(lam[t]) <= 1e-4, f"Step {t} interior but lambda={lam[t]}"
        if lam[t] > 1e-3:
            assert net_p[t] >= 8.0 - 1e-3, f"Step {t}: lam>0 requires import-binding"
        if lam[t] < -1e-3:
            assert net_p[t] <= -4.0 + 1e-3, f"Step {t}: lam<0 requires export-binding"

    # Confirm both import congestion (step 4 or 5) and export congestion (step 0 or 1)
    assert max(lam[4], lam[5]) > 0.01
    assert min(lam[0], lam[1]) < -0.01
    assert abs(lam[2]) <= 1e-4 and abs(lam[3]) <= 1e-4

    # Cross-check marginal cost reduction against HiGHS LP sensitivity (dJ / dP_imp_max)
    lp0 = _solve_centralized_highs_lp(payload)
    eps_cap = 0.05
    p_plus = copy.deepcopy(payload)
    p_plus["feeder_import_limit_kw"] = 8.0 + eps_cap
    lp1 = _solve_centralized_highs_lp(p_plus)
    # Finite-difference marginal value of loosening import cap across all steps
    fd_value = (lp0["fun"] - lp1["fun"]) / eps_cap
    sum_pos_lam = math.fsum(max(0.0, v) for v in lam)
    assert abs(fd_value - sum_pos_lam) < 0.05


# ---------------------------------------------------------------------------
# 4. Uncoordinated vs Coordinated Overload Elimination & Privacy Invariant
# ---------------------------------------------------------------------------


def test_uncoordinated_vs_coordinated_eliminates_transformer_overloads() -> None:
    """Verify ADMM eliminates feeder overloads created by selfish buildings."""
    payload: dict[str, Any] = {
        "dt_hours": 1.0,
        "feeder_import_limit_kw": 12.0,
        "feeder_export_limit_kw": 8.0,
        "import_price_eur_per_kwh": [0.10] * 6 + [0.25] * 10 + [0.45] * 4 + [0.12] * 4,
        "export_price_eur_per_kwh": [0.05] * 24,
        "buildings": [
            {
                "building_id": f"house_{m}",
                "demand_kw": [2.0] * 6 + [3.0] * 10 + [6.5] * 4 + [2.0] * 4,
                "pv_kw": [0.0] * 6 + [5.0] * 10 + [0.0] * 8,
                "bess": {
                    "capacity_kwh": 15.0,
                    "max_charge_kw": 5.0,
                    "max_discharge_kw": 4.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.2,
                    "degradation_eur_per_kwh": 0.01,
                },
            }
            for m in range(3)
        ],
    }
    out = calculate_admm_lec_coordination(payload)
    bc = out["baseline_comparison"]
    assert bc["uncoordinated_max_feeder_violation_kw"] > 1.0
    assert bc["uncoordinated_overload_timesteps"] >= 1
    assert bc["coordinated_max_feeder_violation_kw"] <= 1e-5
    assert bc["coordinated_overload_timesteps"] == 0
    assert bc["overloads_eliminated"] is True
    assert bc["overload_energy_eliminated_kwh"] > 1.0
    assert bc["cost_savings_vs_individual_eur"] >= -1e-6

    # Verify each building's uncoordinated selfish dispatch matches single-building LP
    for m, b_cfg in enumerate(payload["buildings"]):
        single_pl = {
            "dt_hours": 1.0,
            "feeder_import_limit_kw": 1e6,
            "feeder_export_limit_kw": 1e6,
            "import_price_eur_per_kwh": payload["import_price_eur_per_kwh"],
            "export_price_eur_per_kwh": payload["export_price_eur_per_kwh"],
            "buildings": [b_cfg],
        }
        lp_m = _solve_centralized_highs_lp(single_pl)
        b_rep = out["uncoordinated"]["buildings"][m]
        p_net = b_rep["net_power_kw"]
        bill_m = (
            math.fsum(
                payload["import_price_eur_per_kwh"][t] * max(p_net[t], 0.0)
                - payload["export_price_eur_per_kwh"][t] * max(-p_net[t], 0.0)
                for t in range(24)
            )
            + b_rep["degradation_cost_eur"]
            + b_rep["curtailment_cost_eur"]
        )
        assert abs(bill_m - lp_m["fun"]) < 1e-10


def test_privacy_invariant_coordinator_only_receives_net_power(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prove coordinator never receives demand, PV, BESS, or SoC data."""
    payload = _make_sample_payload(m_buildings=3, horizon=12)
    observed_calls: list[dict[str, Any]] = []
    orig_update = mod._coordinator_z_update

    def spy_coordinator_z_update(
        building_net_powers: Sequence[Sequence[float]],
        z_m_prev: Sequence[Sequence[float]],
        u_prev: Sequence[float],
        **kwargs: Any,
    ) -> tuple[list[list[float]], list[float], list[float], list[float]]:
        # Ensure every argument is numeric arrays/scalars — zero building specs!
        assert len(building_net_powers) == 3
        for row in building_net_powers:
            assert len(row) == 12
            assert all(isinstance(v, float) for v in row)
        forbidden_keys = {"demand_kw", "pv_kw", "bess", "soc_kwh", "charge_kw"}
        assert forbidden_keys.isdisjoint(kwargs.keys())
        observed_calls.append({"n_buildings": len(building_net_powers)})
        return orig_update(building_net_powers, z_m_prev, u_prev, **kwargs)

    monkeypatch.setattr(mod, "_coordinator_z_update", spy_coordinator_z_update)
    res = solve_admm_lec_coordination(payload)

    assert res["status"] == "optimal"
    assert len(observed_calls) == res["iterations"]
    assert res["privacy"]["coordinator_received_fields"] == ["net_power_kw"]
    assert "demand_kw" in res["privacy"]["private_fields_withheld"]
    assert "bess" in res["privacy"]["private_fields_withheld"]
    assert res["privacy"]["messages_exchanged"] == 2 * 3 * res["iterations"]


# ---------------------------------------------------------------------------
# 5. Residual Decay, Adaptive Rho, Infeasibility & Edge Cases
# ---------------------------------------------------------------------------


def test_residual_decay_and_adaptive_rho_balancing() -> None:
    """Verify residual decay and adaptive rho correction from extreme initial rho."""
    payload = _make_sample_payload(
        m_buildings=3, horizon=24, feeder_import_limit_kw=10.0
    )
    payload["rho"] = 1e-3
    payload["adaptive_rho"] = True
    res_adapt = solve_admm_lec_coordination(payload)

    assert res_adapt["status"] == "optimal"
    assert res_adapt["final_rho"] > 1e-3
    assert len(res_adapt["primal_residual_history"]) == res_adapt["iterations"]
    assert len(res_adapt["dual_residual_history"]) == res_adapt["iterations"]
    assert len(res_adapt["rho_history"]) == res_adapt["iterations"]
    assert res_adapt["primal_residual"] < res_adapt["primal_residual_history"][0]

    # Also verify adaptive_rho=False works cleanly and converges from high rho
    payload_high = _make_sample_payload(m_buildings=2, horizon=12)
    payload_high["rho"] = 50.0
    payload_high["adaptive_rho"] = True
    res_high = solve_admm_lec_coordination(payload_high)
    assert res_high["status"] == "optimal"
    assert res_high["final_rho"] < 50.0

    payload_fixed = _make_sample_payload(m_buildings=2, horizon=12)
    payload_fixed["rho"] = 0.25
    payload_fixed["adaptive_rho"] = False
    payload_fixed["initial_z_bar"] = [1.0] * 12
    payload_fixed["initial_dual_u"] = [0.5] * 12
    res_fixed = solve_admm_lec_coordination(payload_fixed)
    assert res_fixed["status"] == "optimal"
    assert res_fixed["final_rho"] == 0.25


def test_hard_infeasible_import_and_export_caps_honest_reporting() -> None:
    """Verify honest infeasibility and slack reporting when feeder cap is unreachable."""
    # Uncontrollable import demand = 20 kW; max BESS discharge = 2 kW; cap = 5 kW
    inf_import: dict[str, Any] = {
        "dt_hours": 1.0,
        "feeder_import_limit_kw": 5.0,
        "feeder_export_limit_kw": 5.0,
        "import_price_eur_per_kwh": [0.20] * 8,
        "export_price_eur_per_kwh": [0.05] * 8,
        "buildings": [
            {
                "building_id": "b1",
                "demand_kw": [10.0] * 8,
                "pv_kw": [0.0] * 8,
                "bess": {
                    "capacity_kwh": 10.0,
                    "max_charge_kw": 2.0,
                    "max_discharge_kw": 2.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                },
            },
            {"building_id": "b2", "demand_kw": [10.0] * 8, "pv_kw": [0.0] * 8},
        ],
    }
    res_imp = solve_admm_lec_coordination(inf_import)
    assert res_imp["feasible"] is False
    assert res_imp["converged"] is False
    assert res_imp["status"] == "infeasible"
    assert res_imp["community"]["max_import_overload_kw"] > 10.0
    assert res_imp["community"]["total_overload_kwh"] > 80.0
    assert res_imp["community"]["overload_timesteps"] == 8
    assert res_imp["conservation"]["building_kirchhoff_max_error_kw"] < 1e-10
    assert res_imp["conservation"]["soc_conservation_max_error_kwh"] < 1e-10

    # Uncontrollable PV export = -16 kW; no curtailment, no BESS; export cap = 3 kW
    inf_export: dict[str, Any] = {
        "dt_hours": 1.0,
        "feeder_import_limit_kw": 10.0,
        "feeder_export_limit_kw": 3.0,
        "import_price_eur_per_kwh": [0.20] * 6,
        "export_price_eur_per_kwh": [0.05] * 6,
        "buildings": [
            {"building_id": "pv_only", "demand_kw": [0.0] * 6, "pv_kw": [16.0] * 6}
        ],
    }
    res_exp = solve_admm_lec_coordination(inf_export)
    assert res_exp["feasible"] is False
    assert res_exp["status"] == "infeasible"
    assert abs(res_exp["community"]["max_export_overload_kw"] - 13.0) < 1e-6


def test_max_iter_reached_on_feasible_problem_never_reports_infeasible() -> None:
    """Exhausting max_iter on a feasible problem must report max_iter_reached, not infeasible."""
    feasible_pl = _make_sample_payload(
        m_buildings=2,
        horizon=24,
        feeder_import_limit_kw=8.5,
        feeder_export_limit_kw=6.0,
    )

    # With max_iter=1, ADMM cannot converge or satisfy the tight feeder cap yet
    early = solve_admm_lec_coordination({**copy.deepcopy(feasible_pl), "max_iter": 1})
    assert early["status"] == "max_iter_reached"
    assert early["converged"] is False
    assert early["feasible"] is False
    assert early["iterations"] == 1
    assert early["community"]["max_feeder_violation_kw"] > 0.0

    # Same problem with full budget converges cleanly to optimal & feasible
    full = solve_admm_lec_coordination({**copy.deepcopy(feasible_pl), "max_iter": 2000})
    assert full["status"] == "optimal"
    assert full["converged"] is True
    assert full["feasible"] is True
    assert full["community"]["max_feeder_violation_kw"] <= 1e-5

    # Genuinely infeasible problem still reports status="infeasible" & feasible=False
    infeasible_pl = {
        **copy.deepcopy(feasible_pl),
        "feeder_import_limit_kw": 0.5,
        "max_iter": 500,
    }
    inf_res = solve_admm_lec_coordination(infeasible_pl)
    assert inf_res["status"] == "infeasible"
    assert inf_res["feasible"] is False
    assert inf_res["community"]["max_feeder_violation_kw"] > 1.0


def test_uncoordinated_negative_price_with_pv_and_load_curtailment_matches_lp() -> None:
    """Verify _solve_uncoordinated_building matches HiGHS LP at curtailment saturation breakpoints."""
    # Verifier repro: negative export/import prices + PV curtailment + simultaneous ch/dis
    repro: dict[str, Any] = {
        "dt_hours": 1.0,
        "feeder_import_limit_kw": 100.0,
        "feeder_export_limit_kw": 100.0,
        "import_price_eur_per_kwh": [0.05, -0.50],
        "export_price_eur_per_kwh": [-0.10, -0.50],
        "abs_tol": 1e-7,
        "rel_tol": 1e-6,
        "buildings": [
            {
                "building_id": "single_b",
                "demand_kw": [0.5, 0.0],
                "pv_kw": [2.0, 0.0],
                "bess": {
                    "capacity_kwh": 10.0,
                    "max_charge_kw": 6.0,
                    "max_discharge_kw": 6.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_charge": 0.9,
                    "eta_discharge": 0.9,
                    "degradation_eur_per_kwh": 0.0,
                    "enforce_terminal_soc": False,
                },
                "allow_pv_curtailment": True,
                "pv_curtailment_cost_eur_per_kwh": 0.0,
            }
        ],
    }
    lp_repro = _solve_centralized_highs_lp(repro)
    assert lp_repro["status"] == 0
    comp = calculate_admm_lec_coordination(repro)
    uncoord_cost = comp["uncoordinated"]["individual_total_cost_eur"]
    coord_cost = comp["coordinated"]["community"]["total_cost_eur"]
    assert abs(uncoord_cost - lp_repro["fun"]) < 1e-12
    assert abs(coord_cost - uncoord_cost) < 1e-5
    assert abs(comp["baseline_comparison"]["cost_savings_vs_individual_eur"]) < 1e-5

    # 40 randomized single-building HiGHS LP cross-checks with negative prices & curtailment
    rng = random.Random(2710040)
    for trial in range(40):
        horizon = rng.choice([2, 4, 8, 12])
        dt = rng.choice([0.5, 1.0])
        c_imp = [rng.uniform(-0.60, 0.30) for _ in range(horizon)]
        c_exp = [c_imp[t] - rng.uniform(0.0, 0.25) for t in range(horizon)]
        cap = rng.uniform(5.0, 20.0)
        smin = rng.uniform(0.05, 0.2)
        smax = rng.uniform(0.8, 0.95)
        pl: dict[str, Any] = {
            "dt_hours": dt,
            "feeder_import_limit_kw": 1e5,
            "feeder_export_limit_kw": 1e5,
            "import_price_eur_per_kwh": c_imp,
            "export_price_eur_per_kwh": c_exp,
            "max_iter": 1,
            "buildings": [
                {
                    "building_id": f"unc_{trial}",
                    "demand_kw": [rng.uniform(0.0, 5.0) for _ in range(horizon)],
                    "pv_kw": [rng.uniform(0.0, 6.0) for _ in range(horizon)],
                    "bess": {
                        "capacity_kwh": cap,
                        "max_charge_kw": rng.uniform(2.0, 8.0),
                        "max_discharge_kw": rng.uniform(2.0, 8.0),
                        "soc_min": smin,
                        "soc_max": smax,
                        "soc_init": rng.uniform(smin, smax),
                        "eta_charge": rng.uniform(0.80, 0.98),
                        "eta_discharge": rng.uniform(0.80, 0.98),
                        "degradation_eur_per_kwh": rng.choice([0.0, 0.0, 0.005, 0.02]),
                        "enforce_terminal_soc": rng.choice([True, False]),
                    },
                    "allow_pv_curtailment": True,
                    "pv_curtailment_cost_eur_per_kwh": rng.choice([0.0, 0.02, 0.08]),
                    "max_load_curtailment_kw": rng.choice([0.0, 1.5, 3.0]),
                    "load_curtailment_cost_eur_per_kwh": rng.choice([0.0, 0.10, 0.40]),
                }
            ],
        }
        lp_val = _solve_centralized_highs_lp(pl)["fun"]
        unc_val = calculate_admm_lec_coordination(pl)["uncoordinated"][
            "individual_total_cost_eur"
        ]
        rel_err = abs(unc_val - lp_val) / max(1.0, abs(lp_val))
        assert rel_err < 1e-10, (
            f"Trial {trial}: LP={lp_val:.8f}, uncoord={unc_val:.8f}, err={rel_err:.2e}"
        )


def test_flat_bess_keys_single_step_and_extreme_negative_price_zero_deg() -> None:
    """Exercise flat BESS schema, T=1, single building, and negative prices with deg=0."""
    # Single step T=1 with flat BESS keys & omitted export price / feeder_export_limit
    pl_t1: dict[str, Any] = {
        "dt_hours": 0.5,
        "feeder_import_limit_kw": 5.0,
        "import_price_eur_per_kwh": [-0.08],
        "buildings": [
            {
                "building_id": "flat_b",
                "demand_kw": [2.0],
                "capacity_kwh": 10.0,
                "max_charge_kw": 4.0,
                "max_discharge_kw": 4.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.9,
                "eta_charge": 0.9,
                "eta_discharge": 0.9,
                "degradation_eur_per_kwh": 0.0,
                "enforce_terminal_soc": True,
            }
        ],
    }
    res_t1 = solve_admm_lec_coordination(pl_t1)
    lp_t1 = _solve_centralized_highs_lp(pl_t1)
    assert lp_t1["status"] == 0
    assert res_t1["status"] == "optimal"
    assert abs(res_t1["community"]["total_cost_eur"] - lp_t1["fun"]) < 1e-4

    # Also check uncoordinated selfish solver on negative prices with deg=0 and curtailment
    comp_neg = calculate_admm_lec_coordination(
        {
            "dt_hours": 1.0,
            "feeder_import_limit_kw": 20.0,
            "feeder_export_limit_kw": 20.0,
            "import_price_eur_per_kwh": [-0.10, -0.10, 0.25, 0.25],
            "export_price_eur_per_kwh": [-0.15, -0.15, 0.05, 0.05],
            "buildings": [
                {
                    "building_id": "neg_b",
                    "demand_kw": [1.0, 1.0, 4.0, 4.0],
                    "pv_kw": [6.0, 6.0, 0.0, 0.0],
                    "bess": {
                        "capacity_kwh": 10.0,
                        "max_charge_kw": 4.0,
                        "max_discharge_kw": 4.0,
                        "soc_min": 0.1,
                        "soc_max": 0.9,
                        "soc_init": 0.9,
                        "eta_charge": 0.9,
                        "eta_discharge": 0.9,
                        "degradation_eur_per_kwh": 0.0,
                        "enforce_terminal_soc": False,
                    },
                    "allow_pv_curtailment": True,
                    "pv_curtailment_cost_eur_per_kwh": 0.0,
                },
                {
                    "building_id": "neg_no_bess",
                    "demand_kw": [2.0, 2.0, 2.0, 2.0],
                    "pv_kw": [5.0, 5.0, 0.0, 0.0],
                    "allow_pv_curtailment": True,
                    "pv_curtailment_cost_eur_per_kwh": 0.01,
                    "max_load_curtailment_kw": 1.0,
                    "load_curtailment_cost_eur_per_kwh": 0.20,
                },
            ],
        }
    )
    assert comp_neg["coordinated"]["feasible"] is True
    assert (
        comp_neg["uncoordinated"]["conservation"]["global_energy_balance_error_kwh"]
        < 1e-10
    )


# ---------------------------------------------------------------------------
# 6. 160 Randomized Multi-Building Fuzz Trials
# ---------------------------------------------------------------------------


def test_160_randomized_multi_building_fuzz_trials() -> None:
    """Fuzz 160 diverse multi-building configurations for conservation & bounds."""
    rng = random.Random(27100160)
    feasible_count = 0
    infeasible_count = 0

    for trial in range(160):
        m_count = rng.randint(1, 5)
        horizon = rng.choice([1, 4, 8, 12, 24])
        dt = rng.choice([0.25, 0.5, 1.0])
        neg_mode = trial % 10 == 0
        c_imp = [rng.uniform(-0.05 if neg_mode else 0.05, 0.50) for _ in range(horizon)]
        c_exp = [c_imp[t] - rng.uniform(0.0, 0.15) for t in range(horizon)]
        min_spread = min(c_imp[t] - c_exp[t] for t in range(horizon))
        p2p_fee = (
            rng.uniform(0.0, 0.5 * min_spread)
            if (trial % 7 == 0 and min_spread > 0.01)
            else 0.0
        )
        peak_charge = rng.uniform(0.0, 0.5) if trial % 9 == 0 else 0.0
        ov_pen: float | None = rng.uniform(0.8, 2.0) if trial % 11 == 0 else None

        buildings: list[dict[str, Any]] = []
        agg_base = [0.0] * horizon
        for m in range(m_count):
            demand = [rng.uniform(0.0, 6.0) for _ in range(horizon)]
            pv = [rng.uniform(0.0, 7.0) for _ in range(horizon)]
            for t in range(horizon):
                agg_base[t] += demand[t] - pv[t]
            b_dict: dict[str, Any] = {
                "building_id": f"t{trial}_b{m}",
                "demand_kw": demand,
                "pv_kw": pv,
            }
            if rng.random() > 0.25:
                cap = rng.uniform(4.0, 20.0)
                smin = rng.uniform(0.0, 0.2)
                smax = rng.uniform(max(smin, 0.7), 1.0)
                sinit = rng.uniform(smin, smax)
                b_dict["bess"] = {
                    "capacity_kwh": cap,
                    "max_charge_kw": rng.uniform(0.0, 5.0),
                    "max_discharge_kw": rng.uniform(0.0, 5.0),
                    "soc_min": smin,
                    "soc_max": smax,
                    "soc_init": sinit,
                    "eta_charge": rng.uniform(0.85, 1.0),
                    "eta_discharge": rng.uniform(0.85, 1.0),
                    "degradation_eur_per_kwh": rng.choice([0.0, 0.01, 0.03]),
                    "enforce_terminal_soc": rng.choice([True, False]),
                }
            if trial % 6 == 0:
                b_dict["allow_pv_curtailment"] = True
                b_dict["pv_curtailment_cost_eur_per_kwh"] = rng.uniform(0.0, 0.05)
            if trial % 8 == 0:
                b_dict["max_load_curtailment_kw"] = rng.uniform(0.0, 2.0)
                b_dict["load_curtailment_cost_eur_per_kwh"] = rng.uniform(0.2, 0.8)
            buildings.append(b_dict)

        # Intentionally generate ~10% tight/infeasible hard caps and ~90% feasible caps
        if trial % 13 == 0 and ov_pen is None:
            p_imp_max = max(0.0, max(agg_base) * 0.2)
            p_exp_max = max(0.0, -min(agg_base) * 0.2)
        else:
            p_imp_max = max(0.5, max(agg_base) + 0.5)
            p_exp_max = max(0.5, -min(agg_base) + 0.5)

        res = solve_admm_lec_coordination(
            {
                "dt_hours": dt,
                "feeder_import_limit_kw": p_imp_max,
                "feeder_export_limit_kw": p_exp_max,
                "import_price_eur_per_kwh": c_imp,
                "export_price_eur_per_kwh": c_exp,
                "p2p_sharing_fee_eur_per_kwh": p2p_fee,
                "peak_demand_charge_eur_per_kw": peak_charge,
                "overload_penalty_eur_per_kwh": ov_pen,
                "buildings": buildings,
                "abs_tol": 1e-4,
                "rel_tol": 1e-4,
                "feeder_tol_kw": 1e-3,
                "max_iter": 400,
            }
        )

        # Exact conservation & physical bounds must ALWAYS hold, feasible or not!
        cons = res["conservation"]
        assert cons["community_kirchhoff_max_error_kw"] < 1e-9
        assert cons["building_kirchhoff_max_error_kw"] < 1e-9
        assert cons["soc_conservation_max_error_kwh"] < 1e-9
        assert cons["global_energy_balance_error_kwh"] < 1e-8
        assert math.isfinite(res["community"]["total_cost_eur"])

        for m, b_rep in enumerate(res["buildings"]):
            b_cfg = buildings[m].get("bess")
            if b_cfg is not None:
                cap = float(b_cfg["capacity_kwh"])
                e_min = float(b_cfg["soc_min"]) * cap
                e_max = float(b_cfg["soc_max"]) * cap
                for e_val in b_rep["soc_kwh"]:
                    assert e_min - 1e-7 <= e_val <= e_max + 1e-7
                if b_cfg["enforce_terminal_soc"]:
                    assert abs(b_rep["soc_kwh"][-1] - b_rep["soc_kwh"][0]) < 1e-7
                for pch in b_rep["charge_kw"]:
                    assert -1e-9 <= pch <= float(b_cfg["max_charge_kw"]) + 1e-7
                for pdis in b_rep["discharge_kw"]:
                    assert -1e-9 <= pdis <= float(b_cfg["max_discharge_kw"]) + 1e-7

        if res["feasible"]:
            feasible_count += 1
            if ov_pen is None:
                assert res["community"]["max_feeder_violation_kw"] <= 1e-3 + 1e-9
        else:
            infeasible_count += 1
            assert res["community"]["max_feeder_violation_kw"] > 1e-3

    assert feasible_count >= 120
    assert infeasible_count >= 1


# ---------------------------------------------------------------------------
# 7. Rolling 8,760h Annual Multi-Building LEC Coordination
# ---------------------------------------------------------------------------


def test_rolling_8760h_annual_multi_building_lec() -> None:
    """Verify full-year 8,760h rolling-day LEC coordination and SoC conservation."""
    horizon = 8760
    payload: dict[str, Any] = {
        "dt_hours": 1.0,
        "window_steps": 24,
        "feeder_import_limit_kw": 11.0,
        "feeder_export_limit_kw": 10.0,
        "import_price_eur_per_kwh": [
            0.12 + 0.18 * (1.0 if 17 <= (t % 24) <= 21 else 0.0) for t in range(horizon)
        ],
        "export_price_eur_per_kwh": [0.05] * horizon,
        "abs_tol": 1e-4,
        "rel_tol": 1e-4,
        "feeder_tol_kw": 1e-3,
        "buildings": [
            {
                "building_id": f"annual_b{m}",
                "demand_kw": [
                    2.0
                    + 3.0 * (1.0 if 17 <= (t % 24) <= 21 else 0.0)
                    + 0.5 * math.sin(t / 12.0 + m)
                    for t in range(horizon)
                ],
                "pv_kw": [
                    max(
                        0.0,
                        (5.5 + m)
                        * math.sin(((t % 24) - 6.0) * math.pi / 12.0)
                        * (0.6 + 0.4 * math.sin(2.0 * math.pi * t / horizon)),
                    )
                    if 6 <= (t % 24) <= 18
                    else 0.0
                    for t in range(horizon)
                ],
                "bess": {
                    "capacity_kwh": 14.0,
                    "max_charge_kw": 4.0,
                    "max_discharge_kw": 4.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.5,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.01,
                },
            }
            for m in range(3)
        ],
    }

    res = solve_rolling_admm_lec(payload)
    assert res["status"] == "optimal"
    assert res["windows_count"] == 365
    assert res["all_windows_converged"] is True
    assert res["all_windows_feasible"] is True
    assert len(res["community"]["net_power_kw"]) == horizon
    assert len(res["community"]["lambda_feeder_eur_per_kwh"]) == horizon
    assert res["community"]["max_feeder_violation_kw"] <= 1e-3

    for b_rep in res["buildings"]:
        assert len(b_rep["net_power_kw"]) == horizon
        assert len(b_rep["soc_kwh"]) == horizon + 1
        assert b_rep["kirchhoff_max_error_kw"] < 1e-10
        assert b_rep["soc_max_error_kwh"] < 1e-10

    cons = res["conservation"]
    assert cons["community_kirchhoff_max_error_kw"] < 1e-10
    assert cons["building_kirchhoff_max_error_kw"] < 1e-10
    assert cons["soc_conservation_max_error_kwh"] < 1e-10
    assert cons["global_energy_balance_error_kwh"] < 1e-8


def test_rolling_with_receding_lookahead_and_partial_final_window() -> None:
    """Verify receding-horizon lookahead, fixed rho warm-start, and non-divisible T."""
    payload = _make_sample_payload(
        m_buildings=2, horizon=50, feeder_import_limit_kw=10.0
    )
    payload["window_steps"] = 24
    payload["lookahead_steps"] = 6
    payload["rho"] = 0.2
    payload["warm_start_dual"] = True
    res = solve_rolling_admm_lec(payload)

    assert res["windows_count"] == 3
    assert res["status"] == "optimal"
    assert res["all_windows_feasible"] is True
    assert len(res["community"]["net_power_kw"]) == 50
    assert len(res["buildings"][0]["soc_kwh"]) == 51
    assert abs(res["buildings"][0]["soc_fraction"][-1] - 0.45) < 1e-6
    assert res["conservation"]["soc_conservation_max_error_kwh"] < 1e-10
    assert res["conservation"]["global_energy_balance_error_kwh"] < 1e-9


def test_rolling_max_iter_reached_never_reports_infeasible() -> None:
    """Rolling solver must report max_iter_reached (not infeasible) when max_iter hits."""
    feasible_pl = _make_sample_payload(
        m_buildings=2,
        horizon=48,
        feeder_import_limit_kw=8.5,
        feeder_export_limit_kw=6.0,
    )
    feasible_pl["window_steps"] = 24
    feasible_pl["lookahead_steps"] = 0

    # With max_iter=1, unconverged windows violate the hard cap (feasible=False)
    # but have status="max_iter_reached", never "infeasible".
    early = solve_rolling_admm_lec({**copy.deepcopy(feasible_pl), "max_iter": 1})
    assert early["status"] == "max_iter_reached"
    assert early["all_windows_converged"] is False
    assert early["all_windows_feasible"] is False
    assert all(w["status"] == "max_iter_reached" for w in early["windows"])

    # With full iteration budget, the exact same rolling problem is optimal & feasible.
    full = solve_rolling_admm_lec({**copy.deepcopy(feasible_pl), "max_iter": 2000})
    assert full["status"] == "optimal"
    assert full["all_windows_converged"] is True
    assert full["all_windows_feasible"] is True

    # Genuinely infeasible hard feeder cap still reports status="infeasible".
    infeasible_pl = {
        **copy.deepcopy(feasible_pl),
        "feeder_import_limit_kw": 0.5,
        "max_iter": 500,
    }
    inf_res = solve_rolling_admm_lec(infeasible_pl)
    assert inf_res["status"] == "infeasible"
    assert inf_res["all_windows_feasible"] is False
    assert any(w["status"] == "infeasible" for w in inf_res["windows"])


def test_explicit_soc_terminal_matches_highs_lp_and_rejects_unreachable() -> None:
    """Verify explicit soc_terminal matches HiGHS LP and unreachable targets report infeasible."""
    pl: dict[str, Any] = {
        "dt_hours": 1.0,
        "feeder_import_limit_kw": 12.0,
        "feeder_export_limit_kw": 8.0,
        "import_price_eur_per_kwh": [0.10, 0.12, 0.35, 0.40, 0.15, 0.10],
        "export_price_eur_per_kwh": [0.05] * 6,
        "abs_tol": 1e-7,
        "rel_tol": 1e-6,
        "feeder_tol_kw": 1e-6,
        "buildings": [
            {
                "building_id": "up_target",
                "demand_kw": [2.0, 2.0, 4.0, 4.0, 2.0, 2.0],
                "pv_kw": [0.0, 3.0, 4.0, 2.0, 0.0, 0.0],
                "bess": {
                    "capacity_kwh": 10.0,
                    "max_charge_kw": 3.0,
                    "max_discharge_kw": 3.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.2,
                    "soc_terminal": 0.75,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.01,
                    "enforce_terminal_soc": True,
                },
            },
            {
                "building_id": "down_target_flat",
                "demand_kw": [3.0, 2.0, 5.0, 5.0, 2.0, 1.0],
                "pv_kw": [0.0, 1.0, 1.0, 0.0, 0.0, 0.0],
                "capacity_kwh": 12.0,
                "max_charge_kw": 3.0,
                "max_discharge_kw": 3.0,
                "soc_min": 0.1,
                "soc_max": 0.9,
                "soc_init": 0.8,
                "soc_terminal": 0.25,
                "eta_charge": 0.94,
                "eta_discharge": 0.94,
                "degradation_eur_per_kwh": 0.01,
                "enforce_terminal_soc": True,
            },
        ],
    }
    lp = _solve_centralized_highs_lp(pl)
    assert lp["status"] == 0

    comp = calculate_admm_lec_coordination(pl)
    coord = comp["coordinated"]
    assert coord["status"] == "optimal"
    assert coord["feasible"] is True
    assert abs(coord["buildings"][0]["soc_fraction"][-1] - 0.75) < 1e-6
    assert abs(coord["buildings"][1]["soc_fraction"][-1] - 0.25) < 1e-6
    rel_gap = abs(coord["community"]["total_cost_eur"] - lp["fun"]) / max(
        1.0, abs(lp["fun"])
    )
    assert rel_gap < 1e-4

    # Uncoordinated baseline also respects explicit soc_terminal
    assert abs(comp["uncoordinated"]["buildings"][0]["soc_fraction"][-1] - 0.75) < 1e-6
    assert abs(comp["uncoordinated"]["buildings"][1]["soc_fraction"][-1] - 0.25) < 1e-6

    # Unreachable soc_terminal (needs +16 kWh in 1h with max charge 2 kW * 0.95 = 1.9 kWh)
    unreach_pl: dict[str, Any] = {
        "dt_hours": 1.0,
        "feeder_import_limit_kw": 20.0,
        "feeder_export_limit_kw": 20.0,
        "import_price_eur_per_kwh": [0.20],
        "export_price_eur_per_kwh": [0.05],
        "buildings": [
            {
                "building_id": "too_far",
                "demand_kw": [2.0],
                "pv_kw": [0.0],
                "bess": {
                    "capacity_kwh": 20.0,
                    "max_charge_kw": 2.0,
                    "max_discharge_kw": 2.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.1,
                    "soc_terminal": 0.9,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "enforce_terminal_soc": True,
                },
            }
        ],
    }
    unreach = solve_admm_lec_coordination(unreach_pl)
    assert unreach["status"] == "infeasible"
    assert unreach["feasible"] is False
    assert unreach["converged"] is False
    # Exact physical conservation preserved: reaches max physically possible SoC (2.0 + 1.9 = 3.9 kWh)
    assert abs(unreach["buildings"][0]["soc_kwh"][-1] - 3.9) < 1e-9
    assert unreach["conservation"]["soc_conservation_max_error_kwh"] < 1e-10
    assert unreach["conservation"]["building_kirchhoff_max_error_kw"] < 1e-10
    assert unreach["conservation"]["global_energy_balance_error_kwh"] < 1e-10


def test_rolling_lookahead_enforces_original_soc_init_and_handles_unreachable_final_window() -> (
    None
):
    """Verify rolling lookahead returns to original soc_init (not drifted window start) and detects unreachable final windows."""
    # Case 1 (Reachable): High price in window 0 drains BESS away from soc_init=0.6;
    # final window must return to original soc_init=0.6 (and explicit soc_terminal).
    horizon = 48
    prices_imp = [0.40] * 24 + [0.10] * 12 + [0.35] * 12
    prices_exp = [0.05] * horizon
    pl_reach: dict[str, Any] = {
        "dt_hours": 1.0,
        "window_steps": 24,
        "lookahead_steps": 6,
        "feeder_import_limit_kw": 20.0,
        "feeder_export_limit_kw": 20.0,
        "import_price_eur_per_kwh": prices_imp,
        "export_price_eur_per_kwh": prices_exp,
        "buildings": [
            {
                "building_id": "cyclic_b",
                "demand_kw": [4.0] * horizon,
                "pv_kw": [0.0] * horizon,
                "bess": {
                    "capacity_kwh": 20.0,
                    "max_charge_kw": 4.0,
                    "max_discharge_kw": 4.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.6,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.01,
                    "enforce_terminal_soc": True,
                },
            },
            {
                "building_id": "custom_term_b",
                "demand_kw": [3.0] * horizon,
                "pv_kw": [0.0] * horizon,
                "bess": {
                    "capacity_kwh": 16.0,
                    "max_charge_kw": 4.0,
                    "max_discharge_kw": 4.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.7,
                    "soc_terminal": 0.35,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.01,
                    "enforce_terminal_soc": True,
                },
            },
        ],
    }
    res_reach = solve_rolling_admm_lec(pl_reach)
    assert res_reach["status"] == "optimal"
    assert res_reach["all_windows_converged"] is True
    assert res_reach["all_windows_feasible"] is True
    # Confirm SoC actually drifted significantly during window 0 before returning!
    b0_soc = res_reach["buildings"][0]["soc_fraction"]
    assert abs(b0_soc[24] - 0.6) > 0.2
    assert abs(b0_soc[-1] - 0.6) < 1e-6
    assert abs(res_reach["buildings"][1]["soc_fraction"][-1] - 0.35) < 1e-6
    assert res_reach["conservation"]["soc_conservation_max_error_kwh"] < 1e-10
    assert res_reach["conservation"]["global_energy_balance_error_kwh"] < 1e-9

    # Case 2 (Unreachable final window): Window 0 [0..24] (solve_end=25 < 26) drains
    # BESS from soc_init=0.8 (32 kWh) down to soc_min=0.1 (4 kWh). Final 2-step window
    # [24..26] can charge at most 2 * 2.0 * 0.95 = 3.8 kWh (< 28 kWh needed).
    horizon_short = 26
    pl_unreach: dict[str, Any] = {
        "dt_hours": 1.0,
        "window_steps": 24,
        "lookahead_steps": 1,
        "feeder_import_limit_kw": 30.0,
        "feeder_export_limit_kw": 30.0,
        "import_price_eur_per_kwh": [0.40] * 24 + [0.10, 0.10],
        "export_price_eur_per_kwh": [0.05] * horizon_short,
        "buildings": [
            {
                "building_id": "stranded_b",
                "demand_kw": [4.0] * horizon_short,
                "pv_kw": [0.0] * horizon_short,
                "bess": {
                    "capacity_kwh": 40.0,
                    "max_charge_kw": 2.0,
                    "max_discharge_kw": 4.0,
                    "soc_min": 0.1,
                    "soc_max": 0.9,
                    "soc_init": 0.8,
                    "eta_charge": 0.95,
                    "eta_discharge": 0.95,
                    "degradation_eur_per_kwh": 0.0,
                    "enforce_terminal_soc": True,
                },
            }
        ],
    }
    res_unreach = solve_rolling_admm_lec(pl_unreach)
    assert res_unreach["windows"][0]["status"] == "optimal"
    assert res_unreach["windows"][1]["status"] == "infeasible"
    assert res_unreach["status"] == "infeasible"
    assert res_unreach["all_windows_feasible"] is False
    assert res_unreach["all_windows_converged"] is False
    # Exact physical conservation still holds across the full stitched horizon
    assert res_unreach["conservation"]["soc_conservation_max_error_kwh"] < 1e-10
    assert res_unreach["conservation"]["building_kirchhoff_max_error_kw"] < 1e-10
    assert res_unreach["conservation"]["global_energy_balance_error_kwh"] < 1e-9
    # Battery charges at full 2.0 kW during steps 24 and 25 trying to recover toward 0.8
    assert abs(res_unreach["buildings"][0]["charge_kw"][24] - 2.0) < 1e-6
    assert abs(res_unreach["buildings"][0]["charge_kw"][25] - 2.0) < 1e-6


# ---------------------------------------------------------------------------
# 8. Caller Immutability & Exhaustive Input Validation
# ---------------------------------------------------------------------------


def test_caller_payload_immutability() -> None:
    """Verify none of the three public functions mutate the caller payload."""
    pl = _make_sample_payload(m_buildings=2, horizon=12)
    snapshot = copy.deepcopy(pl)

    solve_admm_lec_coordination(pl)
    assert pl == snapshot

    calculate_admm_lec_coordination(pl)
    assert pl == snapshot

    pl_roll = {**copy.deepcopy(pl), "window_steps": 6}
    snapshot_roll = copy.deepcopy(pl_roll)
    solve_rolling_admm_lec(pl_roll)
    assert pl_roll == snapshot_roll


@pytest.mark.parametrize(
    "bad_patch",
    [
        {"dt_hours": 0.0},
        {"dt_hours": -1.0},
        {"dt_hours": math.nan},
        {"dt_hours": math.inf},
        {"dt_hours": True},
        {"feeder_import_limit_kw": -0.1},
        {"feeder_import_limit_kw": math.nan},
        {"feeder_import_limit_kw": False},
        {"feeder_export_limit_kw": -1.0},
        {"import_price_eur_per_kwh": []},
        {"import_price_eur_per_kwh": "bad"},
        {"import_price_eur_per_kwh": [0.1, math.nan, 0.2, 0.2]},
        {"import_price_eur_per_kwh": [0.1, math.inf, 0.2, 0.2]},
        {"import_price_eur_per_kwh": [0.1, True, 0.2, 0.2]},
        {"export_price_eur_per_kwh": [0.1, 0.1]},
        {"export_price_eur_per_kwh": [0.5, 0.5, 0.5, 0.5]},
        {"p2p_sharing_fee_eur_per_kwh": -0.01},
        {"p2p_sharing_fee_eur_per_kwh": 0.50},
        {"peak_demand_charge_eur_per_kw": -0.1},
        {"overload_penalty_eur_per_kwh": 0.0},
        {"overload_penalty_eur_per_kwh": -1.0},
        {"buildings": []},
        {"buildings": "not_a_list"},
        {"buildings": ["not_a_dict"]},
        {"rho": 0.0},
        {"rho": -0.1},
        {"adaptive_rho": 1},
        {"over_relaxation": 0.0},
        {"over_relaxation": 2.0},
        {"mu_balance": 1.0},
        {"tau_incr": 1.0},
        {"tau_decr": 0.5},
        {"max_iter": 0},
        {"max_iter": True},
        {"abs_tol": 0.0},
        {"rel_tol": -1e-5},
        {"feeder_tol_kw": 0.0},
        {"initial_dual_u": [0.0, 0.0]},
        {"initial_z_bar": [0.0, 0.0]},
    ],
)
def test_payload_level_validation_errors(bad_patch: dict[str, Any]) -> None:
    """Reject NaN, Inf, bool, negative, and mismatched payload fields."""
    base = _make_sample_payload(m_buildings=2, horizon=4)
    base.update(bad_patch)
    with pytest.raises(ValueError):
        solve_admm_lec_coordination(base)


def test_missing_required_fields_and_non_mapping_payload() -> None:
    """Reject non-mapping payload and missing required keys."""
    with pytest.raises(ValueError):
        solve_admm_lec_coordination("bad")  # type: ignore[arg-type]

    base = _make_sample_payload(m_buildings=1, horizon=4)
    for req_key in ("import_price_eur_per_kwh", "feeder_import_limit_kw"):
        missing = copy.deepcopy(base)
        del missing[req_key]
        with pytest.raises(ValueError):
            solve_admm_lec_coordination(missing)

    missing_demand = copy.deepcopy(base)
    del missing_demand["buildings"][0]["demand_kw"]
    with pytest.raises(ValueError):
        solve_admm_lec_coordination(missing_demand)


@pytest.mark.parametrize(
    "bad_building",
    [
        {"building_id": "", "demand_kw": [1.0] * 4},
        {"building_id": 123, "demand_kw": [1.0] * 4},
        {"demand_kw": [-1.0, 1.0, 1.0, 1.0]},
        {"demand_kw": [1.0, 1.0]},
        {"demand_kw": [1.0] * 4, "pv_kw": [-0.5, 0.0, 0.0, 0.0]},
        {"demand_kw": [1.0] * 4, "bess": "invalid"},
        {
            "demand_kw": [1.0] * 4,
            "bess": {"capacity_kwh": 10.0},
            "capacity_kwh": 10.0,
        },
        {"demand_kw": [1.0] * 4, "bess": {"capacity_kwh": -1.0}},
        {"demand_kw": [1.0] * 4, "bess": {"soc_min": 0.8, "soc_max": 0.2}},
        {"demand_kw": [1.0] * 4, "bess": {"soc_min": -0.1, "soc_max": 0.9}},
        {"demand_kw": [1.0] * 4, "bess": {"soc_min": 0.1, "soc_max": 1.1}},
        {
            "demand_kw": [1.0] * 4,
            "bess": {"soc_min": 0.2, "soc_max": 0.8, "soc_init": 0.9},
        },
        {
            "demand_kw": [1.0] * 4,
            "bess": {"soc_min": 0.2, "soc_max": 0.8, "soc_terminal": 0.9},
        },
        {
            "demand_kw": [1.0] * 4,
            "bess": {"soc_min": 0.2, "soc_max": 0.8, "soc_terminal": 0.1},
        },
        {
            "demand_kw": [1.0] * 4,
            "bess": {"soc_min": 0.2, "soc_max": 0.8, "soc_terminal": math.nan},
        },
        {
            "demand_kw": [1.0] * 4,
            "bess": {"soc_min": 0.2, "soc_max": 0.8, "soc_terminal": True},
        },
        {"demand_kw": [1.0] * 4, "bess": {"eta_charge": 0.0}},
        {"demand_kw": [1.0] * 4, "bess": {"eta_charge": 1.05}},
        {"demand_kw": [1.0] * 4, "bess": {"eta_discharge": 1.2}},
        {"demand_kw": [1.0] * 4, "bess": {"degradation_eur_per_kwh": -0.01}},
        {"demand_kw": [1.0] * 4, "bess": {"enforce_terminal_soc": 1}},
        {"demand_kw": [1.0] * 4, "allow_pv_curtailment": "yes"},
        {"demand_kw": [1.0] * 4, "pv_curtailment_cost_eur_per_kwh": -0.1},
        {"demand_kw": [1.0] * 4, "max_load_curtailment_kw": -1.0},
        {"demand_kw": [1.0] * 4, "max_load_curtailment_kw": [1.0, 1.0]},
        {"demand_kw": [1.0] * 4, "load_curtailment_cost_eur_per_kwh": -0.1},
    ],
)
def test_building_level_validation_errors(bad_building: dict[str, Any]) -> None:
    """Reject malformed building and BESS specifications."""
    base = _make_sample_payload(m_buildings=1, horizon=4)
    base["buildings"] = [bad_building]
    with pytest.raises(ValueError):
        solve_admm_lec_coordination(base)


def test_rolling_validation_errors() -> None:
    """Reject invalid rolling-window parameters."""
    base = _make_sample_payload(m_buildings=1, horizon=8)
    for bad in (
        {"window_steps": 0},
        {"window_steps": True},
        {"lookahead_steps": -1},
        {"warm_start_dual": "true"},
    ):
        pl = {**copy.deepcopy(base), **bad}
        with pytest.raises(ValueError):
            solve_rolling_admm_lec(pl)
