"""Comprehensive unit, property, reference cross-check, and stress tests for
``app.services.calculations.hierarchical_forecast_reconciliation``.
"""

from __future__ import annotations

import ast
import copy
import inspect
import math
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray
from scipy import optimize, stats  # type: ignore[import-untyped]

from app.services.calculations import hierarchical_forecast_reconciliation as hfr
from app.services.calculations.hierarchical_forecast_reconciliation import (
    build_cross_sectional_summing_matrix,
    build_temporal_summing_matrix,
    compute_reconciliation_matrix,
    estimate_mint_shrinkage_covariance,
    evaluate_reconciliation_accuracy,
    project_non_negative_coherent,
    reconcile_hierarchical_forecasts,
)

FloatArray = NDArray[np.float64]


# ---------------------------------------------------------------------------
# Independent NumPy / SciPy reference implementations
# ---------------------------------------------------------------------------


def _ref_mint_shrink(
    residuals: FloatArray,
    *,
    center: bool = False,
) -> tuple[FloatArray, FloatArray, float, FloatArray]:
    """Independent NumPy reference for Schafer-Strimmer / MinT-Shrink."""
    t_obs, n_ser = residuals.shape
    if center:
        z = residuals - np.mean(residuals, axis=0, keepdims=True)
        sigma_hat = (z.T @ z) / float(t_obs - 1)
    else:
        z = residuals.copy()
        sigma_hat = (z.T @ z) / float(t_obs)

    variances = np.maximum(0.0, np.diag(sigma_hat))
    inv_std = np.where(
        variances > 0.0, 1.0 / np.sqrt(np.where(variances > 0.0, variances, 1.0)), 0.0
    )
    z_tilde = z * inv_std[np.newaxis, :]

    r_hat = np.eye(n_ser, dtype=np.float64)
    var_sum = 0.0
    sq_sum = 0.0
    var_scale = (
        float(t_obs) / float((t_obs - 1) ** 3)
        if center
        else 1.0 / float(t_obs * (t_obs - 1))
    )
    for i in range(n_ser):
        if variances[i] <= 0.0:
            continue
        for j in range(i + 1, n_ser):
            if variances[j] <= 0.0:
                continue
            w = z_tilde[:, i] * z_tilde[:, j]
            w_bar = float(np.mean(w))
            r_ij = (float(t_obs) / float(t_obs - 1)) * w_bar if center else w_bar
            r_ij = float(np.clip(r_ij, -1.0, 1.0))
            r_hat[i, j] = r_ij
            r_hat[j, i] = r_ij
            var_r_ij = var_scale * float(np.sum((w - w_bar) ** 2))
            var_sum += var_r_ij
            sq_sum += r_ij * r_ij

    lam = 1.0 if sq_sum <= 0.0 else float(np.clip(var_sum / sq_sum, 0.0, 1.0))
    w_shrink = (1.0 - lam) * sigma_hat + lam * np.diag(np.diag(sigma_hat))
    return sigma_hat, r_hat, lam, w_shrink


def _ref_wls_projection(s_mat: FloatArray, w_mat: FloatArray) -> FloatArray:
    """Independent NumPy reference for P = (S^T W^{-1} S)^{-1} S^T W^{-1}."""
    w_inv_s = np.linalg.solve(w_mat, s_mat)
    st_winv_s = s_mat.T @ w_inv_s
    p_mat: FloatArray = np.linalg.solve(st_winv_s, w_inv_s.T)
    return p_mat


def _ref_nnls_projection(
    s_mat: FloatArray,
    w_mat: FloatArray,
    y_hat: FloatArray,
) -> FloatArray:
    """Independent SciPy reference for min_{b >= 0} (S b - y_hat)^T W^{-1} (S b - y_hat)."""
    chol = np.linalg.cholesky(w_mat)
    a_mat = np.linalg.solve(chol, s_mat)
    d_vec = np.linalg.solve(chol, y_hat)
    b_star, _ = optimize.nnls(a_mat, d_vec)
    return np.asarray(b_star, dtype=np.float64)


def _make_random_hierarchy(
    rng: np.random.Generator,
    kind: str,
) -> dict[str, Any]:
    """Generate a random valid tree, grouped DAG, or temporal hierarchy."""
    if kind == "tree":
        n_buildings = int(rng.integers(2, 5))
        children: dict[str, list[str]] = {"substation": []}
        for b in range(n_buildings):
            b_name = f"bldg_{b}"
            children["substation"].append(b_name)
            n_assets = int(rng.integers(2, 5))
            if b == 0 and bool(rng.integers(0, 2)):
                # Add a 3rd intermediate sub-feeder level
                sub_name = f"feeder_{b}"
                children[b_name] = [sub_name, f"a_{b}_direct"]
                children[sub_name] = [f"a_{b}_{k}" for k in range(n_assets)]
            else:
                children[b_name] = [f"a_{b}_{k}" for k in range(n_assets)]
        return build_cross_sectional_summing_matrix({"children": children})

    if kind == "grouped":
        n_g1 = int(rng.integers(2, 4))
        n_g2 = int(rng.integers(2, 4))
        g1_map: dict[str, list[str]] = {f"zone_{i}": [] for i in range(n_g1)}
        g2_map: dict[str, list[str]] = {f"type_{j}": [] for j in range(n_g2)}
        for i in range(n_g1):
            for j in range(n_g2):
                leaf = f"z{i}_t{j}"
                g1_map[f"zone_{i}"].append(leaf)
                g2_map[f"type_{j}"].append(leaf)
        return build_cross_sectional_summing_matrix(
            {"groups": {"zone": g1_map, "asset_type": g2_map}}
        )

    # Temporal hierarchy
    choices: list[tuple[int, list[int]]] = [
        (8, [8, 4, 2, 1]),
        (12, [12, 6, 4, 3, 2, 1]),
        (16, [16, 4, 2, 1]),
        (24, [24, 6, 3, 1]),
    ]
    base_p, factors = choices[int(rng.integers(0, len(choices)))]
    return build_temporal_summing_matrix(
        {"base_periods": base_p, "aggregation_factors": factors}
    )


def _make_spd_covariance(rng: np.random.Generator, n: int) -> FloatArray:
    """Create a well-conditioned random SPD covariance matrix."""
    a = rng.normal(0.0, 1.0, size=(n, n))
    cov = (a @ a.T) / float(n) + np.diag(rng.uniform(0.3, 2.5, size=n))
    return 0.5 * (cov + cov.T)


# ---------------------------------------------------------------------------
# 1. AST purity, allowed imports, and zero bare sum() audit
# ---------------------------------------------------------------------------


def test_module_ast_purity_allowed_imports_and_no_bare_sum() -> None:
    module_path = Path(inspect.getfile(hfr))
    source = module_path.read_text(encoding="utf-8")
    tree = ast.parse(source)

    allowed_imports = {"__future__", "collections.abc", "dataclasses", "math", "typing"}
    found_imports: set[str] = set()
    bare_sum_lines: list[int] = []
    forbidden_calls: list[tuple[str, int]] = []
    banned_builtins = {"open", "eval", "exec", "compile", "print", "__import__"}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found_imports.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module is not None:
                found_imports.add(node.module)
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id == "sum":
                    bare_sum_lines.append(node.lineno)
                if node.func.id in banned_builtins:
                    forbidden_calls.append((node.func.id, node.lineno))

    assert found_imports <= allowed_imports, (
        f"Unexpected imports: {found_imports - allowed_imports}"
    )
    assert not bare_sum_lines, f"Bare sum() calls found at lines: {bare_sum_lines}"
    assert not forbidden_calls, f"Forbidden calls found: {forbidden_calls}"


# ---------------------------------------------------------------------------
# 2. Cross-sectional summing matrix tests (Trees & Grouped DAGs)
# ---------------------------------------------------------------------------


def test_cross_sectional_tree_children_and_edges_equivalence() -> None:
    children = {
        "substation": ["bldg_a", "bldg_b"],
        "bldg_a": ["pv_a", "load_a"],
        "bldg_b": ["ev_b", "hp_b", "load_b"],
    }
    res_children = build_cross_sectional_summing_matrix({"children": children})

    edges_tuples = [
        ("substation", "bldg_a"),
        ("substation", "bldg_b"),
        ("bldg_a", "pv_a"),
        ("bldg_a", "load_a"),
        ("bldg_b", "ev_b"),
        ("bldg_b", "hp_b"),
        ("bldg_b", "load_b"),
    ]
    res_edges = build_cross_sectional_summing_matrix({"edges": edges_tuples})
    edges_dicts = [{"parent": p, "child": c} for p, c in edges_tuples]
    res_edge_dicts = build_cross_sectional_summing_matrix({"edges": edges_dicts})

    assert res_children["summing_matrix"] == res_edges["summing_matrix"]
    assert res_children["summing_matrix"] == res_edge_dicts["summing_matrix"]
    assert res_children["n_total"] == 8
    assert res_children["n_aggregate"] == 3
    assert res_children["n_bottom"] == 5
    assert res_children["is_tree"] is True
    assert res_children["is_grouped_dag"] is False
    assert res_children["root_names"] == ["substation"]
    assert res_children["series_names"] == [
        "substation",
        "bldg_a",
        "bldg_b",
        "pv_a",
        "load_a",
        "ev_b",
        "hp_b",
        "load_b",
    ]
    expected_agg = [
        [1.0, 1.0, 1.0, 1.0, 1.0],
        [1.0, 1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 1.0, 1.0],
    ]
    assert res_children["aggregation_matrix"] == expected_agg
    assert res_children["levels"]["substation"] == 0
    assert res_children["levels"]["bldg_a"] == 1
    assert res_children["levels"]["pv_a"] == 2


def test_cross_sectional_grouped_dag_binary_summing_matrix() -> None:
    res = build_cross_sectional_summing_matrix(
        {
            "groups": {
                "building": {
                    "B1": ["B1_PV", "B1_Load"],
                    "B2": ["B2_PV", "B2_Load"],
                },
                "asset": {
                    "PV": ["B1_PV", "B2_PV"],
                    "Load": ["B1_Load", "B2_Load"],
                },
            },
            "include_total": True,
            "total_name": "LEC_Total",
            "bottom_nodes": ["B1_PV", "B1_Load", "B2_PV", "B2_Load"],
        }
    )
    assert res["n_total"] == 9
    assert res["n_aggregate"] == 5
    assert res["n_bottom"] == 4
    assert res["is_tree"] is False
    assert res["is_grouped_dag"] is True
    # Every entry in S must strictly be 0.0 or 1.0 (not 2.0 despite multiple DAG paths!)
    for row in res["summing_matrix"]:
        assert all(val in (0.0, 1.0) for val in row)
    idx = {name: i for i, name in enumerate(res["series_names"])}
    assert res["summing_matrix"][idx["LEC_Total"]] == [1.0, 1.0, 1.0, 1.0]
    assert res["summing_matrix"][idx["B1"]] == [1.0, 1.0, 0.0, 0.0]
    assert res["summing_matrix"][idx["PV"]] == [1.0, 0.0, 1.0, 0.0]
    assert res["summing_matrix"][idx["Load"]] == [0.0, 1.0, 0.0, 1.0]


