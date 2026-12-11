"""Comprehensive test suite for Flow-Based Market Coupling (FBMC) zonal clearing.

Covers:
- FBMC domain & EU CEP Art. 16(8) 70% minRAM validation and uplift
- Exact textbook analytical solutions, PTDF slack-bus shift invariance, and KKT identities
- Negative wholesale bids, negative RAM (feasible & infeasible), NP box bounds, degeneracy
- >= 100 randomized multi-zone (2-8 zones, 2-20 CNECs) cross-checks against SciPy HiGHS
- >= 200 fuzz & welfare-dominance trials (welfare_minram70 >= welfare_fbmc >= welfare_isolated)
- 8,760h annual multi-zone simulation (NL, BE, DE-LU, SE)
- AST stdlib-only & zero bare sum() guard, plus caller immutability
"""

from __future__ import annotations

import ast
import copy
import math
import random
import sys
from pathlib import Path
from typing import Any

import pytest
from scipy.optimize import linprog  # type: ignore[import-untyped]

from app.services.calculations import fbmc_zonal_coupling as fbmc_module
from app.services.calculations.fbmc_zonal_coupling import (
    _solve_bounded_lp,
    apply_minram_floor,
    clear_fbmc_market,
    clear_isolated_zones,
    simulate_fbmc_horizon,
    validate_fbmc_domain,
)

_MODULE_PATH = (
    Path(__file__).resolve().parents[3]
    / "app"
    / "services"
    / "calculations"
    / "fbmc_zonal_coupling.py"
)


# ---------------------------------------------------------------------------
# Independent SciPy HiGHS LP reference solver for cross-verification
# ---------------------------------------------------------------------------
def _solve_with_scipy_highs(market: dict[str, Any]) -> dict[str, Any]:
    """Independent LP formulation solved with scipy.optimize.linprog(method='highs')."""
    raw_zones = market["zones"]
    raw_np_bounds = market.get("np_bounds") or {}
    zone_ids: list[str] = []
    np_bounds_list: list[tuple[float | None, float | None]] = []

    for z in raw_zones:
        if isinstance(z, str):
            z_id = z
            ov = raw_np_bounds.get(z_id, {})
            np_bounds_list.append((ov.get("np_min_mw"), ov.get("np_max_mw")))
        else:
            z_id = z["zone_id"]
            ov = raw_np_bounds.get(z_id, {})
            z_min = ov["np_min_mw"] if "np_min_mw" in ov else z.get("np_min_mw")
            z_max = ov["np_max_mw"] if "np_max_mw" in ov else z.get("np_max_mw")
            np_bounds_list.append((z_min, z_max))
        zone_ids.append(z_id)

    num_zones = len(zone_ids)
    mtu_hours = float(market.get("mtu_hours", 1.0))
    minram_fraction = float(market.get("minram_fraction", 0.70))
    enforce_minram = bool(market.get("enforce_minram", False))

    zonal_bids = market["zonal_bids"]
    c_vec: list[float] = []
    bounds: list[tuple[float | None, float | None]] = []
    # Keep variable metadata: ("S", z_idx), ("D", z_idx), ("NP", z_idx)
    var_meta: list[tuple[str, int]] = []

    for z_idx, z_id in enumerate(zone_ids):
        for bid in zonal_bids.get(z_id, {}).get("supply", []):
            c_vec.append(float(bid["price_eur_mwh"]))
            bounds.append((0.0, float(bid["quantity_mw"])))
            var_meta.append(("S", z_idx))
        for bid in zonal_bids.get(z_id, {}).get("demand", []):
            c_vec.append(-float(bid["price_eur_mwh"]))
            bounds.append((0.0, float(bid["quantity_mw"])))
            var_meta.append(("D", z_idx))

    for z_idx in range(num_zones):
        c_vec.append(0.0)
        bounds.append(np_bounds_list[z_idx])
        var_meta.append(("NP", z_idx))

    n_vars = len(c_vec)
    # Equality constraints: Z zonal balance + 1 system balance
    a_eq = [[0.0] * n_vars for _ in range(num_zones + 1)]
    b_eq = [0.0] * (num_zones + 1)
    for j, (kind, z_idx) in enumerate(var_meta):
        if kind == "S":
            a_eq[z_idx][j] = 1.0
        elif kind == "D":
            a_eq[z_idx][j] = -1.0
        else:
            a_eq[z_idx][j] = -1.0
            a_eq[num_zones][j] = 1.0

    # Inequality constraints: active presolved CNECs
    a_ub: list[list[float]] = []
    b_ub: list[float] = []
    active_cnec_ids: list[str] = []
    for cnec in market.get("cnecs", []):
        if not cnec.get("presolved", True):
            continue
        if "f_max_mw" in cnec and cnec["f_max_mw"] is not None:
            f_max = float(cnec["f_max_mw"])
            raw_ram = math.fsum(
                [
                    f_max,
                    -float(cnec.get("f_ref_mw", 0.0)),
                    -float(cnec.get("frm_mw", 0.0)),
                    float(cnec.get("fav_mw", 0.0)),
                ]
            )
            ram = max(raw_ram, minram_fraction * f_max) if enforce_minram else raw_ram
        else:
            ram = float(cnec["ram_mw"])
        row = [0.0] * n_vars
        for j, (kind, z_idx) in enumerate(var_meta):
            if kind == "NP":
                row[j] = float(cnec["ptdf"].get(zone_ids[z_idx], 0.0))
        a_ub.append(row)
        b_ub.append(ram)
        active_cnec_ids.append(cnec["cnec_id"])

    res = linprog(
        c=c_vec,
        A_ub=a_ub if a_ub else None,
        b_ub=b_ub if b_ub else None,
        A_eq=a_eq,
        b_eq=b_eq,
        bounds=bounds,
        method="highs",
    )

    if not res.success:
        return {"status": "infeasible", "message": res.message}

    # In HiGHS minimization, eqlin.marginals[i] is d(obj)/d(b_eq[i]) = lambda_z
    zonal_prices = {
        zone_ids[z_idx]: float(res.eqlin.marginals[z_idx]) for z_idx in range(num_zones)
    }
    cnec_duals = {
        active_cnec_ids[c_idx]: max(0.0, -float(res.ineqlin.marginals[c_idx]))
        for c_idx in range(len(active_cnec_ids))
    }
    return {
        "status": "optimal",
        "social_welfare_eur": -float(res.fun) * mtu_hours,
        "zonal_prices_eur_mwh": zonal_prices,
        "cnec_duals_eur_mwh": cnec_duals,
    }


def _generate_random_market(
    rng: random.Random,
    *,
    min_zones: int = 2,
    max_zones: int = 8,
    min_cnecs: int = 2,
    max_cnecs: int = 20,
    allow_negative_ram: bool = True,
    allow_np_bounds: bool = True,
    allow_degenerate: bool = True,
) -> dict[str, Any]:
    """Generate a randomized multi-zone FBMC test instance."""
    n_zones = rng.randint(min_zones, max_zones)
    zone_ids = [f"Z{i}" for i in range(n_zones)]

    zonal_bids: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for z_id in zone_ids:
        n_supply = rng.randint(2, 6)
        n_demand = rng.randint(2, 6)
        supply: list[dict[str, Any]] = []
        demand: list[dict[str, Any]] = []

        # Include negative prices down to -500 and scarcity bids up to 4000 EUR/MWh
        for s_i in range(n_supply):
            if s_i == 0 and rng.random() < 0.35:
                price = round(rng.uniform(-500.0, 5.0), 2)
            elif allow_degenerate and s_i > 0 and rng.random() < 0.2:
                price = supply[-1]["price_eur_mwh"]
            else:
                price = round(rng.uniform(5.0, 220.0), 2)
            qty = round(rng.uniform(10.0, 120.0), 2)
            supply.append({"price_eur_mwh": price, "quantity_mw": qty})

        for d_i in range(n_demand):
            if d_i == 0 and rng.random() < 0.20:
                price = round(rng.uniform(400.0, 4000.0), 2)
                qty = round(rng.uniform(5.0, 40.0), 2)
            elif d_i == n_demand - 1 and rng.random() < 0.15:
                price = round(rng.uniform(-100.0, 40.0), 2)
                qty = round(rng.uniform(10.0, 100.0), 2)
            elif allow_degenerate and d_i > 0 and rng.random() < 0.2:
                price = demand[-1]["price_eur_mwh"]
                qty = round(rng.uniform(10.0, 100.0), 2)
            else:
                price = round(rng.uniform(20.0, 240.0), 2)
                qty = round(rng.uniform(10.0, 120.0), 2)
            demand.append({"price_eur_mwh": price, "quantity_mw": qty})

        zonal_bids[z_id] = {"supply": supply, "demand": demand}

    n_cnecs = rng.randint(min_cnecs, max_cnecs)
    cnecs: list[dict[str, Any]] = []
    for c_i in range(n_cnecs):
        if allow_degenerate and c_i > 0 and rng.random() < 0.12:
            # Duplicate PTDF row (degenerate binding CNEC candidate)
            ptdf = dict(cnecs[-1]["ptdf"])
        else:
            ptdf = {z_id: round(rng.uniform(-0.8, 0.8), 4) for z_id in zone_ids}

        f_max = round(rng.uniform(60.0, 450.0), 2)
        frm = round(rng.uniform(0.0, 0.15 * f_max), 2)
        if allow_negative_ram and rng.random() < 0.08:
            f_ref = round(rng.uniform(0.95 * f_max, 1.20 * f_max), 2)
        else:
            f_ref = round(rng.uniform(-0.10 * f_max, 0.65 * f_max), 2)
        fav = round(rng.uniform(-0.05 * f_max, 0.15 * f_max), 2)
        if not allow_negative_ram:
            raw_ram = math.fsum([f_max, -f_ref, -frm, fav])
            if raw_ram < 0.0:
                fav = round(fav - raw_ram + 10.0, 2)

        presolved = rng.random() > 0.10
        cnecs.append(
            {
                "cnec_id": f"CNEC_{c_i}",
                "ptdf": ptdf,
                "f_max_mw": f_max,
                "f_ref_mw": f_ref,
                "frm_mw": frm,
                "fav_mw": fav,
                "presolved": presolved,
            }
        )

    np_bounds: dict[str, dict[str, float | None]] = {}
    if allow_np_bounds and rng.random() < 0.4:
        for z_id in zone_ids:
            if rng.random() < 0.5:
                lo = round(rng.uniform(-400.0, -10.0), 2)
                hi = round(rng.uniform(10.0, 400.0), 2)
                np_bounds[z_id] = {"np_min_mw": lo, "np_max_mw": hi}

    return {
        "zones": zone_ids,
        "cnecs": cnecs,
        "zonal_bids": zonal_bids,
        "np_bounds": np_bounds if np_bounds else None,
        "mtu_hours": 1.0,
    }