def test_cross_sectional_single_node_and_unbalanced_tree() -> None:
    single = build_cross_sectional_summing_matrix({"nodes": ["meter_0"]})
    assert single["summing_matrix"] == [[1.0]]
    assert single["n_total"] == 1
    assert single["n_aggregate"] == 0
    assert single["n_bottom"] == 1

    # Grouped DAG without explicit total node (multi-root but weakly connected)
    no_tot = build_cross_sectional_summing_matrix(
        {
            "groups": {
                "building": {"B1": ["a", "b"], "B2": ["c", "d"]},
                "type": {"PV": ["a", "c"], "Load": ["b", "d"]},
            },
            "include_total": False,
        }
    )
    assert no_tot["n_total"] == 8
    assert len(no_tot["root_names"]) == 4
    assert no_tot["is_grouped_dag"] is True


@pytest.mark.parametrize(
    ("payload", "match"),
    [
        ({"children": {}}, "cannot be empty"),
        ({"edges": []}, "cannot be empty"),
        ({"groups": {}}, "cannot be empty"),
        ({"nodes": []}, "cannot be empty"),
        ({"nodes": ["a", "a"], "edges": []}, "Duplicate node"),
        ({"children": {"a": ["b"]}, "edges": [("a", "b")]}, "at most one"),
        ({"edges": [("a", "a")]}, "Self-loop"),
        ({"edges": [("a", "b"), ("a", "b")]}, "Duplicate edge"),
        ({"edges": [("a", "b"), ("b", "c"), ("c", "a")]}, "cycle"),
        ({"edges": [("root", "a"), ("a", "b"), ("b", "a")]}, "cycle"),
        ({"edges": [("a", "b"), ("c", "d")]}, "disconnected"),
        ({"nodes": ["a", "b", "orphan"], "edges": [("a", "b")]}, "disconnected"),
        ({"nodes": ["a", "b"], "edges": [("a", "c")]}, "undeclared node"),
        (
            {"edges": [("a", "b"), ("a", "c")], "bottom_nodes": ["b"]},
            "exact set of leaf",
        ),
        (
            {"edges": [("a", "b"), ("a", "c")], "bottom_nodes": ["b", "b"]},
            "Duplicate node",
        ),
        ({"edges": [("a", "b", "c")]}, "length 2"),
        ({"children": {"": ["b"]}}, "non-empty string"),
        ({"groups": {"g": {}}}, "cannot be empty"),
        ({"groups": {"g": {"total": ["a"]}}, "total_name": "total"}, "collides"),
        ({"groups": {"g": {"m": []}}}, "at least one bottom"),
        ({}, "Provide 'children', 'edges', or 'groups'"),
    ],
)
def test_cross_sectional_validation_errors(payload: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        build_cross_sectional_summing_matrix(payload)


# ---------------------------------------------------------------------------
# 3. Temporal summing matrix tests (THieF)
# ---------------------------------------------------------------------------


def test_temporal_15min_to_24h_factors_and_durations() -> None:
    res_factors = build_temporal_summing_matrix(
        {
            "base_periods": 96,
            "aggregation_factors": [1, 4, 16, 96],
            "level_names": {96: "24h", 16: "4h", 4: "1h", 1: "15m"},
            "strict_nesting": True,
        }
    )
    assert res_factors["n_bottom"] == 96
    assert res_factors["n_aggregate"] == 1 + 6 + 24
    assert res_factors["n_total"] == 127
    assert res_factors["aggregation_factors"] == [96, 16, 4, 1]
    assert res_factors["level_sizes"] == {96: 1, 16: 6, 4: 24, 1: 96}
    assert res_factors["series_names"][0] == "24h_0"
    assert res_factors["series_names"][1] == "4h_0"
    assert res_factors["series_names"][7] == "1h_0"
    assert res_factors["bottom_names"][0] == "15m_0"
    assert res_factors["bottom_names"][-1] == "15m_95"

    s_mat = np.asarray(res_factors["summing_matrix"], dtype=np.float64)
    assert s_mat.shape == (127, 96)
    assert np.all(s_mat[0, :] == 1.0)
    assert np.all(s_mat[1, :16] == 1.0) and np.all(s_mat[1, 16:] == 0.0)
    assert np.all(s_mat[7, :4] == 1.0) and np.all(s_mat[7, 4:] == 0.0)
    assert np.array_equal(s_mat[31:, :], np.eye(96))

    res_durations = build_temporal_summing_matrix(
        {"step_durations": [15, 60, 240, 1440]}
    )
    assert res_durations["summing_matrix"] == res_factors["summing_matrix"]
    assert res_durations["aggregation_factors"] == [96, 16, 4, 1]


def test_temporal_non_nested_thief_and_validation() -> None:
    res = build_temporal_summing_matrix(
        {"base_periods": 12, "aggregation_factors": [12, 6, 4, 3, 2, 1]}
    )
    assert res["n_total"] == 1 + 2 + 3 + 4 + 6 + 12
    assert res["n_bottom"] == 12

    with pytest.raises(ValueError, match="strict_nesting"):
        build_temporal_summing_matrix(
            {
                "base_periods": 12,
                "aggregation_factors": [12, 6, 4, 1],
                "strict_nesting": True,
            }
        )

    bad_temporal_payloads: list[dict[str, Any]] = [
        {},
        {
            "base_periods": 24,
            "aggregation_factors": [24, 4],
            "step_durations": [15, 60],
        },
        {"base_periods": 24, "aggregation_factors": []},
        {"base_periods": 24, "aggregation_factors": [24, 5, 1]},
        {"base_periods": 24, "aggregation_factors": [24, 4]},
        {"base_periods": 24, "aggregation_factors": [24, 4, 4, 1]},
        {"base_periods": True, "aggregation_factors": [1]},
        {"step_durations": []},
        {"step_durations": [15, 15, 60]},
        {"step_durations": [15, 40, 60]},
        {"step_durations": [15, 45, 60]},
        {"step_durations": [15, 60], "horizon_duration": 100},
    ]
    for bad_payload in bad_temporal_payloads:
        with pytest.raises(ValueError):
            build_temporal_summing_matrix(bad_payload)


# ---------------------------------------------------------------------------
# 4. Standard normal inverse CDF reference check
# ---------------------------------------------------------------------------


def test_norm_ppf_matches_scipy_across_full_range() -> None:
    probs = [
        1e-12,
        1e-8,
        1e-5,
        0.001,
        0.01,
        0.025,
        0.05,
        0.1,
        0.25,
        0.5,
        0.75,
        0.9,
        0.95,
        0.975,
        0.99,
        0.999,
        1.0 - 1e-5,
        1.0 - 1e-8,
        1.0 - 1e-12,
    ]
    for p in probs:
        got = hfr._norm_ppf(p)
        expected = float(stats.norm.ppf(p))
        assert abs(got - expected) < 1e-12, f"Mismatch at p={p}: {got} vs {expected}"
    assert abs(hfr._norm_ppf(0.05) + hfr._norm_ppf(0.95)) < 1e-14
    assert hfr._norm_ppf(0.25) == -hfr._norm_ppf(0.75)
    for bad in [0.0, 1.0, -0.1, 1.2, float("nan"), float("inf")]:
        with pytest.raises(ValueError):
            hfr._norm_ppf(bad)


def test_lu_solve_scaled_partial_pivoting_and_singular_detection() -> None:
    rng = np.random.default_rng(12345)
    # Non-symmetric matrix requiring pivoting (zero in top-left pivot position)
    a_mat = [
        [0.0, 2.0, -1.0, 3.0],
        [4.0, -2.0, 1.0, 0.5],
        [-3.0, 1.0, 5.0, -2.0],
        [1.0, 3.0, -2.0, 4.0],
    ]
    b_rhs = rng.normal(0.0, 5.0, size=(4, 3)).tolist()
    x_got = np.asarray(hfr._lu_solve_mat(a_mat, b_rhs), dtype=np.float64)
    x_ref = np.linalg.solve(np.asarray(a_mat), np.asarray(b_rhs))
    assert np.max(np.abs(x_got - x_ref)) < 1e-13

    # Zero row and linearly dependent singular matrix
    with pytest.raises(ValueError, match="zero row"):
        hfr._lu_solve_mat([[0.0, 0.0], [1.0, 2.0]], [[1.0], [2.0]])
    with pytest.raises(ValueError, match="singular"):
        hfr._lu_solve_mat([[1.0, 2.0], [2.0, 4.0]], [[1.0], [2.0]])


def test_lawson_hanson_inner_loop_variable_drop_matches_scipy() -> None:
    """Construct a strongly correlated QP where Lawson-Hanson must add then drop an index."""
    # Strong positive off-diagonals cause an initially positive entering variable to turn
    # negative once a larger gradient variable enters, exercising the inner step-back loop.
    h_mat = [
        [1.0, 0.92, 0.90, 0.2],
        [0.92, 1.0, 0.92, 0.2],
        [0.90, 0.92, 1.0, 0.2],
        [0.2, 0.2, 0.2, 1.0],
    ]
    c_vec = [0.95, 1.0, 0.98, -0.5]
    b_got, active_sz, kkt_v = hfr._lawson_hanson_qp(h_mat, c_vec)

    h_np = np.asarray(h_mat, dtype=np.float64)
    c_np = np.asarray(c_vec, dtype=np.float64)
    chol = np.linalg.cholesky(h_np)
    # 0.5 b^T H b - c^T b = 0.5 ||L^T b - L^{-1} c||^2 + const
    d_np = np.linalg.solve(chol, c_np)
    b_ref, _ = optimize.nnls(chol.T, d_np)

    assert np.max(np.abs(np.asarray(b_got) - b_ref)) < 1e-12
    assert kkt_v < 1e-12
    assert active_sz >= 1


# ---------------------------------------------------------------------------
# 5. Independent NumPy / SciPy reference cross-checks across 65 random hierarchies
# ---------------------------------------------------------------------------


def test_cross_check_65_randomized_hierarchies_against_numpy_and_scipy() -> None:
    rng = np.random.default_rng(20260300)
    kinds = ["tree", "grouped", "temporal"]

    for trial in range(65):
        kind = kinds[trial % len(kinds)]
        hier = _make_random_hierarchy(rng, kind)
        s_mat = np.asarray(hier["summing_matrix"], dtype=np.float64)
        n_total, n_bottom = s_mat.shape
        n_agg = n_total - n_bottom

        # Generate correlated residual matrix (T > n_total so sample cov is SPD)
        t_obs = n_total + int(rng.integers(15, 45))
        true_cov = _make_spd_covariance(rng, n_total)
        chol_true = np.linalg.cholesky(true_cov)
        residuals_np = rng.normal(0.0, 1.0, size=(t_obs, n_total)) @ chol_true.T
        residuals_list = residuals_np.tolist()

        # Check MinT-Shrink (both uncentered Wickramasuriya 2019 & centered Schafer-Strimmer 2005)
        center = bool(trial % 2 == 1)
        ref_sigma, ref_corr, ref_lam, ref_w_shrink = _ref_mint_shrink(
            residuals_np, center=center
        )
        shrink_out = estimate_mint_shrinkage_covariance(
            {"residuals": residuals_list, "center_residuals": center}
        )
        assert abs(shrink_out["shrinkage_intensity"] - ref_lam) < 1e-12
        assert (
            np.max(np.abs(np.asarray(shrink_out["sample_covariance"]) - ref_sigma))
            < 1e-12
        )
        assert (
            np.max(np.abs(np.asarray(shrink_out["sample_correlation"]) - ref_corr))
            < 1e-12
        )
        assert (
            np.max(np.abs(np.asarray(shrink_out["shrunk_covariance"]) - ref_w_shrink))
            < 1e-12
        )
        assert 0.0 <= shrink_out["shrinkage_intensity"] <= 1.0

        # Base forecast vector (incoherent, with some negative entries on half the trials)
        b_true = rng.uniform(5.0, 50.0, size=n_bottom)
        y_true = s_mat @ b_true
        noise = rng.normal(0.0, 4.0, size=n_total)
        y_hat = y_true + noise

        # Verify OLS, WLS-Structural, WLS-Variance, MinT-Sample, MinT-Shrink against NumPy
        method_weights: list[tuple[str, FloatArray]] = [
            ("ols", np.eye(n_total, dtype=np.float64)),
            ("wls_structural", np.diag(np.sum(s_mat, axis=1))),
            ("wls_variance", np.diag(np.diag(ref_sigma))),
            ("mint_sample", ref_sigma),
            ("mint_shrink", ref_w_shrink),
        ]

        mint_trace_cov: float | None = None
        other_traces: list[float] = []

        for method, w_ref in method_weights:
            p_ref = _ref_wls_projection(s_mat, w_ref)
            y_rec_ref = s_mat @ (p_ref @ y_hat)
            sigma_rec_ref = s_mat @ p_ref @ true_cov @ p_ref.T @ s_mat.T

            rec_out = reconcile_hierarchical_forecasts(
                {
                    "summing_matrix": hier["summing_matrix"],
                    "series_names": hier["series_names"],
                    "base_forecasts": y_hat.tolist(),
                    "method": method,
                    "residuals": residuals_list,
                    "base_covariance": true_cov.tolist(),
                    "center_residuals": center,
                    "confidence_levels": [0.8, 0.95],
                }
            )
            p_got = np.asarray(rec_out["projection_matrix"], dtype=np.float64)
            y_rec_got = np.asarray(rec_out["reconciled_forecasts"][0], dtype=np.float64)
            sigma_rec_got = np.asarray(
                rec_out["reconciled_covariance"], dtype=np.float64
            )

            assert np.max(np.abs(p_got - p_ref)) < 1e-11
            assert np.max(np.abs(y_rec_got - y_rec_ref)) < 1e-11
            assert np.max(np.abs(sigma_rec_got - sigma_rec_ref)) < 1e-11

            # Exact coherence & unbiasedness invariants
            s_agg = s_mat[:n_agg, :]
            b_rec = y_rec_got[n_agg:]
            assert np.max(np.abs(y_rec_got[:n_agg] - s_agg @ b_rec)) < 1e-11
            assert rec_out["coherence"]["reconciled_max_incoherence"] < 1e-11
            assert rec_out["unbiasedness"]["is_unbiased"] is True
            assert rec_out["unbiasedness"]["unbiasedness_error"] < 1e-11
            assert rec_out["unbiasedness"]["sps_error"] < 1e-11
            assert rec_out["unbiasedness"]["idempotence_error"] < 1e-11

            # Exact projection idempotence: reconciling an already-coherent forecast returns itself
            re_rec = reconcile_hierarchical_forecasts(
                {
                    "summing_matrix": hier["summing_matrix"],
                    "base_forecasts": y_true.tolist(),
                    "method": method,
                    "residuals": residuals_list,
                    "center_residuals": center,
                }
            )
            assert (
                np.max(np.abs(np.asarray(re_rec["reconciled_forecasts"][0]) - y_true))
                < 1e-11
            )

            # Check coherent prediction intervals against exact z * sqrt(diag(Sigma_tilde))
            for lvl in (0.8, 0.95):
                z_ref = float(stats.norm.ppf(0.5 * (1.0 + lvl)))
                std_ref = np.sqrt(np.maximum(0.0, np.diag(sigma_rec_ref)))
                lo_got = np.asarray(
                    rec_out["prediction_intervals"][f"{lvl:g}"]["lower"][0]
                )
                hi_got = np.asarray(
                    rec_out["prediction_intervals"][f"{lvl:g}"]["upper"][0]
                )
                assert np.max(np.abs(lo_got - (y_rec_ref - z_ref * std_ref))) < 1e-11
                assert np.max(np.abs(hi_got - (y_rec_ref + z_ref * std_ref))) < 1e-11

            if method in ("ols", "wls_structural", "wls_variance"):
                other_traces.append(float(np.trace(sigma_rec_got)))

        # Verify MinT Trace Optimality Theorem (Wickramasuriya et al. 2019 Theorem 1):
        # When W = true_cov, MinT minimizes trace(S P true_cov P^T S^T) over all unbiased P
        mint_exact = reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat.tolist(),
                "method": "mint_sample",
                "base_covariance": true_cov.tolist(),
            }
        )
        mint_trace_cov = float(mint_exact["reconciled_trace"])
        bu_out = reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat.tolist(),
                "method": "bu",
                "base_covariance": true_cov.tolist(),
            }
        )
        other_traces.append(float(bu_out["reconciled_trace"]))
        for tr_other in other_traces:
            assert mint_trace_cov <= tr_other + 1e-11

        # Cross-check exact non-negative coherent projection against scipy.optimize.nnls
        y_hat_neg: FloatArray = np.asarray(
            rng.normal(-2.0, 10.0, size=n_total), dtype=np.float64
        )
        b_nnls_ref = _ref_nnls_projection(s_mat, ref_w_shrink, y_hat_neg)
        y_nnls_ref = s_mat @ b_nnls_ref

        nn_out = project_non_negative_coherent(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat_neg.tolist(),
                "weight_matrix": ref_w_shrink.tolist(),
            }
        )
        b_nnls_got = np.asarray(nn_out["reconciled_bottom"][0], dtype=np.float64)
        y_nnls_got = np.asarray(nn_out["reconciled_forecasts"][0], dtype=np.float64)
        assert np.all(b_nnls_got >= 0.0)
        assert np.max(np.abs(b_nnls_got - b_nnls_ref)) < 1e-10
        assert np.max(np.abs(y_nnls_got - y_nnls_ref)) < 1e-10
        assert nn_out["max_incoherence"] < 1e-11
        assert nn_out["kkt_max_violation"] < 1e-10