def _assert_kkt_and_identities(
    market: dict[str, Any],
    res: dict[str, Any],
    tol: float = 1e-8,
) -> None:
    """Assert primal feasibility, KKT bid optimality, price-spread, and rent identities."""
    assert res["status"] == "optimal"
    assert res["net_position_balance_residual_mw"] < tol
    assert res["congestion_rent_identity_residual_eur"] < tol
    assert res["max_price_spread_identity_residual_eur_mwh"] < tol
    assert res["solver_diagnostics"]["primal_residual"] < tol
    assert res["solver_diagnostics"]["dual_residual"] < tol
    assert res["solver_diagnostics"]["strong_duality_gap_eur"] < tol

    # Welfare decomposition: SW == CS + PS + CR
    reconstructed_sw = math.fsum(
        [
            res["consumer_surplus_eur"],
            res["producer_surplus_eur"],
            res["congestion_rent_eur"],
        ]
    )
    assert abs(res["social_welfare_eur"] - reconstructed_sw) < tol

    # Zonal balance & KKT on every bid
    for z_id, z_res in res["zonal_results"].items():
        lam = z_res["clearing_price_eur_mwh"]
        bal = math.fsum(
            [
                z_res["total_supply_cleared_mw"],
                -z_res["total_demand_cleared_mw"],
                -z_res["net_position_mw"],
            ]
        )
        assert abs(bal) < tol

        for b in z_res.get("supply_dispatch", []):
            if b["offered_mw"] <= 0.0:
                continue
            if b["cleared_mw"] > 1e-7:
                assert b["price_eur_mwh"] <= lam + 1e-7
            if b["cleared_mw"] < b["offered_mw"] - 1e-7:
                assert b["price_eur_mwh"] >= lam - 1e-7

        for b in z_res.get("demand_dispatch", []):
            if b["offered_mw"] <= 0.0:
                continue
            if b["cleared_mw"] > 1e-7:
                assert b["price_eur_mwh"] >= lam - 1e-7
            if b["cleared_mw"] < b["offered_mw"] - 1e-7:
                assert b["price_eur_mwh"] <= lam + 1e-7

    # CNEC feasibility and complementary slackness
    for c_res in res["cnec_results"].values():
        if c_res["presolved"]:
            assert c_res["slack_mw"] >= -tol
            assert c_res["shadow_price_eur_mwh"] >= -tol
            assert abs(c_res["shadow_price_eur_mwh"] * c_res["slack_mw"]) < 1e-6