def test_nnls_projection_matches_scipy_minimize_slsqp() -> None:
    """Independently cross-check Lawson-Hanson QP against scipy.optimize.minimize."""
    rng = np.random.default_rng(77)
    hier = build_cross_sectional_summing_matrix(
        {
            "children": {
                "substation": ["b1", "b2"],
                "b1": ["pv1", "load1"],
                "b2": ["pv2", "ev2", "hp2"],
            }
        }
    )
    s_mat = np.asarray(hier["summing_matrix"], dtype=np.float64)
    n_total, n_bottom = s_mat.shape
    w_mat = _make_spd_covariance(rng, n_total)
    w_inv = np.linalg.inv(w_mat)

    for _ in range(10):
        y_hat: FloatArray = np.asarray(
            rng.normal(-3.0, 8.0, size=n_total), dtype=np.float64
        )

        def _obj(b: FloatArray) -> float:
            r = s_mat @ b - y_hat
            return float(r @ w_inv @ r)

        def _jac(b: FloatArray) -> FloatArray:
            r = s_mat @ b - y_hat
            return np.asarray(2.0 * (s_mat.T @ (w_inv @ r)), dtype=np.float64)

        res_opt = optimize.minimize(
            _obj,
            x0=np.ones(n_bottom, dtype=np.float64),
            jac=_jac,
            method="SLSQP",
            bounds=[(0.0, None)] * n_bottom,
            options={"ftol": 1e-15, "maxiter": 1000},
        )
        assert res_opt.success

        nn_out = project_non_negative_coherent(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat.tolist(),
                "weight_matrix": w_mat.tolist(),
            }
        )
        b_got = np.asarray(nn_out["reconciled_bottom"][0], dtype=np.float64)
        b_slsqp = np.asarray(res_opt.x, dtype=np.float64)
        assert np.max(np.abs(b_got - b_slsqp)) < 1e-6
        # Lawson-Hanson objective must be <= SLSQP objective (within numerical tolerance)
        assert nn_out["objective_values"][0] <= float(res_opt.fun) + 1e-10
        assert nn_out["max_incoherence"] < 1e-11


def test_nnls_all_negative_and_already_positive_fast_paths() -> None:
    hier = build_cross_sectional_summing_matrix({"children": {"root": ["a", "b", "c"]}})
    # All negative -> exact zero solution
    out_zero = project_non_negative_coherent(
        {
            "summing_matrix": hier["summing_matrix"],
            "base_forecast": [-10.0, -3.0, -4.0, -5.0],
        }
    )
    assert out_zero["reconciled_bottom"][0] == [0.0, 0.0, 0.0]
    assert out_zero["reconciled_forecasts"][0] == [0.0, 0.0, 0.0, 0.0]
    assert out_zero["active_set_sizes"][0] == 3

    # Already non-negative unconstrained -> fast path matches OLS exactly
    fc_pos = [32.0, 10.0, 11.0, 12.0]
    out_pos = project_non_negative_coherent(
        {"summing_matrix": hier["summing_matrix"], "base_forecast": fc_pos}
    )
    ols_out = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": hier["summing_matrix"],
            "base_forecasts": fc_pos,
            "method": "ols",
        }
    )
    assert (
        np.max(
            np.abs(
                np.asarray(out_pos["reconciled_forecasts"][0])
                - np.asarray(ols_out["reconciled_forecasts"][0])
            )
        )
        < 1e-13
    )
    assert out_pos["active_set_sizes"][0] == 0


# ---------------------------------------------------------------------------
# 6. Bottom-Up & Top-Down (AHP and PHA) analytical verification
# ---------------------------------------------------------------------------