# ---------------------------------------------------------------------------
# 1. Domain & EU CEP Art. 16(8) 70% minRAM Validation Tests
# ---------------------------------------------------------------------------
class TestDomainAndMinramValidation:
    def test_core_ccr_domain_ram_and_minram_compliance(self) -> None:
        domain: dict[str, Any] = {
            "zones": ["NL", "BE", "DE-LU", "FR", "SE"],
            "cnecs": [
                {
                    "cnec_id": "NL_DE_380kV",
                    "ptdf": {
                        "NL": 0.45,
                        "BE": 0.15,
                        "DE-LU": -0.40,
                        "FR": 0.0,
                        "SE": 0.0,
                    },
                    "f_max_mw": 1000.0,
                    "f_ref_mw": 200.0,
                    "frm_mw": 80.0,
                    "fav_mw": 30.0,
                    # RAM = 1000 - 200 - 80 + 30 = 750 (75% -> compliant)
                },
                {
                    "cnec_id": "BE_FR_380kV",
                    "ptdf": {
                        "NL": 0.10,
                        "BE": 0.50,
                        "DE-LU": 0.0,
                        "FR": -0.60,
                        "SE": 0.0,
                    },
                    "f_max_mw": 800.0,
                    "f_ref_mw": 350.0,
                    "frm_mw": 50.0,
                    "fav_mw": 0.0,
                    # RAM = 800 - 350 - 50 + 0 = 400 (50% < 70% -> shortfall = 160 MW)
                },
                {
                    "cnec_id": "DE_SE_HVDC",
                    "ptdf": {"DE-LU": 0.5, "SE": -0.5},
                    "f_max_mw": 600.0,
                    "f_ref_mw": 120.0,
                    "frm_mw": 60.0,
                    "fav_mw": 0.0,
                    # RAM = 420 == exactly 70% of 600 -> compliant
                },
                {
                    "cnec_id": "NON_PRESOLVED_LINE",
                    "ptdf": {"NL": 0.2, "BE": -0.2},
                    "f_max_mw": 500.0,
                    "f_ref_mw": 50.0,
                    "frm_mw": 25.0,
                    "fav_mw": 0.0,
                    "presolved": False,
                },
            ],
        }

        val = validate_fbmc_domain(domain)
        assert val["valid"] is True
        assert val["zones"] == ["NL", "BE", "DE-LU", "FR", "SE"]
        assert val["zone_count"] == 5
        assert val["presolved_cnec_count"] == 3

        summary = val["minram_summary"]
        assert summary["checked_cnecs"] == 4
        assert summary["compliant_cnecs"] == 3
        assert summary["non_compliant_cnecs"] == 1
        assert summary["non_compliant_cnec_ids"] == ["BE_FR_380kV"]
        assert summary["all_compliant"] is False
        assert summary["compliance_rate_pct"] == pytest.approx(75.0)
        assert summary["min_ram_ratio"] == pytest.approx(0.50)
        assert summary["total_minram_uplift_mw"] == pytest.approx(160.0)

        be_fr = summary["cnecs"]["BE_FR_380kV"]
        assert be_fr["raw_ram_mw"] == pytest.approx(400.0)
        assert be_fr["minram_floor_mw"] == pytest.approx(560.0)
        assert be_fr["ram_with_minram_mw"] == pytest.approx(560.0)
        assert be_fr["minram_uplift_mw"] == pytest.approx(160.0)
        assert be_fr["minram_compliant"] is False

        de_se = summary["cnecs"]["DE_SE_HVDC"]
        assert de_se["minram_ratio"] == pytest.approx(0.70)
        assert de_se["minram_compliant"] is True
        assert de_se["minram_uplift_mw"] == pytest.approx(0.0)

        # Apply minRAM uplift without mutating original domain
        orig_snapshot = copy.deepcopy(domain)
        uplifted = apply_minram_floor(domain)
        assert domain == orig_snapshot
        val_up = validate_fbmc_domain(uplifted)
        assert val_up["minram_summary"]["all_compliant"] is True
        assert val_up["minram_summary"]["total_minram_uplift_mw"] == pytest.approx(0.0)
        assert val_up["minram_summary"]["cnecs"]["BE_FR_380kV"][
            "raw_ram_mw"
        ] == pytest.approx(560.0)
        # Already compliant CNEC stays at 750 MW (never shrunk!)
        assert val_up["minram_summary"]["cnecs"]["NL_DE_380kV"][
            "raw_ram_mw"
        ] == pytest.approx(750.0)

    def test_explicit_ram_without_fmax_and_matching_ram(self) -> None:
        domain: dict[str, Any] = {
            "zones": [{"zone_id": "NL", "np_min_mw": -500.0, "np_max_mw": 500.0}, "BE"],
            "cnecs": [
                {
                    "cnec_id": "DIRECT_RAM",
                    "ptdf": {"NL": 0.5, "BE": -0.5},
                    "ram_mw": 300.0,
                },
                {
                    "cnec_id": "MATCHED_RAM",
                    "ptdf": {"NL": -0.5, "BE": 0.5},
                    "f_max_mw": 500.0,
                    "f_ref_mw": 100.0,
                    "frm_mw": 50.0,
                    "fav_mw": 25.0,
                    "ram_mw": 375.0,
                },
            ],
            "zonal_bids": {
                "NL": {
                    "supply": [
                        {"bid_id": "S1", "price_eur_mwh": -500.0, "quantity_mw": 100.0}
                    ],
                    "demand": [],
                },
                "BE": {
                    "supply": [],
                    "demand": [
                        {"bid_id": "D1", "price_eur_mwh": 4000.0, "quantity_mw": 100.0}
                    ],
                },
            },
        }
        val = validate_fbmc_domain(domain)
        assert val["minram_summary"]["checked_cnecs"] == 1
        assert val["minram_summary"]["cnecs"]["DIRECT_RAM"]["minram_compliant"] is None
        uplifted = apply_minram_floor(domain, minram_fraction=0.80)
        assert uplifted["cnecs"][0]["ram_mw"] == pytest.approx(300.0)
        assert uplifted["cnecs"][1]["ram_mw"] == pytest.approx(400.0)
        assert "zonal_bids" in uplifted

    @pytest.mark.parametrize(
        ("bad_payload", "match"),
        [
            ("not_a_dict", "must be a dict"),
            ({"zones": []}, "non-empty list"),
            ({"zones": ["NL", "NL"]}, "Duplicate zone_id"),
            ({"zones": [123]}, "string or dict"),
            ({"zones": ["NL"], "np_bounds": "bad"}, "np_bounds must be a dict"),
            ({"zones": ["NL"], "np_bounds": {"NL": "bad"}}, "must be a dict"),
            ({"zones": ["NL"], "np_bounds": {"XX": {}}}, "unknown zone_id"),
            (
                {"zones": [{"zone_id": "NL", "np_min_mw": 100.0, "np_max_mw": 50.0}]},
                "np_min_mw",
            ),
            ({"zones": ["NL"], "mtu_hours": 0.0}, "mtu_hours must be > 0"),
            ({"zones": ["NL"], "mtu_hours": True}, "finite number"),
            ({"zones": ["NL"], "mtu_hours": float("nan")}, "must be finite"),
            (
                {
                    "zones": ["NL"],
                    "price_floor_eur_mwh": 100.0,
                    "price_cap_eur_mwh": 50.0,
                },
                "price_floor_eur_mwh",
            ),
            ({"zones": ["NL"], "minram_fraction": 1.5}, "minram_fraction"),
            (
                {"zones": ["NL"], "enforce_minram": "yes"},
                "enforce_minram must be a bool",
            ),
            ({"zones": ["NL"], "cnecs": "bad"}, "cnecs must be a list"),
            ({"zones": ["NL"], "cnecs": ["bad"]}, "must be a dict"),
            (
                {
                    "zones": ["NL"],
                    "cnecs": [
                        {"cnec_id": "C1", "ptdf": {"NL": 0.5}, "ram_mw": 10.0},
                        {"cnec_id": "C1", "ptdf": {"NL": 0.5}, "ram_mw": 10.0},
                    ],
                },
                "Duplicate cnec_id",
            ),
            (
                {
                    "zones": ["NL"],
                    "cnecs": [{"cnec_id": "C1", "ptdf": "bad", "ram_mw": 10.0}],
                },
                "ptdf must be a dict",
            ),
            (
                {
                    "zones": ["NL"],
                    "cnecs": [{"cnec_id": "C1", "ptdf": {"XX": 0.5}, "ram_mw": 10.0}],
                },
                "unknown zone",
            ),
            (
                {
                    "zones": ["NL"],
                    "cnecs": [
                        {"cnec_id": "C1", "ptdf": {}, "ram_mw": 10.0, "presolved": 1}
                    ],
                },
                "presolved must be a bool",
            ),
            (
                {
                    "zones": ["NL"],
                    "cnecs": [{"cnec_id": "C1", "ptdf": {}, "f_max_mw": 0.0}],
                },
                "f_max_mw must be > 0",
            ),
            (
                {
                    "zones": ["NL"],
                    "cnecs": [
                        {"cnec_id": "C1", "ptdf": {}, "f_max_mw": 100.0, "frm_mw": -1.0}
                    ],
                },
                "frm_mw must be >= 0",
            ),
            (
                {"zones": ["NL"], "cnecs": [{"cnec_id": "C1", "ptdf": {}}]},
                "must provide f_max_mw or explicit ram_mw",
            ),
            (
                {
                    "zones": ["NL"],
                    "cnecs": [
                        {
                            "cnec_id": "C1",
                            "ptdf": {},
                            "f_max_mw": 100.0,
                            "f_ref_mw": 10.0,
                            "ram_mw": 50.0,
                        }
                    ],
                },
                "does not match",
            ),
            (
                {"zones": ["NL"], "zonal_bids": "bad"},
                "zonal_bids must be a dict",
            ),
            (
                {"zones": ["NL"], "zonal_bids": {"XX": {}}},
                "unknown zone_id",
            ),
            (
                {"zones": ["NL"], "zonal_bids": {"NL": "bad"}},
                "must be a dict",
            ),
            (
                {"zones": ["NL"], "zonal_bids": {"NL": {"supply": "bad"}}},
                "supply must be a list",
            ),
            (
                {"zones": ["NL"], "zonal_bids": {"NL": {"demand": "bad"}}},
                "demand must be a list",
            ),
            (
                {"zones": ["NL"], "zonal_bids": {"NL": {"supply": ["bad"]}}},
                "must be a dict",
            ),
            (
                {"zones": ["NL"], "zonal_bids": {"NL": {"demand": ["bad"]}}},
                "must be a dict",
            ),
            (
                {
                    "zones": ["NL"],
                    "zonal_bids": {
                        "NL": {
                            "supply": [{"price_eur_mwh": -501.0, "quantity_mw": 10.0}]
                        }
                    },
                },
                "outside allowed range",
            ),
            (
                {
                    "zones": ["NL"],
                    "zonal_bids": {
                        "NL": {
                            "demand": [{"price_eur_mwh": 4001.0, "quantity_mw": 10.0}]
                        }
                    },
                },
                "outside allowed range",
            ),
            (
                {
                    "zones": ["NL"],
                    "zonal_bids": {
                        "NL": {"supply": [{"price_eur_mwh": 10.0, "quantity_mw": -5.0}]}
                    },
                },
                "quantity must be >= 0",
            ),
            (
                {
                    "zones": ["NL"],
                    "zonal_bids": {
                        "NL": {"demand": [{"price_eur_mwh": 10.0, "quantity_mw": -5.0}]}
                    },
                },
                "quantity must be >= 0",
            ),
            (
                {
                    "zones": ["NL"],
                    "zonal_bids": {
                        "NL": {
                            "supply": [
                                {
                                    "bid_id": "  ",
                                    "price_eur_mwh": 10.0,
                                    "quantity_mw": 5.0,
                                }
                            ]
                        }
                    },
                },
                "non-empty string",
            ),
        ],
    )
    def test_validation_rejects_invalid_inputs(
        self, bad_payload: Any, match: str
    ) -> None:
        with pytest.raises(ValueError, match=match):
            validate_fbmc_domain(bad_payload)

    def test_apply_minram_floor_invalid_inputs(self) -> None:
        with pytest.raises(ValueError, match="domain must be a dict"):
            apply_minram_floor("not_a_dict")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="minram_fraction"):
            apply_minram_floor({"zones": ["NL"], "cnecs": []}, minram_fraction=-0.1)