def test_bottom_up_and_top_down_ahp_pha_exact_formulas() -> None:
    hierarchy = {
        "children": {"substation": ["b1", "b2"], "b1": ["a1", "a2"], "b2": ["a3"]}
    }
    # Historical bottom actuals (2 periods) with deliberately different scale per period so AHP != PHA:
    # t=0: [10, 30, 60] (total=100) -> shares [0.1, 0.3, 0.6]
    # t=1: [100, 100, 200] (total=400) -> shares [0.25, 0.25, 0.5]
    # AHP = [(0.1+0.25)/2, (0.3+0.25)/2, (0.6+0.5)/2] = [0.175, 0.275, 0.55]
    # PHA = [110/500, 130/500, 260/500] = [0.22, 0.26, 0.52]
    hist_bottom = [[10.0, 30.0, 60.0], [100.0, 100.0, 200.0]]
    base_fc = {
        "substation": [200.0, -10.0],
        "b1": [90.0, 5.0],
        "b2": [130.0, 3.0],
        "a1": [30.0, -2.0],
        "a2": [50.0, 6.0],
        "a3": [110.0, 4.0],
    }

    res_bu = reconcile_hierarchical_forecasts(
        {"hierarchy": hierarchy, "base_forecasts": base_fc, "method": "bottom_up"}
    )
    assert res_bu["method"] == "bu"
    assert res_bu["reconciled_bottom"][0] == pytest.approx([30.0, 50.0, 110.0])
    assert res_bu["reconciled_by_series"]["substation"][0] == pytest.approx(190.0)
    assert res_bu["reconciled_by_series"]["b1"][0] == pytest.approx(80.0)
    assert res_bu["unbiasedness"]["is_unbiased"] is True
    assert res_bu["coherence"]["reconciled_max_incoherence"] < 1e-12

    # BU with non_negative=True clips negative bottom forecast & preserves coherence
    res_bu_nn = reconcile_hierarchical_forecasts(
        {
            "hierarchy": hierarchy,
            "base_forecasts": base_fc,
            "method": "bu",
            "non_negative": True,
        }
    )
    assert res_bu_nn["reconciled_bottom"][1] == pytest.approx([0.0, 6.0, 4.0])
    assert res_bu_nn["reconciled_by_series"]["substation"][1] == pytest.approx(10.0)
    assert res_bu_nn["coherence"]["reconciled_max_incoherence"] < 1e-12

    res_ahp = reconcile_hierarchical_forecasts(
        {
            "hierarchy": hierarchy,
            "base_forecasts": base_fc,
            "method": "top_down_ahp",
            "historical_bottom_actuals": hist_bottom,
        }
    )
    assert res_ahp["method"] == "td_ahp"
    assert res_ahp["proportions"] == pytest.approx([0.175, 0.275, 0.55], abs=1e-14)
    assert res_ahp["reconciled_bottom"][0] == pytest.approx(
        [35.0, 55.0, 110.0], abs=1e-12
    )
    assert res_ahp["reconciled_by_series"]["substation"][0] == pytest.approx(
        200.0, abs=1e-12
    )
    assert res_ahp["unbiasedness"]["is_unbiased"] is False
    assert res_ahp["unbiasedness"]["idempotence_error"] < 1e-12
    assert res_ahp["coherence"]["reconciled_max_incoherence"] < 1e-12

    # Full historical_actuals matrix with PHA
    hist_full = [
        [100.0, 40.0, 60.0, 10.0, 30.0, 60.0],
        [400.0, 200.0, 200.0, 100.0, 100.0, 200.0],
    ]
    res_pha = reconcile_hierarchical_forecasts(
        {
            "hierarchy": hierarchy,
            "base_forecasts": base_fc,
            "method": "top_down_pha",
            "historical_actuals": hist_full,
            "non_negative": True,
        }
    )
    assert res_pha["method"] == "td_pha"
    assert res_pha["proportions"] == pytest.approx([0.22, 0.26, 0.52], abs=1e-14)
    assert res_pha["reconciled_bottom"][0] == pytest.approx(
        [44.0, 52.0, 104.0], abs=1e-12
    )
    # Second horizon has negative substation forecast -> clipped coherently to 0
    assert res_pha["reconciled_bottom"][1] == [0.0, 0.0, 0.0]
    assert res_pha["reconciled_by_series"]["substation"][1] == 0.0
    assert res_pha["coherence"]["reconciled_max_incoherence"] < 1e-12


# ---------------------------------------------------------------------------
# 7. Singular, collinear, and zero-variance residual matrix edge cases
# ---------------------------------------------------------------------------


def test_singular_collinear_and_zero_variance_residuals() -> None:
    hier = build_cross_sectional_summing_matrix(
        {
            "children": {
                "substation": ["b1", "b2"],
                "b1": ["a1", "a2"],
                "b2": ["a3", "a4"],
            }
        }
    )
    n = hier["n_total"]  # 7
    y_hat = [100.0, 55.0, 50.0, 20.0, 30.0, 25.0, 20.0]

    # Case A: T < n (only 3 observations for 7 series -> rank-deficient sample covariance!)
    small_res = [
        [2.0, 1.0, 1.0, 0.5, 0.5, 0.6, 0.4],
        [-1.5, -0.8, -0.7, -0.3, -0.5, -0.2, -0.5],
        [0.8, 0.4, 0.4, 0.1, 0.3, 0.2, 0.2],
    ]
    for method in ("wls_variance", "mint_sample", "mint_shrink"):
        out = reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat,
                "method": method,
                "residuals": small_res,
            }
        )
        assert out["coherence"]["reconciled_max_incoherence"] < 1e-11
        assert out["unbiasedness"]["is_unbiased"] is True
        assert all(math.isfinite(v) for v in out["reconciled_forecasts"][0])
        if method == "mint_sample":
            assert out["regularization_applied"] is True
            assert out["ridge_added"] > 0.0

    # Case B: Exact zero variance in one series & all-zero residuals
    zero_one = [
        [float(t + 1) * (1.0 if j != 3 else 0.0) for j in range(n)] for t in range(10)
    ]
    shrink_z = estimate_mint_shrinkage_covariance({"residuals": zero_one})
    assert shrink_z["zero_variance_indices"] == [3]
    assert shrink_z["regularization_applied"] is True

    out_wlsv_z = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": hier["summing_matrix"],
            "base_forecasts": y_hat,
            "method": "wls_variance",
            "residuals": zero_one,
        }
    )
    assert out_wlsv_z["regularization_applied"] is True
    assert out_wlsv_z["coherence"]["reconciled_max_incoherence"] < 1e-11

    all_zero = [[0.0] * n for _ in range(5)]
    for method in ("wls_variance", "mint_sample", "mint_shrink"):
        out_az = reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat,
                "method": method,
                "residuals": all_zero,
            }
        )
        assert out_az["regularization_applied"] is True
        assert out_az["coherence"]["reconciled_max_incoherence"] < 1e-11

    # Case C: Orthogonal residuals -> zero sample off-diagonal correlations -> lambda* == 1.0
    orth_res = [
        [1.0, 1.0, 1.0],
        [1.0, -1.0, -1.0],
        [-1.0, 1.0, -1.0],
        [-1.0, -1.0, 1.0],
    ]
    orth_cov = estimate_mint_shrinkage_covariance({"residuals": orth_res})
    assert orth_cov["shrinkage_intensity"] == 1.0

    # Case D: Explicit ridge_epsilon & base_covariance paths
    explicit_ridge = compute_reconciliation_matrix(
        {
            "summing_matrix": hier["summing_matrix"],
            "method": "wls_variance",
            "residuals": small_res,
            "ridge_epsilon": 0.25,
        }
    )
    assert explicit_ridge["regularization_applied"] is True
    assert explicit_ridge["ridge_added"] == pytest.approx(0.25)

    diag_cov = [[float(i + 1) if i == j else 0.0 for j in range(n)] for i in range(n)]
    wlsv_from_cov = compute_reconciliation_matrix(
        {
            "summing_matrix": hier["summing_matrix"],
            "method": "wls_variance",
            "base_covariance": diag_cov,
        }
    )
    assert wlsv_from_cov["is_unbiased"] is True

    mint_explicit_ridge = estimate_mint_shrinkage_covariance(
        {"residuals": small_res, "ridge_epsilon": 0.05}
    )
    assert mint_explicit_ridge["regularization_applied"] is True
    assert mint_explicit_ridge["ridge_added"] == pytest.approx(0.05)

    # Zero-variance in first AND middle column exercises both i and j skip paths
    zero_two = [
        [float(t + 1) * (0.0 if j in (0, 2) else 1.0) for j in range(n)]
        for t in range(8)
    ]
    shrink_z2 = estimate_mint_shrinkage_covariance({"residuals": zero_two})
    assert shrink_z2["zero_variance_indices"] == [0, 2]

    # NNLS with explicit ridge_epsilon on singular PSD weight matrix
    sing_w = [[1.0] * n for _ in range(n)]
    nn_ridge = project_non_negative_coherent(
        {
            "summing_matrix": hier["summing_matrix"],
            "base_forecasts": [-5.0, 10.0, -2.0, 5.0, 4.0, -1.0, 3.0],
            "weight_matrix": sing_w,
            "ridge_epsilon": 0.1,
        }
    )
    assert nn_ridge["max_incoherence"] < 1e-11
    assert all(v >= 0.0 for v in nn_ridge["reconciled_bottom"][0])

    # Case E: Indefinite user-supplied base_covariance must raise ValueError
    indef_cov = [[1.0 if i == j else 2.0 for j in range(n)] for i in range(n)]
    with pytest.raises(ValueError, match="not positive semidefinite"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat,
                "method": "mint_sample",
                "base_covariance": indef_cov,
            }
        )
    with pytest.raises(ValueError, match="not positive semidefinite"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat,
                "method": "ols",
                "base_covariance": indef_cov,
            }
        )