# ---------------------------------------------------------------------------
# 2. Analytical Textbook Clearing, Economic Identities & Edge Cases
# ---------------------------------------------------------------------------
class TestAnalyticalFbmcClearing:
    def test_two_zone_congested_exact_prices_duals_and_rent(self) -> None:
        """Hand-derived 2-zone FBMC with binding CNEC:
        Zone A: cheap supply 300 MW @ 20 EUR/MWh; demand 100 MW @ 100 EUR/MWh.
        Zone B: pricey supply 300 MW @ 80 EUR/MWh; demand 250 MW @ 120 EUR/MWh.
        CNEC A->B: PTDF_A = +0.5, PTDF_B = -0.5, F_max = 200, F_ref = 100 -> RAM = 100 MW.
        Flow = 0.5 * NP_A - 0.5 * NP_B = NP_A <= 100 MW => NP_A = +100, NP_B = -100.
        Zone A dispatches 200 MW @ 20 (marginal -> lambda_A = 20).
        Zone B dispatches 150 MW @ 80 (marginal -> lambda_B = 80).
        Spread: lambda_B - lambda_A = 60 = mu * (0.5 - (-0.5)) = mu => mu = 60 EUR/MWh.
        Congestion rent: -20*(100) - 80*(-100) = 6000 EUR == mu * RAM = 60 * 100 = 6000 EUR.
        Welfare: A demand 100*100 - A supply 200*20 + B demand 250*120 - B supply 150*80
                 = 10000 - 4000 + 30000 - 12000 = 24000 EUR.
        Isolated welfare: A: 100*(100-20)=8000, B: 250*(120-80)=10000 => 18000 EUR.
        Welfare gain = 6000 EUR.
        With 70% minRAM: RAM_min = 0.70 * 200 = 140 MW => NP_A = 140, welfare = 26400 EUR (+2400 EUR!).
        """
        market: dict[str, Any] = {
            "zones": ["NL", "BE"],
            "cnecs": [
                {
                    "cnec_id": "NL_BE_IC",
                    "ptdf": {"NL": 0.5, "BE": -0.5},
                    "f_max_mw": 200.0,
                    "f_ref_mw": 100.0,
                    "frm_mw": 0.0,
                    "fav_mw": 0.0,
                }
            ],
            "zonal_bids": {
                "NL": {
                    "supply": [{"price_eur_mwh": 20.0, "quantity_mw": 300.0}],
                    "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 100.0}],
                },
                "BE": {
                    "supply": [{"price_eur_mwh": 80.0, "quantity_mw": 300.0}],
                    "demand": [{"price_eur_mwh": 120.0, "quantity_mw": 250.0}],
                },
            },
        }

        iso = clear_isolated_zones(market)
        assert iso["social_welfare_eur"] == pytest.approx(18000.0, abs=1e-9)
        assert iso["zonal_prices_eur_mwh"]["NL"] == pytest.approx(20.0, abs=1e-9)
        assert iso["zonal_prices_eur_mwh"]["BE"] == pytest.approx(80.0, abs=1e-9)
        assert iso["price_converged"] is False

        res = clear_fbmc_market(market)
        _assert_kkt_and_identities(market, res)
        assert res["social_welfare_eur"] == pytest.approx(24000.0, abs=1e-9)
        assert res["zonal_prices_eur_mwh"]["NL"] == pytest.approx(20.0, abs=1e-9)
        assert res["zonal_prices_eur_mwh"]["BE"] == pytest.approx(80.0, abs=1e-9)
        assert res["net_positions_mw"]["NL"] == pytest.approx(100.0, abs=1e-9)
        assert res["net_positions_mw"]["BE"] == pytest.approx(-100.0, abs=1e-9)
        assert res["cnec_results"]["NL_BE_IC"]["shadow_price_eur_mwh"] == pytest.approx(
            60.0, abs=1e-9
        )
        assert res["cnec_results"]["NL_BE_IC"]["is_binding"] is True
        assert res["cnec_results"]["NL_BE_IC"]["is_price_setting"] is True
        assert res["binding_cnecs"] == ["NL_BE_IC"]
        assert res["congestion_rent_eur"] == pytest.approx(6000.0, abs=1e-9)
        assert res["cnec_congestion_rent_total_eur"] == pytest.approx(6000.0, abs=1e-9)

        # 70% minRAM enforcement unlocks +2400 EUR welfare
        res_minram = clear_fbmc_market({**market, "enforce_minram": True})
        _assert_kkt_and_identities({**market, "enforce_minram": True}, res_minram)
        assert res_minram["social_welfare_eur"] == pytest.approx(26400.0, abs=1e-9)
        assert res_minram["net_positions_mw"]["NL"] == pytest.approx(140.0, abs=1e-9)
        assert res_minram["congestion_rent_eur"] == pytest.approx(8400.0, abs=1e-9)

        # Quarter-hour MTU scaling (mtu_hours = 0.25)
        res_qh = clear_fbmc_market({**market, "mtu_hours": 0.25})
        _assert_kkt_and_identities({**market, "mtu_hours": 0.25}, res_qh)
        assert res_qh["social_welfare_eur"] == pytest.approx(6000.0, abs=1e-9)
        assert res_qh["congestion_rent_eur"] == pytest.approx(1500.0, abs=1e-9)
        assert res_qh["zonal_prices_eur_mwh"]["NL"] == pytest.approx(20.0, abs=1e-9)
        assert res_qh["zonal_prices_eur_mwh"]["BE"] == pytest.approx(80.0, abs=1e-9)

    def test_ptdf_slack_bus_shift_invariance(self) -> None:
        """Adding any constant per CNEC across all zones leaves FBMC solution invariant."""
        base_market: dict[str, Any] = {
            "zones": ["NL", "BE", "DE-LU"],
            "cnecs": [
                {
                    "cnec_id": "L1",
                    "ptdf": {"NL": 0.4, "BE": 0.1, "DE-LU": -0.5},
                    "f_max_mw": 400.0,
                    "f_ref_mw": 250.0,
                },
                {
                    "cnec_id": "L2",
                    "ptdf": {"NL": -0.2, "BE": 0.6, "DE-LU": -0.4},
                    "f_max_mw": 300.0,
                    "f_ref_mw": 180.0,
                },
            ],
            "zonal_bids": {
                "NL": {
                    "supply": [{"price_eur_mwh": 15.0, "quantity_mw": 500.0}],
                    "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 150.0}],
                },
                "BE": {
                    "supply": [{"price_eur_mwh": 45.0, "quantity_mw": 400.0}],
                    "demand": [{"price_eur_mwh": 110.0, "quantity_mw": 200.0}],
                },
                "DE-LU": {
                    "supply": [{"price_eur_mwh": 90.0, "quantity_mw": 500.0}],
                    "demand": [{"price_eur_mwh": 130.0, "quantity_mw": 450.0}],
                },
            },
        }
        shifted_market = copy.deepcopy(base_market)
        for z_id in shifted_market["zones"]:
            shifted_market["cnecs"][0]["ptdf"][z_id] += 0.37
            shifted_market["cnecs"][1]["ptdf"][z_id] -= 0.81

        r1 = clear_fbmc_market(base_market)
        r2 = clear_fbmc_market(shifted_market)
        _assert_kkt_and_identities(base_market, r1)
        _assert_kkt_and_identities(shifted_market, r2)

        assert r1["social_welfare_eur"] == pytest.approx(
            r2["social_welfare_eur"], abs=1e-9
        )
        assert r1["congestion_rent_eur"] == pytest.approx(
            r2["congestion_rent_eur"], abs=1e-9
        )
        for z_id in base_market["zones"]:
            assert r1["zonal_prices_eur_mwh"][z_id] == pytest.approx(
                r2["zonal_prices_eur_mwh"][z_id], abs=1e-9
            )
            assert r1["net_positions_mw"][z_id] == pytest.approx(
                r2["net_positions_mw"][z_id], abs=1e-9
            )
        for c_id in ("L1", "L2"):
            assert r1["cnec_results"][c_id]["shadow_price_eur_mwh"] == pytest.approx(
                r2["cnec_results"][c_id]["shadow_price_eur_mwh"], abs=1e-9
            )

    def test_negative_wholesale_bids_and_negative_clearing_price(self) -> None:
        market: dict[str, Any] = {
            "zones": ["DE-LU", "NL"],
            "cnecs": [
                {
                    "cnec_id": "DE_NL",
                    "ptdf": {"DE-LU": 0.5, "NL": -0.5},
                    "f_max_mw": 100.0,
                    "f_ref_mw": 50.0,
                }
            ],
            "zonal_bids": {
                "DE-LU": {
                    "supply": [
                        {"price_eur_mwh": -500.0, "quantity_mw": 200.0},
                        {"price_eur_mwh": -50.0, "quantity_mw": 200.0},
                    ],
                    "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 150.0}],
                },
                "NL": {
                    "supply": [{"price_eur_mwh": 60.0, "quantity_mw": 300.0}],
                    "demand": [{"price_eur_mwh": 120.0, "quantity_mw": 200.0}],
                },
            },
        }
        res = clear_fbmc_market(market)
        _assert_kkt_and_identities(market, res)
        assert res["zonal_prices_eur_mwh"]["DE-LU"] < 0.0
        assert res["zonal_prices_eur_mwh"]["NL"] == pytest.approx(60.0, abs=1e-9)
        highs = _solve_with_scipy_highs(market)
        assert res["social_welfare_eur"] == pytest.approx(
            highs["social_welfare_eur"], abs=1e-9
        )

    def test_negative_ram_feasible_countertrading_and_infeasible_detection(
        self,
    ) -> None:
        # Case A: negative RAM (-50 MW) IS feasible if NL imports 50 MW from BE
        feasible_neg_ram: dict[str, Any] = {
            "zones": ["NL", "BE"],
            "cnecs": [
                {
                    "cnec_id": "LOOP_CONGESTED",
                    "ptdf": {"NL": 0.5, "BE": -0.5},
                    "f_max_mw": 200.0,
                    "f_ref_mw": 250.0,  # RAM = -50 MW
                }
            ],
            "zonal_bids": {
                "NL": {
                    "supply": [{"price_eur_mwh": 20.0, "quantity_mw": 300.0}],
                    "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 200.0}],
                },
                "BE": {
                    "supply": [{"price_eur_mwh": 60.0, "quantity_mw": 300.0}],
                    "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 100.0}],
                },
            },
        }
        res_ok = clear_fbmc_market(feasible_neg_ram)
        _assert_kkt_and_identities(feasible_neg_ram, res_ok)
        assert res_ok["net_positions_mw"]["NL"] == pytest.approx(-50.0, abs=1e-9)
        assert res_ok["cnec_results"]["LOOP_CONGESTED"]["ram_mw"] == pytest.approx(
            -50.0
        )
        assert res_ok["cnec_results"]["LOOP_CONGESTED"]["utilization_ratio"] is None
        highs_ok = _solve_with_scipy_highs(feasible_neg_ram)
        assert res_ok["social_welfare_eur"] == pytest.approx(
            highs_ok["social_welfare_eur"], abs=1e-9
        )

        # Case B: opposing negative RAM CNECs -> strictly infeasible until 70% minRAM applied
        infeasible_neg_ram = copy.deepcopy(feasible_neg_ram)
        infeasible_neg_ram["cnecs"].append(
            {
                "cnec_id": "OPPOSITE_CONGESTED",
                "ptdf": {"NL": -0.5, "BE": 0.5},
                "f_max_mw": 200.0,
                "f_ref_mw": 240.0,  # RAM = -40 MW -> requires NP_NL >= +40 AND NP_NL <= -50!
            }
        )
        res_inf = clear_fbmc_market(infeasible_neg_ram)
        assert res_inf["status"] == "infeasible"
        assert res_inf["infeasible_reason"] is not None
        highs_inf = _solve_with_scipy_highs(infeasible_neg_ram)
        assert highs_inf["status"] == "infeasible"

        # 70% minRAM floor lifts both RAMs to +140 MW -> feasible!
        res_unlocked = clear_fbmc_market({**infeasible_neg_ram, "enforce_minram": True})
        _assert_kkt_and_identities(
            {**infeasible_neg_ram, "enforce_minram": True}, res_unlocked
        )
        assert res_unlocked["status"] == "optimal"

    def test_fixed_and_bounded_net_positions_and_redundant_rows(self) -> None:
        # Fixed NP_A = 0, NP_B = 0 exercises redundant system balance row drop
        market: dict[str, Any] = {
            "zones": [
                {"zone_id": "A", "np_min_mw": 0.0, "np_max_mw": 0.0},
                {"zone_id": "B", "np_min_mw": 0.0, "np_max_mw": 0.0},
            ],
            "cnecs": [],
            "zonal_bids": {
                "A": {
                    "supply": [{"price_eur_mwh": 25.0, "quantity_mw": 200.0}],
                    "demand": [{"price_eur_mwh": 90.0, "quantity_mw": 100.0}],
                },
                "B": {
                    "supply": [{"price_eur_mwh": 75.0, "quantity_mw": 200.0}],
                    "demand": [{"price_eur_mwh": 110.0, "quantity_mw": 100.0}],
                },
            },
        }
        res = clear_fbmc_market(market)
        _assert_kkt_and_identities(market, res)
        iso = clear_isolated_zones(market)
        assert res["social_welfare_eur"] == pytest.approx(
            iso["social_welfare_eur"], abs=1e-9
        )
        assert res["zonal_prices_eur_mwh"]["A"] == pytest.approx(25.0, abs=1e-9)
        assert res["zonal_prices_eur_mwh"]["B"] == pytest.approx(75.0, abs=1e-9)

        # Binding NP box bound [-40, 40] with unconstrained CNECs
        bounded_market = copy.deepcopy(market)
        bounded_market["zones"] = [
            {"zone_id": "A", "np_min_mw": -40.0, "np_max_mw": 40.0},
            {"zone_id": "B", "np_min_mw": -100.0, "np_max_mw": 100.0},
        ]
        res_b = clear_fbmc_market(bounded_market)
        _assert_kkt_and_identities(bounded_market, res_b)
        assert res_b["net_positions_mw"]["A"] == pytest.approx(40.0, abs=1e-9)
        assert res_b["zonal_results"]["A"][
            "np_bound_max_dual_eur_mwh"
        ] == pytest.approx(50.0, abs=1e-9)
        assert res_b["np_bound_congestion_rent_eur"] == pytest.approx(2000.0, abs=1e-9)
        assert res_b["congestion_rent_eur"] == pytest.approx(2000.0, abs=1e-9)

        # All-fixed empty-bids degenerate trivial case
        trivial: dict[str, Any] = {
            "zones": [{"zone_id": "SOLO", "np_min_mw": 0.0, "np_max_mw": 0.0}],
            "cnecs": [],
            "zonal_bids": {"SOLO": {"supply": [], "demand": []}},
        }
        res_triv = clear_fbmc_market(trivial)
        assert res_triv["status"] == "optimal"
        assert res_triv["social_welfare_eur"] == pytest.approx(0.0, abs=1e-12)

    def test_unreachable_and_inverted_np_box_bounds_return_infeasible(self) -> None:
        """Regression test for NP box bounds exceeding physical supply/demand limits."""
        base_bids: dict[str, Any] = {
            "NL": {
                "supply": [{"price_eur_mwh": 20.0, "quantity_mw": 100.0}],
                "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 100.0}],
            },
            "BE": {
                "supply": [{"price_eur_mwh": 50.0, "quantity_mw": 100.0}],
                "demand": [{"price_eur_mwh": 120.0, "quantity_mw": 100.0}],
            },
        }
        # Exact verifier reproducer: np_min_mw=1000, np_max_mw=1200 with 100 MW supply (phys_max=200)
        high_bounds_market: dict[str, Any] = {
            "zones": [
                {"zone_id": "NL", "np_min_mw": 1000.0, "np_max_mw": 1200.0},
                {"zone_id": "BE", "np_min_mw": -1500.0, "np_max_mw": 1500.0},
            ],
            "cnecs": [],
            "zonal_bids": base_bids,
        }
        res_high = clear_fbmc_market(high_bounds_market)
        highs_high = _solve_with_scipy_highs(high_bounds_market)
        assert res_high["status"] == "infeasible"
        assert highs_high["status"] == "infeasible"
        assert res_high["infeasible_reason"] is not None

        # Symmetric case: np_max_mw=-1000 below phys_min=-200
        low_bounds_market: dict[str, Any] = {
            "zones": [
                {"zone_id": "NL", "np_min_mw": -1200.0, "np_max_mw": -1000.0},
                {"zone_id": "BE", "np_min_mw": -1500.0, "np_max_mw": 1500.0},
            ],
            "cnecs": [],
            "zonal_bids": base_bids,
        }
        res_low = clear_fbmc_market(low_bounds_market)
        highs_low = _solve_with_scipy_highs(low_bounds_market)
        assert res_low["status"] == "infeasible"
        assert highs_low["status"] == "infeasible"

        # Intermediate unreachable bound: max_supply=100 < np_min=150 < phys_max=200
        mid_bounds_market: dict[str, Any] = {
            "zones": [
                {"zone_id": "NL", "np_min_mw": 150.0, "np_max_mw": 180.0},
                {"zone_id": "BE"},
            ],
            "cnecs": [],
            "zonal_bids": base_bids,
        }
        res_mid = clear_fbmc_market(mid_bounds_market)
        highs_mid = _solve_with_scipy_highs(mid_bounds_market)
        assert res_mid["status"] == "infeasible"
        assert highs_mid["status"] == "infeasible"

        # Hard LP solver invariant: _solve_bounded_lp rejects lower > upper directly
        lp_inv = _solve_bounded_lp(
            m_orig=1,
            costs=[1.0],
            col_nz_orig=[[(0, 1.0)]],
            rhs_orig=[0.0],
            lower=[10.0],
            upper_orig=[5.0],
            initial_slack_rows={},
        )
        assert lp_inv.status == "infeasible"
        assert lp_inv.infeasible_reason is not None
        assert "Inverted variable bounds" in lp_inv.infeasible_reason

    def test_degenerate_bids_and_duplicate_cnecs_bland_anti_cycling(self) -> None:
        """Highly degenerate problem with duplicate bids & duplicate zero-RAM CNECs."""
        market: dict[str, Any] = {
            "zones": ["NL", "BE", "DE-LU", "FR"],
            "cnecs": [
                {
                    "cnec_id": f"DUP_{i}",
                    "ptdf": {"NL": 0.5, "BE": 0.25, "DE-LU": -0.25, "FR": -0.5},
                    "f_max_mw": 200.0,
                    "f_ref_mw": 200.0,  # RAM = 0.0 (highly degenerate!)
                }
                for i in range(6)
            ]
            + [
                {
                    "cnec_id": "NON_PRESOLVED_IGNORED",
                    "ptdf": {"NL": 1.0, "BE": -1.0},
                    "f_max_mw": 100.0,
                    "f_ref_mw": 500.0,  # Negative RAM but presolved=False -> ignored
                    "presolved": False,
                }
            ],
            "zonal_bids": {
                z_id: {
                    "supply": [
                        {"price_eur_mwh": 40.0, "quantity_mw": 50.0},
                        {"price_eur_mwh": 40.0, "quantity_mw": 50.0},
                        {"price_eur_mwh": 40.0, "quantity_mw": 0.0},
                    ],
                    "demand": [
                        {"price_eur_mwh": 80.0, "quantity_mw": 50.0},
                        {"price_eur_mwh": 80.0, "quantity_mw": 50.0},
                        {"price_eur_mwh": 40.0, "quantity_mw": 50.0},
                    ],
                }
                for z_id in ("NL", "BE", "DE-LU", "FR")
            },
        }
        res = clear_fbmc_market(market)
        _assert_kkt_and_identities(market, res)
        highs = _solve_with_scipy_highs(market)
        assert res["social_welfare_eur"] == pytest.approx(
            highs["social_welfare_eur"], abs=1e-9
        )
        assert res["cnec_results"]["NON_PRESOLVED_IGNORED"]["is_binding"] is False
        assert (
            res["cnec_results"]["NON_PRESOLVED_IGNORED"]["shadow_price_eur_mwh"] == 0.0
        )

    def test_isolated_clearing_edge_cases(self) -> None:
        market: dict[str, Any] = {
            "zones": [
                "EMPTY",
                "NO_CROSS",
                "SUPPLY_ONLY",
                "DEMAND_ONLY",
                "VERTICAL_GAP",
            ],
            "cnecs": [],
            "zonal_bids": {
                "EMPTY": {"supply": [], "demand": []},
                "NO_CROSS": {
                    "supply": [{"price_eur_mwh": 80.0, "quantity_mw": 100.0}],
                    "demand": [{"price_eur_mwh": 40.0, "quantity_mw": 100.0}],
                },
                "SUPPLY_ONLY": {
                    "supply": [
                        {"price_eur_mwh": 30.0, "quantity_mw": 100.0},
                        {"price_eur_mwh": 20.0, "quantity_mw": 0.0},
                    ],
                    "demand": [],
                },
                "DEMAND_ONLY": {
                    "supply": [],
                    "demand": [
                        {"price_eur_mwh": 90.0, "quantity_mw": 100.0},
                        {"price_eur_mwh": 50.0, "quantity_mw": 0.0},
                    ],
                },
                "VERTICAL_GAP": {
                    "supply": [
                        {"price_eur_mwh": 30.0, "quantity_mw": 100.0},
                        {"price_eur_mwh": 60.0, "quantity_mw": 100.0},
                    ],
                    "demand": [
                        {"price_eur_mwh": 80.0, "quantity_mw": 100.0},
                        {"price_eur_mwh": 40.0, "quantity_mw": 100.0},
                    ],
                },
            },
        }
        iso = clear_isolated_zones(market)
        assert iso["zonal_prices_eur_mwh"]["EMPTY"] == 0.0
        assert iso["zonal_prices_eur_mwh"]["NO_CROSS"] == pytest.approx(60.0)
        assert iso["zonal_results"]["NO_CROSS"]["total_supply_cleared_mw"] == 0.0
        assert iso["zonal_prices_eur_mwh"]["SUPPLY_ONLY"] == pytest.approx(30.0)
        assert iso["zonal_prices_eur_mwh"]["DEMAND_ONLY"] == pytest.approx(90.0)
        assert iso["zonal_prices_eur_mwh"]["VERTICAL_GAP"] == pytest.approx(50.0)
        assert iso["zonal_results"]["VERTICAL_GAP"][
            "social_welfare_eur"
        ] == pytest.approx(5000.0)


# ---------------------------------------------------------------------------
# 3. >= 100 Randomized Multi-Zone Cross-Checks Against SciPy HiGHS
# ---------------------------------------------------------------------------
class TestScipyHighsCrossVerification:
    def test_150_randomized_multizone_cases_against_highs(self) -> None:
        rng = random.Random(353001)
        optimal_count = 0
        infeasible_count = 0
        non_degenerate_price_checked = 0

        for trial in range(150):
            # Include a few guaranteed-infeasible negative-RAM trials + broad random mix
            market = _generate_random_market(
                rng,
                min_zones=2,
                max_zones=8,
                min_cnecs=2,
                max_cnecs=20,
                allow_negative_ram=True,
                allow_np_bounds=(trial % 3 == 0),
                allow_degenerate=(trial % 4 == 0),
            )
            if trial in (15, 45, 75, 105):
                # Force opposing negative RAMs for explicit infeasibility cross-check
                market["cnecs"].append(
                    {
                        "cnec_id": "FORCE_INF_POS",
                        "ptdf": {"Z0": 1.0, "Z1": -1.0},
                        "f_max_mw": 100.0,
                        "f_ref_mw": 150.0,
                    }
                )
                market["cnecs"].append(
                    {
                        "cnec_id": "FORCE_INF_NEG",
                        "ptdf": {"Z0": -1.0, "Z1": 1.0},
                        "f_max_mw": 100.0,
                        "f_ref_mw": 150.0,
                    }
                )

            ours = clear_fbmc_market(market)
            highs = _solve_with_scipy_highs(market)

            assert ours["status"] == highs["status"], (
                f"Trial {trial}: status mismatch ours={ours['status']} highs={highs['status']}"
            )
            if ours["status"] == "infeasible":
                infeasible_count += 1
                continue

            optimal_count += 1
            _assert_kkt_and_identities(market, ours, tol=1e-8)

            # Exact welfare parity < 1e-9 EUR
            assert (
                abs(ours["social_welfare_eur"] - highs["social_welfare_eur"]) < 1e-9
            ), (
                f"Trial {trial}: welfare diff={abs(ours['social_welfare_eur'] - highs['social_welfare_eur'])}"
            )

            # Exact price-spread and congestion-rent identity parity < 1e-9
            assert ours["max_price_spread_identity_residual_eur_mwh"] < 1e-9
            assert ours["congestion_rent_identity_residual_eur"] < 1e-9

            # Every zone with a strictly interior (marginal) bid has a unique
            # KKT clearing price; when uncongested with any interior bid, ALL
            # zones share that unique clearing price. Verify < 1e-9 EUR/MWh vs HiGHS.
            interior_zones = {
                z_id
                for z_id, z_res in ours["zonal_results"].items()
                if any(
                    1e-6 < b["cleared_mw"] < b["offered_mw"] - 1e-6
                    for b in z_res["supply_dispatch"] + z_res["demand_dispatch"]
                )
            }
            if interior_zones and not ours["binding_cnecs"] and not market["np_bounds"]:
                zones_to_check = set(ours["zonal_prices_eur_mwh"].keys())
            else:
                zones_to_check = interior_zones

            for z_id in zones_to_check:
                non_degenerate_price_checked += 1
                our_price = ours["zonal_prices_eur_mwh"][z_id]
                highs_price = highs["zonal_prices_eur_mwh"][z_id]
                assert abs(our_price - highs_price) < 1e-9, (
                    f"Trial {trial} zone {z_id}: price ours={our_price} highs={highs_price}"
                )

        assert optimal_count >= 100
        assert infeasible_count >= 4
        assert non_degenerate_price_checked >= 150