def test_wls_variance_zero_and_subfloor_variance_unbiased_idempotent_and_nnls() -> None:
    """Regression test for Verifier R1 Defect 1: zero/sub-floor variance in wls_variance."""
    hier = build_cross_sectional_summing_matrix(
        {
            "children": {
                "substation": ["b1", "b2"],
                "b1": ["a1", "a2"],
                "b2": ["a3", "a4"],
            }
        }
    )
    s_mat = np.asarray(hier["summing_matrix"], dtype=np.float64)
    n = hier["n_total"]  # 7
    y_hat = [100.0, 55.0, 50.0, 20.0, 30.0, 25.0, 20.0]
    y_hat_neg = [10.0, -5.0, 18.0, -8.0, 4.0, 12.0, -3.0]
    b_coh = np.array([12.0, 18.0, 25.0, 15.0], dtype=np.float64)
    y_coh = (s_mat @ b_coh).tolist()

    # Repro A: zero_one fixture across ALL zero_idx positions 0..6
    for zero_idx in range(n):
        zero_one = [
            [float(t + 1) * (0.0 if j == zero_idx else float(j + 1)) for j in range(n)]
            for t in range(12)
        ]
        out = reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat,
                "method": "wls_variance",
                "residuals": zero_one,
            }
        )
        assert out["regularization_applied"] is True
        assert out["unbiasedness"]["is_unbiased"] is True
        assert out["unbiasedness"]["unbiasedness_error"] < 1e-12
        assert out["unbiasedness"]["sps_error"] < 1e-12
        assert out["unbiasedness"]["idempotence_error"] < 1e-12
        assert out["coherence"]["reconciled_max_incoherence"] < 1e-11

        # Already-coherent forecast drift must be < 1e-11
        out_coh = reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_coh,
                "method": "wls_variance",
                "residuals": zero_one,
            }
        )
        assert (
            np.max(
                np.abs(
                    np.asarray(out_coh["reconciled_forecasts"][0]) - np.asarray(y_coh)
                )
            )
            < 1e-11
        )

        # NNLS with zero-variance column must stay coherent and satisfy KKT < 1e-11
        out_nn = reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat_neg,
                "method": "wls_variance",
                "residuals": zero_one,
                "non_negative": True,
            }
        )
        assert all(v >= 0.0 for v in out_nn["reconciled_bottom"][0])
        assert out_nn["coherence"]["reconciled_max_incoherence"] < 1e-11
        assert out_nn["non_negative_kkt_max_violation"] < 1e-11

    # Repro B: sub-floor positive variances (1e-18, 3.42e-30) regularized cleanly
    for tiny_var in (1e-18, 3.42e-30):
        cov_tiny = [
            [(tiny_var if i == 0 else 10.0) if i == j else 0.0 for j in range(n)]
            for i in range(n)
        ]
        out_tiny = reconcile_hierarchical_forecasts(
            {
                "summing_matrix": hier["summing_matrix"],
                "base_forecasts": y_hat_neg,
                "method": "wls_variance",
                "base_covariance": cov_tiny,
                "non_negative": True,
            }
        )
        assert out_tiny["regularization_applied"] is True
        assert out_tiny["unbiasedness"]["is_unbiased"] is True
        assert out_tiny["unbiasedness"]["unbiasedness_error"] < 1e-12
        assert out_tiny["unbiasedness"]["sps_error"] < 1e-12
        assert out_tiny["unbiasedness"]["idempotence_error"] < 1e-12
        assert out_tiny["coherence"]["reconciled_max_incoherence"] < 1e-11
        assert out_tiny["non_negative_kkt_max_violation"] < 1e-11

    # Repro C: constant column 10.1 x 13 with center_residuals=True + non_negative=True
    rng = np.random.default_rng(3001)
    e_const = rng.normal(0.0, 2.0, size=(13, n))
    e_const[:, 3] = 10.1
    out_const = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": hier["summing_matrix"],
            "base_forecasts": y_hat_neg,
            "method": "wls_variance",
            "residuals": e_const.tolist(),
            "center_residuals": True,
            "non_negative": True,
        }
    )
    assert out_const["regularization_applied"] is True
    assert out_const["unbiasedness"]["is_unbiased"] is True
    assert out_const["unbiasedness"]["unbiasedness_error"] < 1e-12
    assert out_const["unbiasedness"]["sps_error"] < 1e-12
    assert out_const["unbiasedness"]["idempotence_error"] < 1e-12
    assert out_const["coherence"]["reconciled_max_incoherence"] < 1e-11
    assert out_const["non_negative_kkt_max_violation"] < 1e-11
    assert all(v >= 0.0 for v in out_const["reconciled_bottom"][0])

    out_const_coh = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": hier["summing_matrix"],
            "base_forecasts": y_coh,
            "method": "wls_variance",
            "residuals": e_const.tolist(),
            "center_residuals": True,
        }
    )
    assert (
        np.max(
            np.abs(
                np.asarray(out_const_coh["reconciled_forecasts"][0]) - np.asarray(y_coh)
            )
        )
        < 1e-11
    )


def test_mint_shrink_constant_column_shift_invariance_centered() -> None:
    """Regression test for Verifier R1 Defect 2: exact shift-invariance for constant columns."""
    rng = np.random.default_rng(3002)
    e_zero = rng.normal(0.0, 2.5, size=(13, 7))
    e_zero[:, 3] = 0.0

    r0 = estimate_mint_shrinkage_covariance(
        {"residuals": e_zero.tolist(), "center_residuals": True}
    )
    assert r0["zero_variance_indices"] == [3]

    for const_val in (10.1, -7.3, 1e6):
        e_shifted = e_zero.copy()
        e_shifted[:, 3] = const_val
        r1 = estimate_mint_shrinkage_covariance(
            {"residuals": e_shifted.tolist(), "center_residuals": True}
        )
        assert r1["zero_variance_indices"] == [3]
        assert r1["sample_variances"][3] == 0.0
        assert abs(r0["shrinkage_intensity"] - r1["shrinkage_intensity"]) < 1e-15
        assert (
            np.max(
                np.abs(
                    np.asarray(r0["shrunk_covariance"])
                    - np.asarray(r1["shrunk_covariance"])
                )
            )
            < 1e-15
        )


# ---------------------------------------------------------------------------
# 8. High-volume zero-drift batch reconciliation (8,760h and 35,040 steps)
# ---------------------------------------------------------------------------


def test_batch_8760h_cross_sectional_lec_zero_drift_and_skill_gain() -> None:
    rng = np.random.default_rng(8760)
    hierarchy = {
        "children": {
            "substation": ["bldg_1", "bldg_2", "bldg_3"],
            "bldg_1": ["b1_pv", "b1_load", "b1_ev"],
            "bldg_2": ["b2_pv", "b2_load", "b2_hp"],
            "bldg_3": ["b3_pv", "b3_load", "b3_bess"],
        }
    }
    hier_info = build_cross_sectional_summing_matrix(hierarchy)
    s_mat = np.asarray(hier_info["summing_matrix"], dtype=np.float64)
    n_total, n_bottom = s_mat.shape

    h_steps = 8760
    hours = np.arange(h_steps, dtype=np.float64)
    # Realistic diurnal + seasonal bottom profiles
    bottom_actuals = np.column_stack(
        [
            20.0
            + 10.0 * np.sin(2.0 * np.pi * (hours + k) / 24.0)
            + 5.0 * np.cos(2.0 * np.pi * hours / 8760.0)
            for k in range(n_bottom)
        ]
    )
    actuals = bottom_actuals @ s_mat.T

    # Correlated noisy base forecasts (aggregate forecasts are more accurate than sum of noisy bottom forecasts)
    sigma_vec = np.array([1.2, 1.5, 1.5, 1.5] + [3.5] * n_bottom, dtype=np.float64)
    # Training residuals (T=500)
    train_res = rng.normal(0.0, 1.0, size=(500, n_total)) * sigma_vec[np.newaxis, :]
    test_err = rng.normal(0.0, 1.0, size=(h_steps, n_total)) * sigma_vec[np.newaxis, :]
    base_fc = actuals + test_err

    out = reconcile_hierarchical_forecasts(
        {
            "hierarchy": hierarchy,
            "base_forecasts": base_fc.tolist(),
            "method": "mint_shrink",
            "residuals": train_res.tolist(),
            "confidence_levels": [0.95],
            "quantiles": [0.05, 0.5, 0.95],
            "actuals": actuals.tolist(),
            "include_matrices": True,
        }
    )

    assert out["n_horizons"] == 8760
    assert out["coherence"]["base_max_incoherence"] > 1.0
    assert out["coherence"]["reconciled_max_incoherence"] < 1e-11
    assert out["coherence"]["is_coherent"] is True

    # Zero-drift check: compare first step vs last step incoherence independently
    rec_arr = np.asarray(out["reconciled_forecasts"], dtype=np.float64)
    s_agg = s_mat[:4, :]
    step_incoh = np.max(np.abs(rec_arr[:, :4] - rec_arr[:, 4:] @ s_agg.T), axis=1)
    assert float(np.max(step_incoh)) < 1e-11
    assert float(step_incoh[-1]) < 1e-11

    # MinT-Shrink improves overall RMSE over noisy incoherent base forecasts
    ev = out["evaluation"]
    assert ev is not None
    assert ev["overall"]["deltas"]["rmse_delta"] < 0.0
    assert ev["overall"]["skill_scores"]["rmse_skill_score"] > 0.0
    assert ev["overall"]["skill_scores"]["mse_skill_score"] > 0.0
    assert ev["coherence"]["reconciled_max_incoherence"] < 1e-11
    # 95% Gaussian interval empirical coverage should be close to 0.95 over 8760*13 points
    cov_95 = ev["interval_evaluation"]["0.95"]["empirical_coverage"]
    assert 0.92 <= cov_95 <= 0.98
    # Quantile monotonicity q05 <= q50 <= q95
    q05 = np.asarray(out["reconciled_quantiles"]["0.05"])
    q50 = np.asarray(out["reconciled_quantiles"]["0.5"])
    q95 = np.asarray(out["reconciled_quantiles"]["0.95"])
    assert np.all(q05 <= q50 + 1e-12)
    assert np.all(q50 <= q95 + 1e-12)
    assert np.max(np.abs(q50 - rec_arr)) < 1e-12


def test_batch_35040_step_cross_sectional_and_temporal_zero_drift() -> None:
    rng = np.random.default_rng(35040)

    # Part A: 35,040 15-min horizons across a cross-sectional LEC hierarchy
    hierarchy = {
        "children": {
            "substation": ["bldg_1", "bldg_2"],
            "bldg_1": ["pv_1", "load_1"],
            "bldg_2": ["pv_2", "load_2", "ev_2"],
        }
    }
    hier_info = build_cross_sectional_summing_matrix(hierarchy)
    s_mat = np.asarray(hier_info["summing_matrix"], dtype=np.float64)
    n_total, n_bottom = s_mat.shape

    steps = 35040
    t_idx = np.arange(steps, dtype=np.float64)
    b_vals = np.column_stack(
        [15.0 + 8.0 * np.sin(2.0 * np.pi * (t_idx + k) / 96.0) for k in range(n_bottom)]
    )
    base_fc = (b_vals @ s_mat.T) + rng.normal(0.0, 2.0, size=(steps, n_total))

    out_cs = reconcile_hierarchical_forecasts(
        {
            "hierarchy": hierarchy,
            "base_forecasts": base_fc.tolist(),
            "method": "wls_structural",
            "include_matrices": False,
        }
    )
    assert out_cs["n_horizons"] == 35040
    assert "summing_matrix" not in out_cs
    assert out_cs["coherence"]["reconciled_max_incoherence"] < 1e-11
    rec_cs = np.asarray(out_cs["reconciled_forecasts"], dtype=np.float64)
    assert float(np.max(np.abs(rec_cs[-1, :3] - s_mat[:3, :] @ rec_cs[-1, 3:]))) < 1e-11

    # Part B: 365 daily windows x 96 15-min periods = 35,040 temporal bottom steps (15m -> 1h -> 4h -> 24h)
    temp_spec = {
        "base_periods": 96,
        "aggregation_factors": [96, 16, 4, 1],
        "level_names": {96: "24h", 16: "4h", 4: "1h", 1: "15m"},
    }
    temp_info = build_temporal_summing_matrix(temp_spec)
    s_temp = np.asarray(temp_info["summing_matrix"], dtype=np.float64)
    n_days = 365
    bottom_days = rng.uniform(2.0, 25.0, size=(n_days, 96))
    base_temp = (bottom_days @ s_temp.T) + rng.normal(0.0, 1.5, size=(n_days, 127))

    out_temp = reconcile_hierarchical_forecasts(
        {
            "temporal_hierarchy": temp_spec,
            "base_forecasts": base_temp.tolist(),
            "method": "wls_structural",
            "include_matrices": False,
        }
    )
    assert out_temp["n_horizons"] == 365
    assert out_temp["n_bottom"] == 96
    assert out_temp["n_horizons"] * out_temp["n_bottom"] == 35040
    assert out_temp["coherence"]["reconciled_max_incoherence"] < 1e-11