# ---------------------------------------------------------------------------
# 4. >= 200 Fuzz & Welfare-Dominance Trials
# ---------------------------------------------------------------------------
class TestWelfareDominanceFuzz:
    def test_220_fuzz_welfare_dominance_trials(self) -> None:
        rng = random.Random(353200)
        strict_coupling_gains = 0
        strict_minram_gains = 0

        for trial in range(220):
            market = _generate_random_market(
                rng,
                min_zones=2,
                max_zones=6,
                min_cnecs=2,
                max_cnecs=12,
                allow_negative_ram=False,
                allow_np_bounds=(trial % 5 == 0),
                allow_degenerate=(trial % 4 == 0),
            )
            iso = clear_isolated_zones(market)
            fbmc = clear_fbmc_market(market)
            minram = clear_fbmc_market({**market, "enforce_minram": True})

            _assert_kkt_and_identities(market, fbmc, tol=1e-8)
            _assert_kkt_and_identities(
                {**market, "enforce_minram": True}, minram, tol=1e-8
            )

            w_iso = iso["social_welfare_eur"]
            w_fbmc = fbmc["social_welfare_eur"]
            w_minram = minram["social_welfare_eur"]

            assert w_fbmc + 1e-9 >= w_iso, (
                f"Trial {trial}: FBMC welfare {w_fbmc} < isolated {w_iso}"
            )
            assert w_minram + 1e-9 >= w_fbmc, (
                f"Trial {trial}: minRAM70 welfare {w_minram} < FBMC {w_fbmc}"
            )
            assert fbmc["congestion_rent_eur"] >= -1e-9
            assert minram["congestion_rent_eur"] >= -1e-9

            if w_fbmc - w_iso > 1e-4:
                strict_coupling_gains += 1
            if w_minram - w_fbmc > 1e-4:
                strict_minram_gains += 1

        assert strict_coupling_gains >= 150
        assert strict_minram_gains >= 20


# ---------------------------------------------------------------------------
# 5. Multi-Period Horizon & 8,760h Annual Multi-Zone Simulation (NL-BE-DE-SE)
# ---------------------------------------------------------------------------
class TestMultiPeriodAndAnnualSimulation:
    def test_horizon_validation_errors(self) -> None:
        with pytest.raises(ValueError, match="simulation_input must be a dict"):
            simulate_fbmc_horizon("bad")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="periods must be a non-empty list"):
            simulate_fbmc_horizon({"zones": ["NL"], "periods": []})
        with pytest.raises(ValueError, match="mtu_hours must be > 0"):
            simulate_fbmc_horizon({"zones": ["NL"], "periods": [{}], "mtu_hours": 0.0})
        with pytest.raises(ValueError, match="price_floor_eur_mwh"):
            simulate_fbmc_horizon(
                {
                    "zones": ["NL"],
                    "periods": [{}],
                    "price_floor_eur_mwh": 100.0,
                    "price_cap_eur_mwh": 10.0,
                }
            )
        with pytest.raises(ValueError, match="minram_fraction"):
            simulate_fbmc_horizon(
                {"zones": ["NL"], "periods": [{}], "minram_fraction": 2.0}
            )
        with pytest.raises(ValueError, match=r"periods\[0\] must be a dict"):
            simulate_fbmc_horizon({"zones": ["NL"], "periods": ["bad"]})
        with pytest.raises(ValueError, match=r"periods\[0\]\.mtu_hours must be > 0"):
            simulate_fbmc_horizon(
                {"zones": ["NL"], "periods": [{"mtu_hours": -1.0, "zonal_bids": {}}]}
            )

    def test_horizon_infeasible_period_unlocked_by_minram_and_overrides(self) -> None:
        sim_input: dict[str, Any] = {
            "zones": ["NL", "BE"],
            "periods": [
                {
                    "period_id": "H0_INFEASIBLE_RAW",
                    "mtu_hours": 0.5,
                    "np_bounds": {"NL": {"np_min_mw": -300.0, "np_max_mw": 300.0}},
                    "cnecs": [
                        {
                            "cnec_id": "L_POS",
                            "ptdf": {"NL": 0.5, "BE": -0.5},
                            "f_max_mw": 200.0,
                            "f_ref_mw": 240.0,
                        },
                        {
                            "cnec_id": "L_NEG",
                            "ptdf": {"NL": -0.5, "BE": 0.5},
                            "f_max_mw": 200.0,
                            "f_ref_mw": 240.0,
                        },
                    ],
                    "zonal_bids": {
                        "NL": {
                            "supply": [{"price_eur_mwh": 20.0, "quantity_mw": 200.0}],
                            "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 100.0}],
                        },
                        "BE": {
                            "supply": [{"price_eur_mwh": 80.0, "quantity_mw": 200.0}],
                            "demand": [{"price_eur_mwh": 120.0, "quantity_mw": 150.0}],
                        },
                    },
                },
                {
                    "period_id": "H1_NO_CNECS",
                    "zonal_bids": {
                        "NL": {
                            "supply": [{"price_eur_mwh": 30.0, "quantity_mw": 200.0}],
                            "demand": [{"price_eur_mwh": 90.0, "quantity_mw": 100.0}],
                        },
                        "BE": {
                            "supply": [{"price_eur_mwh": 70.0, "quantity_mw": 200.0}],
                            "demand": [{"price_eur_mwh": 110.0, "quantity_mw": 150.0}],
                        },
                    },
                },
            ],
        }
        out = simulate_fbmc_horizon(sim_input)
        assert out["period_count"] == 2
        assert out["total_mtu_hours"] == pytest.approx(1.5)
        assert out["feasible_fbmc_periods"] == 1
        assert out["infeasible_fbmc_periods"] == 1
        assert out["feasible_minram70_periods"] == 2
        assert out["baseline_deltas"]["minram70_unlocked_feasible_periods"] == 1
        assert len(out["periods"]) == 2

    def test_horizon_non_presolved_cnec_minram_snapshot_parity(self) -> None:
        """Non-presolved CNEC below 70% minRAM must reflect uplifted RAM in minram70."""
        period_cnecs = [
            {
                "cnec_id": "ACTIVE_COMPLIANT",
                "ptdf": {"NL": 0.5, "BE": -0.5},
                "f_max_mw": 200.0,
                "f_ref_mw": 40.0,  # RAM = 160 (80% >= 70%)
                "presolved": True,
            },
            {
                "cnec_id": "PASSIVE_LOW_RAM",
                "ptdf": {"NL": 0.4, "BE": -0.4},
                "f_max_mw": 200.0,
                "f_ref_mw": 140.0,  # RAM = 60 (30% < 70% -> minRAM floor = 140)
                "presolved": False,
            },
        ]
        period_bids = {
            "NL": {
                "supply": [{"price_eur_mwh": 20.0, "quantity_mw": 250.0}],
                "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 100.0}],
            },
            "BE": {
                "supply": [{"price_eur_mwh": 80.0, "quantity_mw": 200.0}],
                "demand": [{"price_eur_mwh": 120.0, "quantity_mw": 180.0}],
            },
        }
        sim_out = simulate_fbmc_horizon(
            {
                "zones": ["NL", "BE"],
                "cnecs": period_cnecs,
                "periods": [{"period_id": "H0", "zonal_bids": period_bids}],
            }
        )
        direct_minram = clear_fbmc_market(
            {
                "zones": ["NL", "BE"],
                "cnecs": period_cnecs,
                "zonal_bids": period_bids,
                "enforce_minram": True,
                "include_bid_dispatch": False,
            }
        )

        p0_fbmc_passive = sim_out["periods"][0]["fbmc"]["cnec_results"][
            "PASSIVE_LOW_RAM"
        ]
        p0_minram_passive = sim_out["periods"][0]["minram70"]["cnec_results"][
            "PASSIVE_LOW_RAM"
        ]
        direct_passive = direct_minram["cnec_results"]["PASSIVE_LOW_RAM"]

        assert p0_fbmc_passive["ram_mw"] == pytest.approx(60.0)
        assert p0_minram_passive["ram_mw"] == pytest.approx(140.0)
        assert p0_minram_passive["ram_mw"] == pytest.approx(direct_passive["ram_mw"])
        assert p0_minram_passive["slack_mw"] == pytest.approx(
            direct_passive["slack_mw"]
        )
        assert p0_minram_passive["utilization_ratio"] == pytest.approx(
            direct_passive["utilization_ratio"]
        )

    def test_8760h_annual_multizone_nl_be_de_se_simulation(self) -> None:
        """Full 8,760-hour Core+Nordic FBMC simulation with seasonal/diurnal variation."""
        zones = ["NL", "BE", "DE-LU", "SE"]
        base_cnecs_compliant = [
            {
                "cnec_id": "NL_DE_NORTH",
                "ptdf": {"NL": 0.42, "BE": 0.12, "DE-LU": -0.38, "SE": -0.16},
                "f_max_mw": 900.0,
                "f_ref_mw": 150.0,
                "frm_mw": 60.0,
                "fav_mw": 0.0,  # RAM = 690 (76.7% >= 70%)
            },
            {
                "cnec_id": "DE_NL_SOUTH",
                "ptdf": {"NL": -0.40, "BE": -0.10, "DE-LU": 0.45, "SE": 0.05},
                "f_max_mw": 800.0,
                "f_ref_mw": 140.0,
                "frm_mw": 50.0,
                "fav_mw": 0.0,  # RAM = 610 (76.25% >= 70%)
            },
            {
                "cnec_id": "BE_NL_380",
                "ptdf": {"NL": -0.35, "BE": 0.55, "DE-LU": -0.15, "SE": -0.05},
                "f_max_mw": 700.0,
                "f_ref_mw": 120.0,
                "frm_mw": 40.0,
                "fav_mw": 0.0,  # RAM = 540 (77.1% >= 70%)
            },
            {
                "cnec_id": "SE_DE_BALTIC",
                "ptdf": {"NL": -0.05, "BE": -0.05, "DE-LU": -0.40, "SE": 0.50},
                "f_max_mw": 600.0,
                "f_ref_mw": 100.0,
                "frm_mw": 30.0,
                "fav_mw": 0.0,  # RAM = 470 (78.3% >= 70%)
            },
        ]
        # High loop-flow hours where 2 CNECs drop below 70% minRAM
        loop_flow_cnecs = copy.deepcopy(base_cnecs_compliant)
        loop_flow_cnecs[0]["f_ref_mw"] = 540.0  # RAM = 300 (33.3% < 70%)
        loop_flow_cnecs[3]["f_ref_mw"] = 390.0  # RAM = 180 (30.0% < 70%)

        periods: list[dict[str, Any]] = []
        for h in range(8760):
            day_angle = 2.0 * math.pi * (h % 24) / 24.0
            season_angle = 2.0 * math.pi * h / 8760.0
            diurnal = 0.5 * (1.0 - math.cos(day_angle))
            seasonal = 0.5 * (1.0 + math.cos(season_angle))

            # Wind surge in DE-LU & SE creating negative/low prices in some hours
            wind_surge = 1.0 if (h % 29 == 0) else 0.0
            de_renew_price = -35.0 if wind_surge > 0.0 else 10.0
            se_hydro_price = 18.0 + 12.0 * seasonal
            nl_gas_price = 62.0 + 30.0 * diurnal + 15.0 * seasonal
            be_gas_price = 70.0 + 35.0 * diurnal + 10.0 * seasonal

            p_entry: dict[str, Any] = {
                "period_id": h,
                "zonal_bids": {
                    "NL": {
                        "supply": [
                            {
                                "price_eur_mwh": 15.0,
                                "quantity_mw": 200.0 + 120.0 * diurnal,
                            },
                            {"price_eur_mwh": nl_gas_price, "quantity_mw": 700.0},
                        ],
                        "demand": [
                            {
                                "price_eur_mwh": 350.0,
                                "quantity_mw": 550.0 + 280.0 * diurnal,
                            },
                            {"price_eur_mwh": 85.0, "quantity_mw": 180.0},
                        ],
                    },
                    "BE": {
                        "supply": [
                            {"price_eur_mwh": 25.0, "quantity_mw": 250.0},
                            {"price_eur_mwh": be_gas_price, "quantity_mw": 650.0},
                        ],
                        "demand": [
                            {
                                "price_eur_mwh": 320.0,
                                "quantity_mw": 500.0 + 220.0 * diurnal,
                            },
                            {"price_eur_mwh": 90.0, "quantity_mw": 150.0},
                        ],
                    },
                    "DE-LU": {
                        "supply": [
                            {
                                "price_eur_mwh": de_renew_price,
                                "quantity_mw": 450.0 + 350.0 * wind_surge,
                            },
                            {
                                "price_eur_mwh": 48.0 + 20.0 * diurnal,
                                "quantity_mw": 800.0,
                            },
                        ],
                        "demand": [
                            {
                                "price_eur_mwh": 300.0,
                                "quantity_mw": 650.0 + 250.0 * diurnal,
                            },
                            {"price_eur_mwh": 75.0, "quantity_mw": 200.0},
                        ],
                    },
                    "SE": {
                        "supply": [
                            {
                                "price_eur_mwh": se_hydro_price,
                                "quantity_mw": 750.0 + 150.0 * (1.0 - seasonal),
                            },
                            {"price_eur_mwh": 55.0, "quantity_mw": 300.0},
                        ],
                        "demand": [
                            {
                                "price_eur_mwh": 280.0,
                                "quantity_mw": 320.0 + 140.0 * seasonal,
                            },
                            {"price_eur_mwh": 60.0, "quantity_mw": 120.0},
                        ],
                    },
                },
            }
            # Every 4th hour experiences heavy loop flows violating 70% minRAM
            if h % 4 == 0:
                p_entry["cnecs"] = loop_flow_cnecs
            periods.append(p_entry)

        sim_result = simulate_fbmc_horizon(
            {
                "zones": zones,
                "cnecs": base_cnecs_compliant,
                "periods": periods,
                "include_period_details": False,
            }
        )

        assert sim_result["period_count"] == 8760
        assert sim_result["total_mtu_hours"] == pytest.approx(8760.0)
        assert sim_result["feasible_fbmc_periods"] == 8760
        assert sim_result["feasible_minram70_periods"] == 8760
        assert sim_result["infeasible_fbmc_periods"] == 0
        assert sim_result["periods"] == []

        iso_w = sim_result["isolated_kpis"]["total_welfare_eur"]
        fbmc_w = sim_result["fbmc_kpis"]["total_welfare_eur"]
        minram_w = sim_result["minram70_kpis"]["total_welfare_eur"]

        assert fbmc_w > iso_w
        assert minram_w > fbmc_w

        deltas = sim_result["baseline_deltas"]
        assert deltas["all_feasible_periods_fbmc_dominates_isolated"] is True
        assert deltas["all_feasible_periods_minram70_dominates_fbmc"] is True
        assert deltas["fbmc_vs_isolated_welfare_gain_eur"] == pytest.approx(
            fbmc_w - iso_w, rel=1e-9
        )
        assert deltas["minram70_vs_fbmc_welfare_gain_eur"] == pytest.approx(
            minram_w - fbmc_w, rel=1e-9
        )
        assert (
            sim_result["fbmc_kpis"]["price_convergence_rate_pct"]
            >= sim_result["isolated_kpis"]["price_convergence_rate_pct"]
        )
        assert sim_result["fbmc_kpis"]["total_congestion_rent_eur"] >= 0.0
        assert sim_result["fbmc_kpis"]["total_cross_zonal_exchange_mwh"] > 0.0

        # Annual net position balance sums to zero across zones
        net_exports = sim_result["fbmc_kpis"]["total_net_export_mwh_by_zone"]
        assert abs(math.fsum(net_exports.values())) < 1e-6

        # minRAM compliance: 25% of hours have 2 of 4 CNECs non-compliant -> 87.5% compliance
        comp = sim_result["minram_compliance"]
        assert comp["total_cnec_observations"] == 8760 * 4
        assert comp["non_compliant_cnec_observations"] == 2190 * 2
        assert comp["compliance_rate_pct"] == pytest.approx(87.5)
        assert comp["fully_compliant_periods"] == 6570
        assert comp["total_minram_uplift_mw_hours"] > 0.0