# ---------------------------------------------------------------------------
# 9. >= 200 Randomized Fuzz Trials
# ---------------------------------------------------------------------------


def test_220_randomized_fuzz_trials_invariants() -> None:
    rng = np.random.default_rng(2026300)
    methods = [
        "bu",
        "td_ahp",
        "td_pha",
        "ols",
        "wls_structural",
        "wls_variance",
        "mint_sample",
        "mint_shrink",
    ]
    kinds = ["tree", "grouped", "temporal"]

    for trial in range(220):
        kind = kinds[trial % len(kinds)]
        hier = _make_random_hierarchy(rng, kind)
        s_mat = np.asarray(hier["summing_matrix"], dtype=np.float64)
        n_total, n_bottom = s_mat.shape
        method = methods[trial % len(methods)]
        non_neg = bool(trial % 3 == 0)
        center = bool(trial % 2 == 0)

        h_steps = int(rng.integers(1, 5))
        base_fc_arr = rng.normal(
            5.0 if not non_neg else -1.0, 12.0, size=(h_steps, n_total)
        )

        payload: dict[str, Any] = {
            "summing_matrix": hier["summing_matrix"],
            "series_names": hier["series_names"],
            "method": method,
            "non_negative": non_neg,
            "center_residuals": center,
        }

        if trial % 4 == 0:
            payload["base_forecasts"] = {
                name: base_fc_arr[:, idx].tolist()
                for idx, name in enumerate(hier["series_names"])
            }
        elif h_steps == 1:
            payload["base_forecasts"] = base_fc_arr[0].tolist()
        else:
            payload["base_forecasts"] = base_fc_arr.tolist()

        if method in ("td_ahp", "td_pha"):
            hist_b = rng.uniform(1.0, 20.0, size=(int(rng.integers(2, 10)), n_bottom))
            payload["historical_bottom_actuals"] = hist_b.tolist()
        if method in ("wls_variance", "mint_sample", "mint_shrink") or trial % 5 == 0:
            # Mix rank-deficient and full-rank residual counts
            t_res = int(rng.integers(2, n_total + 15))
            res_arr = rng.normal(0.0, 2.0, size=(t_res, n_total))
            payload["residuals"] = res_arr.tolist()
            if trial % 7 == 0:
                payload["confidence_levels"] = [0.9]
                payload["clip_intervals_non_negative"] = non_neg

        out = reconcile_hierarchical_forecasts(payload)

        assert out["coherence"]["reconciled_max_incoherence"] < 1e-11
        assert out["coherence"]["is_coherent"] is True
        assert out["unbiasedness"]["idempotence_error"] < 1e-11
        if method not in ("td_ahp", "td_pha"):
            assert out["unbiasedness"]["is_unbiased"] is True
            assert out["unbiasedness"]["unbiasedness_error"] < 1e-11

        rec = np.asarray(out["reconciled_forecasts"], dtype=np.float64)
        rec_b = np.asarray(out["reconciled_bottom"], dtype=np.float64)
        assert np.all(np.isfinite(rec))
        assert np.all(np.isfinite(rec_b))
        if non_neg:
            assert np.all(rec_b >= 0.0)
            assert np.all(rec >= 0.0)
        if out["prediction_intervals"] is not None:
            lo = np.asarray(out["prediction_intervals"]["0.9"]["lower"])
            hi = np.asarray(out["prediction_intervals"]["0.9"]["upper"])
            assert np.all(lo <= hi + 1e-12)
            if non_neg:
                assert np.all(lo >= 0.0)


# ---------------------------------------------------------------------------
# 10. Accuracy & Skill-Score Evaluation Edge Cases
# ---------------------------------------------------------------------------


def test_evaluate_reconciliation_accuracy_exact_values_and_zero_guards() -> None:
    s_mat = [[1.0, 1.0], [1.0, 0.0], [0.0, 1.0]]
    actuals = [[10.0, 4.0, 6.0], [20.0, 8.0, 12.0]]
    base_fc = [[14.0, 5.0, 7.0], [24.0, 10.0, 10.0]]
    rec_fc = [[11.0, 4.5, 6.5], [20.0, 8.0, 12.0]]

    ev = evaluate_reconciliation_accuracy(
        {
            "actuals": actuals,
            "base_forecasts": base_fc,
            "reconciled_forecasts": rec_fc,
            "series_names": ["total", "a", "b"],
            "summing_matrix": s_mat,
        }
    )
    # Manual check for series "total": base errors = [-4, -4] -> RMSE=4, MAE=4
    # rec errors = [-1, 0] -> RMSE=sqrt(0.5), MAE=0.5
    tot = ev["per_series"]["total"]
    assert tot["base"]["rmse"] == pytest.approx(4.0)
    assert tot["base"]["mae"] == pytest.approx(4.0)
    assert tot["base"]["wape"] == pytest.approx(100.0 * 8.0 / 30.0)
    assert tot["base"]["mape"] == pytest.approx(100.0 * (4.0 / 10.0 + 4.0 / 20.0) / 2.0)
    assert tot["reconciled"]["rmse"] == pytest.approx(math.sqrt(0.5))
    assert tot["reconciled"]["mae"] == pytest.approx(0.5)
    assert tot["skill_scores"]["rmse_skill_score"] == pytest.approx(
        1.0 - math.sqrt(0.5) / 4.0
    )
    assert tot["skill_scores"]["mae_skill_score"] == pytest.approx(1.0 - 0.5 / 4.0)
    assert tot["deltas"]["rmse_delta"] == pytest.approx(math.sqrt(0.5) - 4.0)
    assert ev["aggregate"]["base"]["rmse"] == pytest.approx(4.0)
    assert ev["coherence"]["base_max_incoherence"] == pytest.approx(4.0)
    assert ev["coherence"]["reconciled_max_incoherence"] == pytest.approx(0.0)

    # Zero actuals & zero base error guards (no inf/nan ever returned)
    ev_zero = evaluate_reconciliation_accuracy(
        {
            "actuals": [[0.0, 0.0]],
            "base_forecasts": [[0.0, 0.0]],
            "reconciled_forecasts": [[0.0, 1.0]],
        }
    )
    assert ev_zero["per_series"]["s0"]["base"]["wape"] is None
    assert ev_zero["per_series"]["s0"]["base"]["mape"] is None
    assert ev_zero["per_series"]["s0"]["skill_scores"]["rmse_skill_score"] == 0.0
    assert ev_zero["per_series"]["s1"]["skill_scores"]["rmse_skill_score"] is None
    assert ev_zero["per_series"]["s1"]["deltas"]["wape_delta"] is None

    # Invalid lower > upper interval & evaluation validation checks
    with pytest.raises(ValueError, match="lower > upper"):
        evaluate_reconciliation_accuracy(
            {
                "actuals": actuals,
                "base_forecasts": base_fc,
                "reconciled_forecasts": rec_fc,
                "prediction_intervals": {
                    "0.9": {
                        "lower": [[15.0, 5.0, 7.0], [20.0, 8.0, 12.0]],
                        "upper": [[10.0, 5.0, 7.0], [20.0, 8.0, 12.0]],
                    }
                },
            }
        )
    bad_ev_payloads: list[dict[str, Any]] = [
        {
            "actuals": actuals,
            "base_forecasts": base_fc,
            "reconciled_forecasts": rec_fc,
            "series_names": ["total", "a"],
        },
        {
            "actuals": actuals,
            "base_forecasts": base_fc,
            "reconciled_forecasts": rec_fc,
            "series_names": ["a", "a", "b"],
        },
        {
            "actuals": actuals,
            "base_forecasts": base_fc,
            "reconciled_forecasts": rec_fc,
            "summing_matrix": [[1.0]],
        },
    ]
    for bad_ev in bad_ev_payloads:
        with pytest.raises(ValueError):
            evaluate_reconciliation_accuracy(bad_ev)

    # Single-step mapping input and explicit ridge_epsilon in reconcile_hierarchical_forecasts
    single_map_out = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": s_mat,
            "series_names": ["total", "a", "b"],
            "base_forecasts": {"total": 12.0, "a": 5.0, "b": 6.0},
            "method": "ols",
            "ridge_epsilon": 0.0,
        }
    )
    assert single_map_out["n_horizons"] == 1
    assert single_map_out["coherence"]["reconciled_max_incoherence"] < 1e-12

    # Additional boundary guards (missing NNLS forecasts, non-bool flag, jagged matrix, bad int/float bounds)
    with pytest.raises(ValueError, match="Provide 'base_forecasts'"):
        project_non_negative_coherent({"summing_matrix": s_mat})
    with pytest.raises(ValueError, match="cannot be empty"):
        project_non_negative_coherent({"summing_matrix": s_mat, "base_forecasts": []})
    with pytest.raises(ValueError, match="boolean"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": s_mat,
                "base_forecasts": [1.0, 1.0, 1.0],
                "method": "ols",
                "non_negative": 1,
            }
        )
    with pytest.raises(ValueError, match="column"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": s_mat,
                "base_forecasts": [[1.0, 1.0, 1.0], [1.0, 2.0]],
                "method": "ols",
            }
        )
    with pytest.raises(ValueError, match="column"):
        reconcile_hierarchical_forecasts(
            {"summing_matrix": s_mat, "base_forecasts": [[]], "method": "ols"}
        )
    with pytest.raises(ValueError, match="at least 2"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": s_mat,
                "series_names": ["total", "a", "b"],
                "base_forecasts": [1.0, 1.0, 1.0],
                "residuals": {"total": 1.0, "a": 0.5, "b": 0.5},
                "method": "mint_shrink",
            }
        )
    with pytest.raises(ValueError, match="must be a 2D matrix"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": s_mat,
                "base_forecasts": [1.0, 1.0, 1.0],
                "residuals": [1.0, 0.5, 0.5],
                "method": "mint_shrink",
            }
        )
    with pytest.raises(ValueError, match="must be <= "):
        build_temporal_summing_matrix(
            {"base_periods": 4, "aggregation_factors": [8, 1]}
        )
    with pytest.raises(ValueError, match="must be > "):
        estimate_mint_shrinkage_covariance(
            {"residuals": [[1.0, 2.0], [3.0, 4.0]], "min_variance_floor": 0.0}
        )
    with pytest.raises(ValueError, match="must be >= "):
        estimate_mint_shrinkage_covariance(
            {"residuals": [[1.0, 2.0], [3.0, 4.0]], "ridge_epsilon": -0.1}
        )
    with pytest.raises(ValueError, match="cannot be empty"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": s_mat,
                "base_forecasts": [1.0, 1.0, 1.0],
                "method": "ols",
                "confidence_levels": [],
            }
        )
    with pytest.raises(ValueError, match="cannot be empty"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": s_mat,
                "base_forecasts": [1.0, 1.0, 1.0],
                "method": "ols",
                "quantiles": [],
            }
        )


# ---------------------------------------------------------------------------
# 11. Exhaustive Validation & Caller Immutability Tests
# ---------------------------------------------------------------------------


def test_exhaustive_boundary_validation_nan_inf_bool_and_dimensions() -> None:
    s_valid = [[1.0, 1.0], [1.0, 0.0], [0.0, 1.0]]
    res_valid = [[0.5, 0.2, 0.3], [-0.4, -0.1, -0.3], [0.2, 0.3, -0.1]]

    # Non-mapping payload
    with pytest.raises(ValueError, match="must be a mapping"):
        reconcile_hierarchical_forecasts("not a dict")  # type: ignore[arg-type]

    # Conflicting / missing hierarchy specs
    with pytest.raises(ValueError, match="exactly one"):
        reconcile_hierarchical_forecasts({"base_forecasts": [1.0, 0.5, 0.5]})
    with pytest.raises(ValueError, match="exactly one"):
        reconcile_hierarchical_forecasts(
            {
                "summing_matrix": s_valid,
                "hierarchy": {"children": {"r": ["a", "b"]}},
                "base_forecasts": [1.0, 0.5, 0.5],
            }
        )

    # Bad summing matrix entries (non-binary, all-zero row, missing basis row, n < m)
    for bad_s in [
        [[2.0, 0.0], [1.0, 0.0], [0.0, 1.0]],
        [[0.0, 0.0], [1.0, 0.0], [0.0, 1.0]],
        [[1.0, 1.0], [1.0, 0.0], [1.0, 1.0]],
        [[1.0, 0.0]],
    ]:
        with pytest.raises(ValueError):
            compute_reconciliation_matrix({"summing_matrix": bad_s, "method": "ols"})

    # NaN, +Inf, -Inf, bool rejections across forecasts & residuals
    for bad_val in [float("nan"), float("inf"), float("-inf"), True, False, "1.0"]:
        with pytest.raises(ValueError):
            reconcile_hierarchical_forecasts(
                {
                    "summing_matrix": s_valid,
                    "base_forecasts": [bad_val, 1.0, 1.0],
                    "method": "ols",
                }
            )
        with pytest.raises(ValueError):
            estimate_mint_shrinkage_covariance(
                {"residuals": [[bad_val, 1.0, 1.0], [0.5, 0.2, 0.3]]}
            )

    # Unsupported method, missing required inputs, bad dimensions
    bad_reconcile_payloads: list[dict[str, Any]] = [
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "magic",
        },
        {"summing_matrix": s_valid, "method": "ols"},
        {"summing_matrix": s_valid, "base_forecasts": [1.0, 1.0], "method": "ols"},
        {"summing_matrix": s_valid, "base_forecasts": [], "method": "ols"},
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "mint_shrink",
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "mint_sample",
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "wls_variance",
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "td_ahp",
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "mint_shrink",
            "residuals": [[0.1, 0.2, 0.3]],  # T=1 < 2
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "ols",
            "confidence_levels": [0.95],  # No residuals or base_covariance
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "ols",
            "residuals": res_valid,
            "confidence_levels": [1.0],  # Not strictly < 1
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "ols",
            "residuals": res_valid,
            "quantiles": [0.0],  # Not strictly > 0
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "ols",
            "base_covariance": [
                [1.0, 0.9, 0.0],
                [0.1, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ],  # Asymmetric
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "ols",
            "base_covariance": [
                [-1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0],
                [0.0, 0.0, 1.0],
            ],  # Neg diag
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "td_ahp",
            "historical_bottom_actuals": [[0.0, 0.0]],  # Zero total
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "td_pha",
            "historical_bottom_actuals": [[1.0, -1.0]],  # Zero total sum
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "td_ahp",
            "historical_actuals": [[99.0, 1.0, 2.0]],  # Incoherent total
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "td_ahp",
            "historical_actuals": [[3.0, 1.0, 2.0]],
            "historical_bottom_actuals": [[1.0, 2.0]],  # Both provided
        },
        {
            "summing_matrix": s_valid,
            "series_names": ["a", "a", "b"],  # Duplicate series_names
            "base_forecasts": [1.0, 1.0, 1.0],
            "method": "ols",
        },
        {
            "summing_matrix": s_valid,
            "series_names": ["t", "a", "b"],
            "base_forecasts": {"t": 1.0, "a": 1.0},  # Missing series
            "method": "ols",
        },
        {
            "summing_matrix": s_valid,
            "series_names": ["t", "a", "b"],
            "base_forecasts": {
                "t": 1.0,
                "a": 1.0,
                "b": 1.0,
                "extra": 0.0,
            },  # Extra series
            "method": "ols",
        },
        {
            "summing_matrix": s_valid,
            "series_names": ["t", "a", "b"],
            "base_forecasts": {
                "t": [1.0, 2.0],
                "a": [1.0],
                "b": [1.0, 2.0],
            },  # Mismatched len
            "method": "ols",
        },
        {
            "summing_matrix": s_valid,
            "base_forecasts": [[1.0, 1.0, 1.0]],
            "actuals": [[1.0, 1.0, 1.0], [2.0, 1.0, 1.0]],  # Horizon mismatch
            "method": "ols",
        },
    ]
    for bad_payload in bad_reconcile_payloads:
        with pytest.raises(ValueError):
            reconcile_hierarchical_forecasts(bad_payload)

    # Top-down without a total row (multi-root grouped DAG without total)
    no_total = build_cross_sectional_summing_matrix(
        {
            "groups": {
                "b": {"B1": ["x", "y"], "B2": ["z", "w"]},
                "t": {"PV": ["x", "z"], "Load": ["y", "w"]},
            },
            "include_total": False,
        }
    )
    with pytest.raises(ValueError, match="single total root row"):
        compute_reconciliation_matrix(
            {
                "summing_matrix": no_total["summing_matrix"],
                "method": "td_ahp",
                "historical_bottom_actuals": [[1.0, 2.0, 3.0, 4.0]],
            }
        )


def test_caller_immutability_across_all_public_functions() -> None:
    p1: dict[str, Any] = {
        "children": {
            "substation": ["b1", "b2"],
            "b1": ["pv1", "ld1"],
            "b2": ["ev2", "hp2"],
        }
    }
    snap1 = copy.deepcopy(p1)
    h1 = build_cross_sectional_summing_matrix(p1)
    assert p1 == snap1

    p2: dict[str, Any] = {
        "base_periods": 24,
        "aggregation_factors": [24, 6, 1],
        "level_names": {24: "day", 6: "6h", 1: "1h"},
    }
    snap2 = copy.deepcopy(p2)
    _ = build_temporal_summing_matrix(p2)
    assert p2 == snap2

    residuals = [
        [1.2, 0.5, 0.7, 0.2, 0.3, 0.4, 0.3],
        [-0.8, -0.3, -0.5, -0.1, -0.2, -0.3, -0.2],
        [0.6, 0.2, 0.4, 0.1, 0.1, 0.2, 0.2],
        [-0.4, -0.2, -0.2, -0.1, -0.1, -0.1, -0.1],
        [0.9, 0.4, 0.5, 0.2, 0.2, 0.3, 0.2],
        [-1.1, -0.6, -0.5, -0.3, -0.3, -0.2, -0.3],
        [0.3, 0.1, 0.2, 0.05, 0.05, 0.1, 0.1],
        [-0.5, -0.2, -0.3, -0.1, -0.1, -0.15, -0.15],
    ]
    p3: dict[str, Any] = {"residuals": residuals}
    snap3 = copy.deepcopy(p3)
    cov_out = estimate_mint_shrinkage_covariance(p3)
    assert p3 == snap3

    p4: dict[str, Any] = {
        "summing_matrix": h1["summing_matrix"],
        "method": "mint_shrink",
        "residuals": residuals,
    }
    snap4 = copy.deepcopy(p4)
    _ = compute_reconciliation_matrix(p4)
    assert p4 == snap4

    p5: dict[str, Any] = {
        "summing_matrix": h1["summing_matrix"],
        "base_forecasts": [[-5.0, 2.0, -3.0, 4.0, -1.0, 2.0, -4.0]],
        "weight_matrix": cov_out["regularized_covariance"],
    }
    snap5 = copy.deepcopy(p5)
    _ = project_non_negative_coherent(p5)
    assert p5 == snap5

    p6: dict[str, Any] = {
        "hierarchy": p1,
        "base_forecasts": [[10.0, 4.0, 5.0, 2.0, 2.5, 3.0, 2.5]],
        "actuals": [[9.0, 4.0, 5.0, 2.0, 2.0, 2.5, 2.5]],
        "method": "mint_shrink",
        "residuals": residuals,
        "non_negative": True,
        "confidence_levels": [0.9],
        "quantiles": [0.1, 0.5, 0.9],
    }
    snap6 = copy.deepcopy(p6)
    rec_out = reconcile_hierarchical_forecasts(p6)
    assert p6 == snap6

    p7: dict[str, Any] = {
        "actuals": p6["actuals"],
        "base_forecasts": p6["base_forecasts"],
        "reconciled_forecasts": rec_out["reconciled_forecasts"],
        "series_names": h1["series_names"],
        "summing_matrix": h1["summing_matrix"],
        "prediction_intervals": rec_out["prediction_intervals"],
    }
    snap7 = copy.deepcopy(p7)
    _ = evaluate_reconciliation_accuracy(p7)
    assert p7 == snap7


# ---------------------------------------------------------------------------
# 12. Round 16 Regression Tests
# ---------------------------------------------------------------------------