# ---------------------------------------------------------------------------
# 5b. Simplex iteration cap scales with problem size and is never silent
# ---------------------------------------------------------------------------
def _step_order_book(zones: list[str], steps: int) -> dict[str, Any]:
    """One-MW in-the-money supply/demand steps per zone plus one CNEC.

    Every step clears, so the bounded simplex needs at least one iteration per
    step (bound flip or basis entry): iterations grow with the book size.
    """
    bids = {
        z: {
            "supply": [
                {"price_eur_mwh": 10.0 + (i % 7) * 0.01 + z_idx, "quantity_mw": 1.0}
                for i in range(steps)
            ],
            "demand": [
                {"price_eur_mwh": 100.0 - (i % 7) * 0.01 - z_idx, "quantity_mw": 1.0}
                for i in range(steps)
            ],
        }
        for z_idx, z in enumerate(zones)
    }
    return {
        "zones": zones,
        "zonal_bids": bids,
        "cnecs": [
            {"cnec_id": "c", "ptdf": {zones[0]: 0.5, zones[1]: -0.5}, "ram_mw": 5.0}
        ],
    }


class TestSimplexIterationCap:
    def test_cap_scales_with_order_book_so_large_books_reach_optimum(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Floor lowered so the 160-step book needs more iterations than the
        # floor: only the size-scaled cap lets the solve reach the optimum.
        monkeypatch.setattr(fbmc_module, "_SIMPLEX_ITERATION_CAP_FLOOR", 50)
        market = _step_order_book(["A", "B", "C", "D"], 40)
        res = clear_fbmc_market(market)
        assert res["status"] == "optimal"
        assert res["solver_diagnostics"]["phase2_iterations"] > 50
        _assert_kkt_and_identities(market, res)
        highs = _solve_with_scipy_highs(market)
        assert res["social_welfare_eur"] == pytest.approx(
            highs["social_welfare_eur"], rel=1e-9
        )

    def test_cap_hit_reports_iteration_limit_not_optimal_or_infeasible(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(fbmc_module, "_SIMPLEX_ITERATION_CAP_FLOOR", 3)
        monkeypatch.setattr(fbmc_module, "_SIMPLEX_ITERATIONS_PER_DIMENSION", 0)
        # The market is feasible (HiGHS solves it), so "infeasible" would be a lie.
        market = _step_order_book(["A", "B", "C", "D"], 40)
        assert _solve_with_scipy_highs(market)["status"] == "optimal"
        res = clear_fbmc_market(market)
        assert res["status"] == "iteration_limit"
        assert "iteration cap" in res["infeasible_reason"]

    def test_horizon_counts_iteration_limit_apart_from_infeasible(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Fixed cap of 50: the tiny infeasible period's Phase I finishes well
        # within it, the 160-step book's Phase II cannot.
        monkeypatch.setattr(fbmc_module, "_SIMPLEX_ITERATION_CAP_FLOOR", 50)
        monkeypatch.setattr(fbmc_module, "_SIMPLEX_ITERATIONS_PER_DIMENSION", 0)
        infeasible_period: dict[str, Any] = {
            "period_id": "INFEASIBLE",
            "cnecs": [
                {
                    "cnec_id": "L_POS",
                    "ptdf": {"NL": 0.5, "BE": -0.5},
                    "f_max_mw": 200.0,
                    "f_ref_mw": 240.0,
                },
                {
                    "cnec_id": "L_NEG",
                    "ptdf": {"NL": -0.5, "BE": 0.5},
                    "f_max_mw": 200.0,
                    "f_ref_mw": 240.0,
                },
            ],
            "zonal_bids": {
                "NL": {
                    "supply": [{"price_eur_mwh": 20.0, "quantity_mw": 200.0}],
                    "demand": [{"price_eur_mwh": 100.0, "quantity_mw": 100.0}],
                },
                "BE": {
                    "supply": [{"price_eur_mwh": 80.0, "quantity_mw": 200.0}],
                    "demand": [{"price_eur_mwh": 120.0, "quantity_mw": 150.0}],
                },
            },
        }
        book = _step_order_book(["NL", "BE"], 40)
        capped_period = {
            "period_id": "CAPPED",
            "cnecs": book["cnecs"],
            "zonal_bids": book["zonal_bids"],
        }
        out = simulate_fbmc_horizon(
            {"zones": ["NL", "BE"], "periods": [infeasible_period, capped_period]}
        )
        assert out["feasible_fbmc_periods"] == 0
        assert out["infeasible_fbmc_periods"] == 1
        assert out["iteration_limit_fbmc_periods"] == 1
        assert out["fbmc_kpis"]["infeasible_periods"] == 1
        assert out["fbmc_kpis"]["iteration_limit_periods"] == 1
        # minRAM uplift makes INFEASIBLE solvable; CAPPED still hits the cap.
        assert out["feasible_minram70_periods"] == 1
        assert out["infeasible_minram70_periods"] == 0
        assert out["iteration_limit_minram70_periods"] == 1
        assert out["baseline_deltas"]["minram70_unlocked_feasible_periods"] == 1

    @pytest.mark.validation
    def test_two_zone_22k_step_book_reaches_highs_optimum(self) -> None:
        # Review repro: 2 x 11,000 one-MW steps crossed the old fixed
        # 20,000-iteration cap and returned "optimal" 9.1% below the optimum.
        n = 5500
        bids = {
            z: {
                "supply": [
                    {"price_eur_mwh": 10.0 + (i % 7) * 0.01, "quantity_mw": 1.0}
                    for i in range(n)
                ],
                "demand": [
                    {"price_eur_mwh": 100.0 - (i % 7) * 0.01, "quantity_mw": 1.0}
                    for i in range(n)
                ],
            }
            for z in ("Z0", "Z1")
        }
        market: dict[str, Any] = {
            "zones": ["Z0", "Z1"],
            "zonal_bids": bids,
            "cnecs": [
                {"cnec_id": "c", "ptdf": {"Z0": 0.5, "Z1": -0.5}, "ram_mw": 50.0}
            ],
        }
        res = clear_fbmc_market(market)
        assert res["status"] == "optimal"
        assert res["social_welfare_eur"] == pytest.approx(
            _solve_with_scipy_highs(market)["social_welfare_eur"], rel=1e-9
        )


# ---------------------------------------------------------------------------
# 6. AST Stdlib-Only, Zero Bare sum(), & Caller Immutability Guards
# ---------------------------------------------------------------------------
class TestPurityAndImmutability:
    def test_ast_stdlib_only_and_zero_bare_sum(self) -> None:
        source = _MODULE_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(_MODULE_PATH))

        imported_top_levels: set[str] = set()
        bare_sum_lines: list[int] = []
        forbidden_calls: list[str] = []

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported_top_levels.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported_top_levels.add(node.module.split(".")[0])
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    if node.func.id == "sum":
                        bare_sum_lines.append(node.lineno)
                    if node.func.id in {"open", "print", "exec", "eval"}:
                        forbidden_calls.append(f"{node.func.id}@{node.lineno}")

        non_stdlib = imported_top_levels - set(sys.stdlib_module_names)
        assert non_stdlib == set(), f"Non-stdlib imports found: {non_stdlib}"
        assert bare_sum_lines == [], f"Bare sum() found at lines: {bare_sum_lines}"
        assert forbidden_calls == [], f"Forbidden I/O calls found: {forbidden_calls}"

    def test_caller_immutability_across_all_public_functions(self) -> None:
        market: dict[str, Any] = {
            "zones": [
                {"zone_id": "NL", "np_min_mw": -300.0, "np_max_mw": 300.0},
                {"zone_id": "BE", "np_min_mw": -300.0, "np_max_mw": 300.0},
            ],
            "cnecs": [
                {
                    "cnec_id": "IC1",
                    "ptdf": {"NL": 0.5, "BE": -0.5},
                    "f_max_mw": 200.0,
                    "f_ref_mw": 100.0,
                    "frm_mw": 10.0,
                    "fav_mw": 0.0,
                }
            ],
            "zonal_bids": {
                "NL": {
                    "supply": [{"price_eur_mwh": 20.0, "quantity_mw": 200.0}],
                    "demand": [{"price_eur_mwh": 90.0, "quantity_mw": 100.0}],
                },
                "BE": {
                    "supply": [{"price_eur_mwh": 70.0, "quantity_mw": 200.0}],
                    "demand": [{"price_eur_mwh": 110.0, "quantity_mw": 150.0}],
                },
            },
        }
        snapshot = copy.deepcopy(market)
        validate_fbmc_domain(market)
        apply_minram_floor(market)
        clear_isolated_zones(market)
        clear_fbmc_market(market)
        assert market == snapshot

        sim_input: dict[str, Any] = {
            "zones": copy.deepcopy(market["zones"]),
            "cnecs": copy.deepcopy(market["cnecs"]),
            "periods": [
                {"period_id": 0, "zonal_bids": copy.deepcopy(market["zonal_bids"])}
            ],
        }
        sim_snapshot = copy.deepcopy(sim_input)
        simulate_fbmc_horizon(sim_input)
        assert sim_input == sim_snapshot