def test_nnls_scale_disparity_and_ill_conditioned_weights_round16() -> None:
    """Regression tests for NNLS under extreme scale disparity and ill-conditioned W."""
    s_2 = [[1.0, 1.0], [1.0, 0.0], [0.0, 1.0]]

    # 1A: OLS with extreme negative outlier on one bottom series -> exact [0.0, 10.0], kkt == 0
    ols_nn = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": s_2,
            "base_forecasts": [10.0, -1e15, 10.0],
            "method": "ols",
            "non_negative": True,
        }
    )
    assert ols_nn["reconciled_bottom"][0] == [0.0, 10.0]
    assert ols_nn["reconciled_forecasts"][0] == [10.0, 0.0, 10.0]
    assert ols_nn["non_negative_kkt_max_violation"] == 0.0

    proj_nn = project_non_negative_coherent(
        {"summing_matrix": s_2, "base_forecasts": [10.0, -1e15, 10.0]}
    )
    assert proj_nn["reconciled_bottom"][0] == [0.0, 10.0]
    assert proj_nn["kkt_max_violation"] == 0.0

    # 1B: wls_variance with zero variance on negative bottom series & large variances elsewhere
    wlsv_nn = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": s_2,
            "base_forecasts": [0.4, -1e5, 0.4],
            "method": "wls_variance",
            "base_covariance": [[1e4, 0.0, 0.0], [0.0, 0.0, 0.0], [0.0, 0.0, 1e4]],
            "non_negative": True,
        }
    )
    assert wlsv_nn["reconciled_bottom"][0] == pytest.approx([0.0, 0.4], abs=1e-13)
    assert wlsv_nn["non_negative_kkt_max_violation"] < 1e-13
    assert wlsv_nn["coherence"]["reconciled_max_incoherence"] < 1e-12

    # 1C: Ill-conditioned W = diag(1e-14, 1, 1, 1, 1) avoids normal-equation kappa squaring
    s_5 = [
        [1.0, 1.0, 1.0],
        [1.0, 1.0, 0.0],
        [1.0, 0.0, 0.0],
        [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ]
    w_5 = np.diag([1e-14, 1.0, 1.0, 1.0, 1.0])
    y_5 = np.array([10.0, 5.0, -3.0, 8.0, 4.0], dtype=np.float64)
    b_ref = _ref_nnls_projection(np.asarray(s_5, dtype=np.float64), w_5, y_5)
    assert b_ref == pytest.approx([0.0, 19.0 / 3.0, 11.0 / 3.0], abs=1e-10)

    proj_ill = project_non_negative_coherent(
        {
            "summing_matrix": s_5,
            "base_forecasts": y_5.tolist(),
            "weight_matrix": w_5.tolist(),
        }
    )
    b_ill = np.asarray(proj_ill["reconciled_bottom"][0], dtype=np.float64)
    assert np.max(np.abs(b_ill - b_ref)) < 1e-11
    assert proj_ill["kkt_max_violation"] < 1e-12
    assert proj_ill["max_incoherence"] < 1e-11

    # 1D: Direct _lawson_hanson_qp with extreme scale disparity c = [1e10, 1e-5, 0.9, 1.0]
    h_disp = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.95],
        [0.0, 0.0, 0.95, 1.0],
    ]
    c_disp = [1e10, 1e-5, 0.9, 1.0]
    b_disp, act_disp, kkt_disp = hfr._lawson_hanson_qp(h_disp, c_disp)
    assert b_disp[1] == pytest.approx(1e-5, rel=1e-10, abs=1e-14)
    assert b_disp[0] == pytest.approx(1e10, rel=1e-12)
    assert b_disp[2] == 0.0
    assert b_disp[3] == pytest.approx(1.0, abs=1e-12)
    assert act_disp == 1
    assert kkt_disp < 1e-12

    # Step-back while both 1e10 and 1e-5 variables are passive must NOT evict b[1] = 1e-5
    h_sb = [
        [1.0, 0.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.92, 0.90],
        [0.0, 0.0, 0.92, 1.0, 0.92],
        [0.0, 0.0, 0.90, 0.92, 1.0],
    ]
    c_sb = [1e10, 1e-5, 0.95, 1.0, 0.98]
    b_sb, _, kkt_sb = hfr._lawson_hanson_qp(h_sb, c_sb)
    chol_sb = np.linalg.cholesky(np.asarray(h_sb, dtype=np.float64))
    b_sb_ref, _ = optimize.nnls(
        chol_sb.T, np.linalg.solve(chol_sb, np.asarray(c_sb, dtype=np.float64))
    )
    assert b_sb[1] == pytest.approx(1e-5, rel=1e-10, abs=1e-14)
    assert np.max(np.abs(np.asarray(b_sb) - b_sb_ref)) < 1e-6
    assert kkt_sb < 1e-12


def test_wls_variance_residuals_preserves_cross_series_predictive_covariance() -> None:
    """Regression test: wls_variance with residuals uses full shrunk covariance for intervals."""
    rng = np.random.default_rng(202616)
    s_mat = np.array(
        [
            [1.0, 1.0, 1.0],
            [1.0, 1.0, 0.0],
            [1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )
    # Strongly positively correlated cross-series forecast errors
    a_factor = np.array(
        [
            [2.0, 1.0, 0.5, 0.0, 0.0],
            [1.8, 0.9, 0.4, 0.2, 0.0],
            [1.0, 0.8, 0.2, 0.1, 0.2],
            [1.0, 0.7, 0.3, 0.3, 0.1],
            [0.9, 0.6, 0.2, 0.0, 0.4],
        ],
        dtype=np.float64,
    )
    true_cov = a_factor @ a_factor.T
    chol_true = np.linalg.cholesky(true_cov)

    train_res = rng.normal(0.0, 1.0, size=(500, 5)) @ chol_true.T
    b_act = rng.uniform(20.0, 50.0, size=(4000, 3))
    y_act = b_act @ s_mat.T
    y_fc = y_act + rng.normal(0.0, 1.0, size=(4000, 5)) @ chol_true.T

    out = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": s_mat.tolist(),
            "base_forecasts": y_fc.tolist(),
            "actuals": y_act.tolist(),
            "method": "wls_variance",
            "residuals": train_res.tolist(),
            "confidence_levels": [0.95],
        }
    )

    shrunk_info = estimate_mint_shrinkage_covariance({"residuals": train_res.tolist()})
    p_mat = np.asarray(out["projection_matrix"], dtype=np.float64)
    shrunk_cov = np.asarray(shrunk_info["shrunk_covariance"], dtype=np.float64)
    expected_cov = s_mat @ p_mat @ shrunk_cov @ p_mat.T @ s_mat.T
    diag_only_cov = s_mat @ p_mat @ np.diag(np.diag(shrunk_cov)) @ p_mat.T @ s_mat.T

    got_cov = np.asarray(out["reconciled_covariance"], dtype=np.float64)
    assert np.max(np.abs(got_cov - expected_cov)) < 1e-12
    assert np.max(np.abs(got_cov - diag_only_cov)) > 1.0

    cov_95 = out["evaluation"]["interval_evaluation"]["0.95"]["empirical_coverage"]
    assert 0.93 <= cov_95 <= 0.97


def test_regularize_spd_strict_psd_check_scale_and_ordering() -> None:
    """Regression test: strict_psd_check validates raw matrix scaled to mean_diag before ridge/floor."""
    s_2 = [[1.0, 1.0], [1.0, 0.0], [0.0, 1.0]]

    # 3A: Small-scale indefinite 1e-7 matrix must be rejected (even with ridge_epsilon)
    small_indef_2 = [[1e-7, 2e-7], [2e-7, 1e-7]]
    with pytest.raises(ValueError, match="not positive semidefinite"):
        hfr._regularize_spd(small_indef_2, strict_psd_check=True)
    with pytest.raises(ValueError, match="not positive semidefinite"):
        hfr._regularize_spd(small_indef_2, ridge_epsilon=1.0, strict_psd_check=True)

    small_indef_3 = [[1e-7, 2e-7, 0.0], [2e-7, 1e-7, 0.0], [0.0, 0.0, 1e-7]]
    with pytest.raises(ValueError, match="not positive semidefinite"):
        compute_reconciliation_matrix(
            {
                "summing_matrix": s_2,
                "method": "mint_sample",
                "base_covariance": small_indef_3,
            }
        )

    # Zero-diagonal with nonzero off-diagonal must be rejected even if ridge_epsilon > 0
    with pytest.raises(ValueError, match="indefinite"):
        hfr._regularize_spd(
            [[0.0, 1e-12], [1e-12, 0.0]], ridge_epsilon=1.0, strict_psd_check=True
        )

    # 3B: Valid singular PSD matrix with min_variance_floor=1e-5 must be accepted
    valid_singular_psd = [
        [1.0, 1.0, 0.0],
        [1.0, 1.0, 0.0],
        [0.0, 0.0, 1.0],
    ]
    spd_ok = hfr._regularize_spd(
        valid_singular_psd, min_variance_floor=1e-5, strict_psd_check=True
    )
    assert spd_ok.regularization_applied is True
    assert spd_ok.ridge_added == pytest.approx(1e-5)

    rec_ok = reconcile_hierarchical_forecasts(
        {
            "summing_matrix": s_2,
            "base_forecasts": [10.0, 4.0, 7.0],
            "method": "mint_sample",
            "base_covariance": valid_singular_psd,
            "min_variance_floor": 1e-5,
        }
    )
    assert rec_ok["unbiasedness"]["is_unbiased"] is True
    assert rec_ok["coherence"]["is_coherent"] is True

    # 3C: Strongly indefinite weight_matrix with large ridge_epsilon=10.0 must be rejected
    strong_indef = [[1.0, 5.0, 0.0], [5.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    with pytest.raises(ValueError, match="not positive semidefinite"):
        hfr._regularize_spd(strong_indef, ridge_epsilon=10.0, strict_psd_check=True)
    with pytest.raises(ValueError, match="not positive semidefinite"):
        project_non_negative_coherent(
            {
                "summing_matrix": s_2,
                "base_forecasts": [10.0, -2.0, 5.0],
                "weight_matrix": strong_indef,
                "ridge_epsilon": 10.0,
            }
        )


def test_temporal_level_names_collisions_and_single_node_bottom_nodes() -> None:
    """Regression test: duplicate temporal series_names and single-node bottom_nodes validation."""
    # Temporal level_names collisions (duplicate custom labels & collision with default auto label)
    bad_temporals: list[dict[str, Any]] = [
        {
            "base_periods": 4,
            "aggregation_factors": [4, 2, 1],
            "level_names": {4: "dup", 2: "dup"},
        },
        {
            "base_periods": 4,
            "aggregation_factors": [4, 2, 1],
            "level_names": {4: "k1"},
        },
        {
            "step_durations": [15, 60],
            "level_names": {4: "step15"},
        },
    ]
    for bad_temporal in bad_temporals:
        with pytest.raises(ValueError, match="unique"):
            build_temporal_summing_matrix(bad_temporal)

    # Single-node cross-sectional early return must validate bottom_nodes == [only]
    single_ok = build_cross_sectional_summing_matrix(
        {"nodes": ["meter_0"], "bottom_nodes": ["meter_0"]}
    )
    assert single_ok["bottom_names"] == ["meter_0"]
    assert single_ok["summing_matrix"] == [[1.0]]

    for bad_bottom in [["other"], [], ["meter_0", "meter_0"], ["meter_0", "other"]]:
        with pytest.raises(ValueError):
            build_cross_sectional_summing_matrix(
                {"nodes": ["meter_0"], "bottom_nodes": bad_bottom}
            )
