"""Coherent hierarchical and temporal LEC forecast reconciliation engine.

Pure stdlib-only calculation module (dict-in / dict-out, zero DB/IO/network/time
side effects, exclusively ``math.fsum`` for floating-point accumulations) for
multi-building Local Energy Communities (LECs), multi-asset microgrids, and
multi-horizon temporal energy forecasts (e.g., 15-min -> 1h -> 4h -> 24h).

Implemented components:
1. ``build_cross_sectional_summing_matrix`` — Declarative tree and grouped-DAG
   summing matrix ``S`` in ``{0, 1}^{n x m}`` with cycle, self-loop, duplicate-edge,
   and disconnected-component detection.
2. ``build_temporal_summing_matrix`` — Temporal aggregation hierarchy summing
   matrix ``S`` (Athanasopoulos et al. 2017, THieF) for arbitrary divisor factor
   sequences (e.g., 15-min -> 1h -> 4h -> 24h).
3. ``estimate_mint_shrinkage_covariance`` — Exact Ledoit-Wolf / Schafer-Strimmer
   (2005) analytical shrinkage intensity ``lambda* in [0, 1]`` on sample residual
   correlations yielding ``W_h = (1 - lambda*) * Sigma_hat + lambda* * diag(Sigma_hat)``
   per Wickramasuriya, Athanasopoulos & Hyndman (2019, JASA), with SPD ridge
   safeguards for singular, collinear, or zero-variance residual matrices.
4. ``compute_reconciliation_matrix`` — Pure stdlib Cholesky / scaled-pivoting
   linear projections ``P`` (so ``y_tilde = S P y_hat``) for Bottom-Up (BU),
   Top-Down (AHP and PHA), OLS, WLS-Structural, WLS-Variance, MinT-Sample, and
   MinT-Shrink.
5. ``project_non_negative_coherent`` — Exact Lawson-Hanson active-set QP / NNLS
   projection solving ``min_{b >= 0} (S b - y_hat)^T W^{-1} (S b - y_hat)`` while
   preserving exact coherence ``y_agg = S_agg b`` and ``b >= 0``.
6. ``evaluate_reconciliation_accuracy`` — Exact pre- vs post-reconciliation RMSE,
   MAE, WAPE, MAPE, skill scores (RMSE/MAE/MSE), coherence diagnostics, and
   optional prediction-interval coverage evaluation.
7. ``reconcile_hierarchical_forecasts`` — Unified end-to-end dict-in / dict-out
   entrypoint supporting single-step and high-volume batch horizons (8,760h and
   35,040 15-min steps), reconciled predictive covariance
   ``Sigma_tilde = S P Sigma P^T S^T``, coherent Gaussian quantiles/intervals,
   non-negative coherent projection, and accuracy evaluation.

Units:
    All forecast, actual, and residual values are unit-consistent across the
    hierarchy (e.g., kW for power profiles or kWh for energy intervals). Variance
    and covariance entries carry squared forecast units (e.g., kW^2 or kWh^2).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

ReconciliationMethod = Literal[
    "bu",
    "td_ahp",
    "td_pha",
    "ols",
    "wls_structural",
    "wls_variance",
    "mint_sample",
    "mint_shrink",
]

_METHOD_ALIASES: dict[str, ReconciliationMethod] = {
    "bu": "bu",
    "bottom_up": "bu",
    "td_ahp": "td_ahp",
    "top_down_ahp": "td_ahp",
    "td_pha": "td_pha",
    "top_down_pha": "td_pha",
    "ols": "ols",
    "wls_structural": "wls_structural",
    "wls_s": "wls_structural",
    "wls_variance": "wls_variance",
    "wls_v": "wls_variance",
    "mint_sample": "mint_sample",
    "mint_shrink": "mint_shrink",
}

_DEFAULT_MIN_VARIANCE_FLOOR = 1e-12
_DEFAULT_SYMMETRY_TOL = 1e-8
_DEFAULT_COHERENCE_TOL = 1e-11
_DEFAULT_CHOLESKY_REL_TOL = 1e-15
_DEFAULT_LU_REL_TOL = 1e-14
_DEFAULT_ZERO_ACTUAL_TOL = 1e-12
_FLOAT_EPS = math.ulp(1.0)
_SQRT_2 = math.sqrt(2.0)
_SQRT_2PI = math.sqrt(2.0 * math.pi)


# ---------------------------------------------------------------------------
# Internal immutable structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _SummingStructure:
    summing_matrix: tuple[tuple[float, ...], ...]
    n_total: int
    n_bottom: int
    bottom_indices: tuple[int, ...]
    aggregate_indices: tuple[int, ...]
    row_supports: tuple[tuple[int, ...], ...]
    total_row_index: int | None


@dataclass(frozen=True)
class _SpdFactorization:
    matrix: list[list[float]]
    cholesky_lower: list[list[float]]
    regularization_applied: bool
    ridge_added: float


# ---------------------------------------------------------------------------
# Strict boundary validation helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, name: str = "payload") -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _as_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_min: bool = False,
    strict_max: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (got {value!r})")
    if min_value is not None:
        if strict_min and result <= min_value:
            raise ValueError(f"{name} must be > {min_value} (got {result})")
        if not strict_min and result < min_value:
            raise ValueError(f"{name} must be >= {min_value} (got {result})")
    if max_value is not None:
        if strict_max and result >= max_value:
            raise ValueError(f"{name} must be < {max_value} (got {result})")
        if not strict_max and result > max_value:
            raise ValueError(f"{name} must be <= {max_value} (got {result})")
    return result


def _as_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value} (got {value})")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value} (got {value})")
    return value


def _as_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a boolean")
    return value


def _as_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_sequence(value: Any, name: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence")
    return value


def _validate_vector(
    value: Any,
    name: str,
    *,
    expected_length: int | None = None,
    min_length: int = 1,
) -> list[float]:
    seq = _require_sequence(value, name)
    if len(seq) < min_length:
        raise ValueError(f"{name} must contain at least {min_length} element(s)")
    if expected_length is not None and len(seq) != expected_length:
        raise ValueError(f"{name} must have length {expected_length} (got {len(seq)})")
    return [_as_finite_float(item, f"{name}[{idx}]") for idx, item in enumerate(seq)]


def _validate_matrix(
    value: Any,
    name: str,
    *,
    expected_rows: int | None = None,
    expected_cols: int | None = None,
    min_rows: int = 1,
    min_cols: int = 1,
) -> list[list[float]]:
    rows_seq = _require_sequence(value, name)
    n_rows = len(rows_seq)
    if n_rows < min_rows:
        raise ValueError(f"{name} must contain at least {min_rows} row(s)")
    if expected_rows is not None and n_rows != expected_rows:
        raise ValueError(f"{name} must have {expected_rows} row(s) (got {n_rows})")
    matrix: list[list[float]] = []
    inferred_cols: int | None = expected_cols
    for r_idx, row_raw in enumerate(rows_seq):
        row_seq = _require_sequence(row_raw, f"{name}[{r_idx}]")
        n_cols = len(row_seq)
        if n_cols < min_cols:
            raise ValueError(
                f"{name}[{r_idx}] must contain at least {min_cols} column(s)"
            )
        if inferred_cols is None:
            inferred_cols = n_cols
        elif n_cols != inferred_cols:
            raise ValueError(
                f"{name}[{r_idx}] must have {inferred_cols} column(s) (got {n_cols})"
            )
        matrix.append(
            [
                _as_finite_float(item, f"{name}[{r_idx}][{c_idx}]")
                for c_idx, item in enumerate(row_seq)
            ]
        )
    return matrix


def _validate_symmetric_matrix(
    value: Any,
    name: str,
    *,
    expected_dim: int,
    require_non_negative_diag: bool = True,
) -> list[list[float]]:
    mat = _validate_matrix(
        value,
        name,
        expected_rows=expected_dim,
        expected_cols=expected_dim,
    )
    sym: list[list[float]] = [[0.0] * expected_dim for _ in range(expected_dim)]
    for i in range(expected_dim):
        diag_val = mat[i][i]
        if require_non_negative_diag and diag_val < 0.0:
            raise ValueError(
                f"{name}[{i}][{i}] diagonal entry must be >= 0 (got {diag_val})"
            )
        sym[i][i] = diag_val
        for j in range(i + 1, expected_dim):
            a_ij = mat[i][j]
            a_ji = mat[j][i]
            scale = max(1.0, abs(a_ij), abs(a_ji))
            if abs(a_ij - a_ji) > _DEFAULT_SYMMETRY_TOL * scale:
                raise ValueError(
                    f"{name} must be symmetric (mismatch at ({i}, {j}): {a_ij} vs {a_ji})"
                )
            avg = 0.5 * (a_ij + a_ji)
            sym[i][j] = avg
            sym[j][i] = avg
    return sym


def _validate_summing_matrix(
    value: Any, name: str = "summing_matrix"
) -> _SummingStructure:
    mat = _validate_matrix(value, name, min_rows=1, min_cols=1)
    n_total = len(mat)
    n_bottom = len(mat[0])
    if n_total < n_bottom:
        raise ValueError(
            f"{name} must have at least as many rows as columns (got {n_total} x {n_bottom})"
        )

    binary_rows: list[tuple[float, ...]] = []
    supports: list[tuple[int, ...]] = []
    unit_row_for_col: dict[int, int] = {}
    total_row_index: int | None = None

    for r_idx, row in enumerate(mat):
        ones: list[int] = []
        clean_row: list[float] = []
        for c_idx, val in enumerate(row):
            if val == 0.0:
                clean_row.append(0.0)
            elif val == 1.0:
                clean_row.append(1.0)
                ones.append(c_idx)
            else:
                raise ValueError(
                    f"{name}[{r_idx}][{c_idx}] must be binary 0 or 1 (got {val})"
                )
        if not ones:
            raise ValueError(f"{name} row {r_idx} cannot be all zeros")
        binary_rows.append(tuple(clean_row))
        supports.append(tuple(ones))
        if len(ones) == 1:
            col = ones[0]
            # Prefer the last occurrence so canonical [S_agg; I_m] maps bottom rows last
            unit_row_for_col[col] = r_idx
        if len(ones) == n_bottom and total_row_index is None:
            total_row_index = r_idx

    if len(unit_row_for_col) != n_bottom:
        missing_cols = [c for c in range(n_bottom) if c not in unit_row_for_col]
        raise ValueError(
            f"{name} must include a unit basis row for every bottom series "
            f"(missing bottom columns: {missing_cols})"
        )

    bottom_indices = tuple(unit_row_for_col[c] for c in range(n_bottom))
    bottom_set = set(bottom_indices)
    aggregate_indices = tuple(r for r in range(n_total) if r not in bottom_set)

    return _SummingStructure(
        summing_matrix=tuple(binary_rows),
        n_total=n_total,
        n_bottom=n_bottom,
        bottom_indices=bottom_indices,
        aggregate_indices=aggregate_indices,
        row_supports=tuple(supports),
        total_row_index=total_row_index,
    )


def _normalize_method(value: Any) -> ReconciliationMethod:
    raw = _as_non_empty_str(value, "method").strip().lower()
    canonical = _METHOD_ALIASES.get(raw)
    if canonical is None:
        valid = sorted(_METHOD_ALIASES.keys())
        raise ValueError(
            f"Unsupported reconciliation method {value!r}; expected one of {valid}"
        )
    return canonical


# ---------------------------------------------------------------------------
# Pure stdlib linear algebra primitives (math.fsum exclusively)
# ---------------------------------------------------------------------------


def _transpose(matrix: Sequence[Sequence[float]]) -> list[list[float]]:
    n_rows = len(matrix)
    n_cols = len(matrix[0])
    return [[matrix[r][c] for r in range(n_rows)] for c in range(n_cols)]


def _mat_vec(matrix: Sequence[Sequence[float]], vec: Sequence[float]) -> list[float]:
    return [
        math.fsum(a_ij * x_j for a_ij, x_j in zip(row, vec, strict=True))
        for row in matrix
    ]


def _mat_mul(
    left: Sequence[Sequence[float]],
    right: Sequence[Sequence[float]],
) -> list[list[float]]:
    right_t = _transpose(right)
    return [
        [
            math.fsum(a_ik * b_jk for a_ik, b_jk in zip(row_l, col_r, strict=True))
            for col_r in right_t
        ]
        for row_l in left
    ]


def _copy_matrix(matrix: Sequence[Sequence[float]]) -> list[list[float]]:
    return [list(row) for row in matrix]


def _cholesky(matrix: Sequence[Sequence[float]]) -> list[list[float]] | None:
    """Compute lower-triangular Cholesky factor L of SPD matrix A = L L^T.

    Returns None if A is not strictly positive definite within numerical tolerance.
    """
    n = len(matrix)
    max_diag = 0.0
    for i in range(n):
        d = matrix[i][i]
        if d > max_diag:
            max_diag = d
    if max_diag <= 0.0:
        return None
    diag_tol = _DEFAULT_CHOLESKY_REL_TOL * max_diag

    lower: list[list[float]] = [[0.0] * n for _ in range(n)]
    for i in range(n):
        row_i = lower[i]
        for j in range(i):
            row_j = lower[j]
            acc = math.fsum(row_i[k] * row_j[k] for k in range(j))
            row_i[j] = (matrix[i][j] - acc) / row_j[j]
        diag_acc = math.fsum(row_i[k] * row_i[k] for k in range(i))
        pivot = matrix[i][i] - diag_acc
        if pivot <= diag_tol or not math.isfinite(pivot):
            return None
        row_i[i] = math.sqrt(pivot)
    return lower


def _forward_substitute_vec(
    lower: Sequence[Sequence[float]], rhs: Sequence[float]
) -> list[float]:
    n = len(lower)
    y: list[float] = [0.0] * n
    for i in range(n):
        row_i = lower[i]
        acc = math.fsum(row_i[k] * y[k] for k in range(i))
        y[i] = (rhs[i] - acc) / row_i[i]
    return y


def _backward_substitute_transpose_vec(
    lower: Sequence[Sequence[float]],
    rhs: Sequence[float],
) -> list[float]:
    n = len(lower)
    x: list[float] = [0.0] * n
    for i in range(n - 1, -1, -1):
        acc = math.fsum(lower[k][i] * x[k] for k in range(i + 1, n))
        x[i] = (rhs[i] - acc) / lower[i][i]
    return x


def _cholesky_solve_vec(
    lower: Sequence[Sequence[float]], rhs: Sequence[float]
) -> list[float]:
    y = _forward_substitute_vec(lower, rhs)
    return _backward_substitute_transpose_vec(lower, y)


def _forward_substitute_mat(
    lower: Sequence[Sequence[float]],
    rhs_mat: Sequence[Sequence[float]],
) -> list[list[float]]:
    n = len(lower)
    k_cols = len(rhs_mat[0])
    out: list[list[float]] = [[0.0] * k_cols for _ in range(n)]
    for i in range(n):
        row_i = lower[i]
        diag_i = row_i[i]
        rhs_row = rhs_mat[i]
        out_row = out[i]
        for c in range(k_cols):
            acc = math.fsum(row_i[k] * out[k][c] for k in range(i))
            out_row[c] = (rhs_row[c] - acc) / diag_i
    return out


def _backward_substitute_transpose_mat(
    lower: Sequence[Sequence[float]],
    rhs_mat: Sequence[Sequence[float]],
) -> list[list[float]]:
    n = len(lower)
    k_cols = len(rhs_mat[0])
    out: list[list[float]] = [[0.0] * k_cols for _ in range(n)]
    for i in range(n - 1, -1, -1):
        diag_i = lower[i][i]
        rhs_row = rhs_mat[i]
        out_row = out[i]
        for c in range(k_cols):
            acc = math.fsum(lower[k][i] * out[k][c] for k in range(i + 1, n))
            out_row[c] = (rhs_row[c] - acc) / diag_i
    return out


def _backward_substitute_upper_mat(
    upper: Sequence[Sequence[float]],
    rhs_mat: Sequence[Sequence[float]],
) -> list[list[float]]:
    """Solve upper-triangular R X = B for X."""
    m = len(upper)
    k_cols = len(rhs_mat[0])
    out: list[list[float]] = [[0.0] * k_cols for _ in range(m)]
    for i in range(m - 1, -1, -1):
        row_i = upper[i]
        diag_i = row_i[i]
        rhs_row = rhs_mat[i]
        out_row = out[i]
        for c in range(k_cols):
            acc = math.fsum(row_i[j] * out[j][c] for j in range(i + 1, m))
            out_row[c] = (rhs_row[c] - acc) / diag_i
    return out


def _backward_substitute_upper_vec(
    upper: Sequence[Sequence[float]],
    rhs: Sequence[float],
) -> list[float]:
    """Solve upper-triangular R x = y for x."""
    m = len(upper)
    out: list[float] = [0.0] * m
    for i in range(m - 1, -1, -1):
        row_i = upper[i]
        acc = math.fsum(row_i[j] * out[j] for j in range(i + 1, m))
        out[i] = (rhs[i] - acc) / row_i[i]
    return out


def _householder_qr_reflectors(
    matrix: Sequence[Sequence[float]],
) -> tuple[list[list[float]], list[tuple[int, list[float], float]]]:
    """Compute upper-triangular R (m x m) and Householder reflectors for A (n x m, n >= m)."""
    n = len(matrix)
    m = len(matrix[0])
    r_work = [list(row) for row in matrix]
    reflectors: list[tuple[int, list[float], float]] = []

    for k in range(m):
        x_slice = [r_work[i][k] for i in range(k, n)]
        norm_x = math.sqrt(math.fsum(val * val for val in x_slice))
        if norm_x == 0.0:
            raise ValueError("Design matrix is rank-deficient during QR factorization")
        sign = 1.0 if x_slice[0] >= 0.0 else -1.0
        alpha = -sign * norm_x
        v = list(x_slice)
        v[0] = x_slice[0] - alpha
        v_norm_sq = math.fsum(val * val for val in v)
        beta = 2.0 / v_norm_sq if v_norm_sq > 0.0 else 0.0
        reflectors.append((k, v, beta))

        r_work[k][k] = alpha
        for i in range(k + 1, n):
            r_work[i][k] = 0.0
        if beta > 0.0:
            for j in range(k + 1, m):
                dot_vj = math.fsum(v[i - k] * r_work[i][j] for i in range(k, n))
                scale = beta * dot_vj
                for i in range(k, n):
                    r_work[i][j] -= scale * v[i - k]

    r_mat = [r_work[i][:m] for i in range(m)]
    return r_mat, reflectors


def _apply_reflectors_with_err(
    vec: Sequence[float],
    reflectors: Sequence[tuple[int, list[float], float]],
) -> tuple[list[float], list[float]]:
    """Apply Householder reflectors Q^T to ``vec`` with componentwise rounding error bounds."""
    n = len(vec)
    out = list(vec)
    err = [0.0] * n
    for col, v, beta in reflectors:
        if beta == 0.0:
            continue
        dot_v = math.fsum(v[i - col] * out[i] for i in range(col, n))
        abs_dot_v = math.fsum(abs(v[i - col] * out[i]) for i in range(col, n))
        err_dot_v = math.fsum(abs(v[i - col]) * err[i] for i in range(col, n))
        scale = beta * dot_v
        scale_err = beta * (err_dot_v + 4.0 * _FLOAT_EPS * abs_dot_v)
        for i in range(col, n):
            vi = v[i - col]
            if vi == 0.0:
                continue
            old_val = out[i]
            upd = scale * vi
            new_val = old_val - upd
            out[i] = new_val
            err[i] = (
                err[i]
                + abs(vi) * scale_err
                + 2.0 * _FLOAT_EPS * (abs(old_val) + abs(upd) + abs(new_val))
            )
    return out, err


def _householder_qr(
    matrix: Sequence[Sequence[float]],
) -> tuple[list[list[float]], list[list[float]]]:
    """Compute thin QR factorization A = Q R (n x m = (n x m)(m x m)) via Householder reflections.

    Avoids squaring the condition number in weighted least-squares normal equations,
    preserving O(sqrt(kappa(W))) conditioning for ill-conditioned or regularized covariances.
    """
    n = len(matrix)
    m = len(matrix[0])
    r_mat, reflectors = _householder_qr_reflectors(matrix)

    # Accumulate thin Q (n x m) in reverse reflector order
    q_mat: list[list[float]] = [
        [1.0 if i == j else 0.0 for j in range(m)] for i in range(n)
    ]
    for k, v, beta in reversed(reflectors):
        if beta == 0.0:
            continue
        for j in range(k, m):
            dot_vj = math.fsum(v[i - k] * q_mat[i][j] for i in range(k, n))
            scale = beta * dot_vj
            for i in range(k, n):
                q_mat[i][j] -= scale * v[i - k]

    return q_mat, r_mat


def _lu_solve_mat(
    matrix: Sequence[Sequence[float]],
    rhs_mat: Sequence[Sequence[float]],
) -> list[list[float]]:
    """Solve A X = B via Gaussian elimination with scaled partial pivoting."""
    n = len(matrix)
    k_cols = len(rhs_mat[0])
    aug_a = [list(row) for row in matrix]
    aug_b = [list(row) for row in rhs_mat]
    row_scales: list[float] = []
    for i in range(n):
        scale = max((abs(val) for val in aug_a[i]), default=0.0)
        if scale == 0.0:
            raise ValueError("Linear system matrix is singular (zero row)")
        row_scales.append(scale)

    for col in range(n):
        pivot_row = col
        best_ratio = abs(aug_a[col][col]) / row_scales[col]
        for r in range(col + 1, n):
            ratio = abs(aug_a[r][col]) / row_scales[r]
            if ratio > best_ratio:
                best_ratio = ratio
                pivot_row = r
        if best_ratio <= _DEFAULT_LU_REL_TOL:
            raise ValueError("Linear system matrix is singular or ill-conditioned")
        if pivot_row != col:
            aug_a[col], aug_a[pivot_row] = aug_a[pivot_row], aug_a[col]
            aug_b[col], aug_b[pivot_row] = aug_b[pivot_row], aug_b[col]
            row_scales[col], row_scales[pivot_row] = (
                row_scales[pivot_row],
                row_scales[col],
            )

        pivot_val = aug_a[col][col]
        pivot_a_row = aug_a[col]
        pivot_b_row = aug_b[col]
        for r in range(col + 1, n):
            factor = aug_a[r][col] / pivot_val
            if factor == 0.0:
                continue
            target_a = aug_a[r]
            target_a[col] = 0.0
            for j in range(col + 1, n):
                target_a[j] -= factor * pivot_a_row[j]
            target_b = aug_b[r]
            for c in range(k_cols):
                target_b[c] -= factor * pivot_b_row[c]

    sol: list[list[float]] = [[0.0] * k_cols for _ in range(n)]
    for i in range(n - 1, -1, -1):
        row_i = aug_a[i]
        diag_i = row_i[i]
        for c in range(k_cols):
            acc = math.fsum(row_i[j] * sol[j][c] for j in range(i + 1, n))
            sol[i][c] = (aug_b[i][c] - acc) / diag_i
    return sol


def _regularize_spd(
    matrix: Sequence[Sequence[float]],
    *,
    ridge_epsilon: float | None = None,
    min_variance_floor: float = _DEFAULT_MIN_VARIANCE_FLOOR,
    strict_psd_check: bool = False,
) -> _SpdFactorization:
    """Factor symmetric PSD matrix via Cholesky, adding minimal ridge if singular.

    When ``strict_psd_check=True`` (for caller-supplied covariance/weight matrices),
    matrices with genuinely negative eigenvalues beyond numerical tolerance raise
    ``ValueError`` instead of silently absorbing large indefiniteness into a ridge.
    """
    n = len(matrix)
    base = _copy_matrix(matrix)
    trace_val = math.fsum(base[i][i] for i in range(n))
    mean_diag = trace_val / float(n) if n > 0 else 0.0

    # When strict_psd_check=True, verify PSD on the raw matrix BEFORE applying
    # ridge_epsilon or min_variance_floor, scaled strictly to mean_diag.
    raw_chol: list[list[float]] | None = None
    if strict_psd_check:
        if any(base[i][i] < 0.0 for i in range(n)):
            raise ValueError("Matrix is not positive semidefinite")
        if trace_val == 0.0:
            max_abs = max((abs(val) for row in base for val in row), default=0.0)
            if max_abs > 0.0:
                raise ValueError(
                    "Matrix is indefinite (zero diagonal with non-zero off-diagonals)"
                )
        else:
            raw_chol = _cholesky(base)
            if raw_chol is None:
                psd_tol_ridge = 1e-6 * mean_diag
                psd_shifted = _copy_matrix(base)
                for i in range(n):
                    psd_shifted[i][i] += psd_tol_ridge
                if _cholesky(psd_shifted) is None:
                    raise ValueError("Matrix is not positive semidefinite")

    # Explicit user-specified ridge requested
    if ridge_epsilon is not None and ridge_epsilon > 0.0:
        shifted = _copy_matrix(base)
        for i in range(n):
            shifted[i][i] += ridge_epsilon
        chol = _cholesky(shifted)
        if chol is not None:
            return _SpdFactorization(
                matrix=shifted,
                cholesky_lower=chol,
                regularization_applied=True,
                ridge_added=ridge_epsilon,
            )

    # First try exact unregularized Cholesky
    chol = raw_chol if raw_chol is not None else _cholesky(base)
    if chol is not None:
        return _SpdFactorization(
            matrix=base,
            cholesky_lower=chol,
            regularization_applied=False,
            ridge_added=0.0,
        )

    # Handle all-zero matrix gracefully when PSD regularization is allowed
    if trace_val == 0.0:
        ridge = max(min_variance_floor, ridge_epsilon or 0.0)
        shifted = [[ridge if i == j else 0.0 for j in range(n)] for i in range(n)]
        chol_zero = _cholesky(shifted)
        if (
            chol_zero is None
        ):  # pragma: no cover - positive diagonal identity always factors
            raise ValueError("Unable to factor regularized covariance matrix")
        return _SpdFactorization(
            matrix=shifted,
            cholesky_lower=chol_zero,
            regularization_applied=True,
            ridge_added=ridge,
        )

    # Adaptive minimal diagonal ridge for singular / rank-deficient PSD matrices
    rel_ridge = 1e-10 if strict_psd_check else 1e-6
    base_ridge = max(min_variance_floor, rel_ridge * mean_diag)
    if ridge_epsilon is not None and ridge_epsilon > base_ridge:
        base_ridge = ridge_epsilon

    ridge = base_ridge
    for _ in range(60):
        shifted = _copy_matrix(base)
        for i in range(n):
            shifted[i][i] += ridge
        chol_try = _cholesky(shifted)
        if chol_try is not None:
            return _SpdFactorization(
                matrix=shifted,
                cholesky_lower=chol_try,
                regularization_applied=True,
                ridge_added=ridge,
            )
        ridge *= 10.0

    raise ValueError("Matrix could not be regularized to positive definite form")


def _solve_wls_projection_diagonal(
    summing_matrix: Sequence[Sequence[float]],
    diag_weights: Sequence[float],
) -> tuple[list[list[float]], list[list[float]]]:
    """Compute P = (S^T W^{-1} S)^{-1} S^T W^{-1} and whitened design U = W^{-1/2} S via Householder QR."""
    n = len(summing_matrix)
    m = len(summing_matrix[0])
    inv_sqrt_w = [1.0 / math.sqrt(w) for w in diag_weights]
    # U = W^{-1/2} S = Q R  =>  P = R^{-1} Q^T W^{-1/2}
    u_mat = [[summing_matrix[i][j] * inv_sqrt_w[i] for j in range(m)] for i in range(n)]
    q_mat, r_mat = _householder_qr(u_mat)
    x_mat = [[q_mat[i][j] * inv_sqrt_w[i] for j in range(m)] for i in range(n)]
    p_mat = _backward_substitute_upper_mat(r_mat, _transpose(x_mat))

    # Iterative unbiasedness refinement onto exact manifold P S = I_m for ill-conditioned W
    ps_mat = _mat_mul(p_mat, summing_matrix)
    eye_m = [[1.0 if i == j else 0.0 for j in range(m)] for i in range(m)]
    if _max_abs_diff_matrix(ps_mat, eye_m) > 1e-14:
        p_mat = _lu_solve_mat(ps_mat, p_mat)

    return p_mat, u_mat


def _solve_wls_projection_spd(
    summing_matrix: Sequence[Sequence[float]],
    chol_w: Sequence[Sequence[float]],
) -> tuple[list[list[float]], list[list[float]]]:
    """Compute P = (S^T W^{-1} S)^{-1} S^T W^{-1} and whitened design U = L_W^{-1} S via Cholesky + Householder QR."""
    m = len(summing_matrix[0])
    # U = L_W^{-1} S = Q R  =>  X = L_W^{-T} Q  =>  P = R^{-1} X^T
    u_mat = _forward_substitute_mat(chol_w, summing_matrix)
    q_mat, r_mat = _householder_qr(u_mat)
    x_mat = _backward_substitute_transpose_mat(chol_w, q_mat)
    p_mat = _backward_substitute_upper_mat(r_mat, _transpose(x_mat))

    # Iterative unbiasedness refinement onto exact manifold P S = I_m for ill-conditioned W
    ps_mat = _mat_mul(p_mat, summing_matrix)
    eye_m = [[1.0 if i == j else 0.0 for j in range(m)] for i in range(m)]
    if _max_abs_diff_matrix(ps_mat, eye_m) > 1e-14:
        p_mat = _lu_solve_mat(ps_mat, p_mat)

    return p_mat, u_mat


def _norm_ppf(p: float) -> float:
    """Exact standard normal inverse CDF Phi^{-1}(p) to ~1e-15 accuracy.

    Uses Peter Acklam's rational approximation followed by two Halley refinement
    steps against ``math.erfc`` so no third-party statistics package is needed.
    """
    if p <= 0.0 or p >= 1.0 or not math.isfinite(p):
        raise ValueError(f"Quantile probability must be strictly in (0, 1) (got {p})")
    if p == 0.5:
        return 0.0
    if p > 0.5:
        return -_norm_ppf(1.0 - p)

    # Acklam rational approximation coefficients (p < 0.5 => z < 0)
    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )

    p_low = 0.02425
    if p < p_low:
        q = math.sqrt(-2.0 * math.log(p))
        num = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q) + c[5]
        den = ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q) + 1.0
        z = num / den
    else:
        q = p - 0.5
        r = q * q
        num = (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * q
        den = (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r) + 1.0
        z = num / den

    # Two Halley refinement steps using exact lower-tail stdlib erfc (no cancellation)
    for _ in range(2):
        cdf = 0.5 * math.erfc(-z / _SQRT_2)
        err = cdf - p
        pdf = math.exp(-0.5 * z * z) / _SQRT_2PI
        if pdf == 0.0:
            break
        u = err / pdf
        z -= u / (1.0 + 0.5 * z * u)
    return z


# ---------------------------------------------------------------------------
# 1. Cross-sectional summing matrix builder (Trees & Grouped DAGs)
# ---------------------------------------------------------------------------


def build_cross_sectional_summing_matrix(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Construct summing matrix S in {0, 1}^{n x m} for a tree or grouped DAG hierarchy.

    Args:
        payload: Dict with one of:
            - ``children``: mapping ``{parent_id: [child_id, ...]}``
            - ``edges``: sequence of ``(parent, child)`` pairs or ``{"parent": ..., "child": ...}``
            - ``groups``: mapping ``{group_name: {member_id: [bottom_id, ...]}}``
              (optionally with ``include_total: bool = True`` and ``total_name: str = "total"``)
            Optional keys:
            - ``nodes``: explicit sequence of all node IDs (enforces exact node set & detects isolated nodes)
            - ``bottom_nodes``: explicit ordered sequence of bottom-level node IDs (validated against leaves)

    Returns:
        Dict with ``summing_matrix`` (n x m), ``aggregation_matrix`` ((n - m) x m),
        ``series_names``, ``aggregate_names``, ``bottom_names``, counts, indices,
        node ``levels``, ``root_names``, ``is_tree``, ``is_grouped_dag``, and ``children_map``.
    """
    data = _require_mapping(payload, "payload")

    has_children = "children" in data and data["children"] is not None
    has_edges = "edges" in data and data["edges"] is not None
    has_groups = "groups" in data and data["groups"] is not None

    mode_count = (
        (1 if has_children else 0) + (1 if has_edges else 0) + (1 if has_groups else 0)
    )
    if mode_count > 1:
        raise ValueError("Specify at most one of 'children', 'edges', or 'groups'")

    declared_nodes: list[str] | None = None
    if "nodes" in data and data["nodes"] is not None:
        raw_nodes = _require_sequence(data["nodes"], "nodes")
        if not raw_nodes:
            raise ValueError("nodes cannot be empty")
        seen_decl: set[str] = set()
        declared_nodes = []
        for idx, item in enumerate(raw_nodes):
            nid = _as_non_empty_str(item, f"nodes[{idx}]")
            if nid in seen_decl:
                raise ValueError(f"Duplicate node ID in nodes: {nid!r}")
            seen_decl.add(nid)
            declared_nodes.append(nid)

    if mode_count == 0:
        if declared_nodes is not None and len(declared_nodes) == 1:
            # Single-node trivial hierarchy
            only = declared_nodes[0]
            if "bottom_nodes" in data and data["bottom_nodes"] is not None:
                raw_bottom = _require_sequence(data["bottom_nodes"], "bottom_nodes")
                explicit_bottom_single: list[str] = []
                seen_b_single: set[str] = set()
                for idx, item in enumerate(raw_bottom):
                    bid = _as_non_empty_str(item, f"bottom_nodes[{idx}]")
                    if bid in seen_b_single:
                        raise ValueError(f"Duplicate node ID in bottom_nodes: {bid!r}")
                    seen_b_single.add(bid)
                    explicit_bottom_single.append(bid)
                if explicit_bottom_single != [only]:
                    raise ValueError(
                        "bottom_nodes must match the exact set of leaf nodes in the hierarchy "
                        f"(expected {[only]}, got {explicit_bottom_single})"
                    )
            return {
                "summing_matrix": [[1.0]],
                "aggregation_matrix": [],
                "series_names": [only],
                "aggregate_names": [],
                "bottom_names": [only],
                "n_total": 1,
                "n_aggregate": 0,
                "n_bottom": 1,
                "aggregate_indices": [],
                "bottom_indices": [0],
                "levels": {only: 0},
                "root_names": [only],
                "is_tree": True,
                "is_grouped_dag": False,
                "children_map": {only: []},
            }
        raise ValueError(
            "Provide 'children', 'edges', or 'groups' to define the hierarchy"
        )

    node_order: list[str] = list(declared_nodes) if declared_nodes is not None else []
    node_set: set[str] = set(node_order)
    edges_list: list[tuple[str, str]] = []
    seen_edges: set[tuple[str, str]] = set()

    def _register_node(nid: str) -> None:
        if declared_nodes is not None:
            if nid not in node_set:
                raise ValueError(f"Edge references undeclared node {nid!r}")
        elif nid not in node_set:
            node_set.add(nid)
            node_order.append(nid)

    def _add_edge(parent: str, child: str) -> None:
        if parent == child:
            raise ValueError(f"Self-loop detected on node {parent!r}")
        _register_node(parent)
        _register_node(child)
        edge = (parent, child)
        if edge in seen_edges:
            raise ValueError(f"Duplicate edge detected: {parent!r} -> {child!r}")
        seen_edges.add(edge)
        edges_list.append(edge)

    if has_children:
        children_raw = _require_mapping(data["children"], "children")
        if not children_raw:
            raise ValueError("children mapping cannot be empty")
        for parent_raw, child_seq_raw in children_raw.items():
            parent = _as_non_empty_str(parent_raw, "children key")
            _register_node(parent)
            child_seq = _require_sequence(child_seq_raw, f"children[{parent!r}]")
            for c_idx, child_raw in enumerate(child_seq):
                child = _as_non_empty_str(child_raw, f"children[{parent!r}][{c_idx}]")
                _add_edge(parent, child)
    elif has_edges:
        edges_raw = _require_sequence(data["edges"], "edges")
        if not edges_raw:
            raise ValueError("edges sequence cannot be empty")
        for idx, entry in enumerate(edges_raw):
            if isinstance(entry, Mapping):
                parent = _as_non_empty_str(entry.get("parent"), f"edges[{idx}].parent")
                child = _as_non_empty_str(entry.get("child"), f"edges[{idx}].child")
            else:
                pair = _require_sequence(entry, f"edges[{idx}]")
                if len(pair) != 2:
                    raise ValueError(f"edges[{idx}] must have length 2 (parent, child)")
                parent = _as_non_empty_str(pair[0], f"edges[{idx}][0]")
                child = _as_non_empty_str(pair[1], f"edges[{idx}][1]")
            _add_edge(parent, child)
    else:
        groups_raw = _require_mapping(data["groups"], "groups")
        if not groups_raw:
            raise ValueError("groups mapping cannot be empty")
        include_total = _as_bool(data.get("include_total", True), "include_total")
        total_name = _as_non_empty_str(data.get("total_name", "total"), "total_name")
        if include_total:
            _register_node(total_name)
        for grp_key_raw, members_raw in groups_raw.items():
            grp_key = _as_non_empty_str(grp_key_raw, "groups key")
            members_map = _require_mapping(members_raw, f"groups[{grp_key!r}]")
            if not members_map:
                raise ValueError(f"groups[{grp_key!r}] cannot be empty")
            for member_raw, bottom_seq_raw in members_map.items():
                member = _as_non_empty_str(member_raw, f"groups[{grp_key!r}] key")
                if include_total and member == total_name:
                    raise ValueError(
                        f"Group member name collides with total_name {total_name!r}"
                    )
                if include_total:
                    _add_edge(total_name, member)
                bottom_seq = _require_sequence(
                    bottom_seq_raw, f"groups[{grp_key!r}][{member!r}]"
                )
                if not bottom_seq:
                    raise ValueError(
                        f"groups[{grp_key!r}][{member!r}] must contain at least one bottom node"
                    )
                for b_idx, bottom_raw in enumerate(bottom_seq):
                    bottom = _as_non_empty_str(
                        bottom_raw, f"groups[{grp_key!r}][{member!r}][{b_idx}]"
                    )
                    _add_edge(member, bottom)

    if not node_order:
        raise ValueError("Hierarchy contains no nodes")

    # Build adjacency lists and degrees
    children_map: dict[str, list[str]] = {nid: [] for nid in node_order}
    parents_map: dict[str, list[str]] = {nid: [] for nid in node_order}
    in_degree: dict[str, int] = {nid: 0 for nid in node_order}
    for parent, child in edges_list:
        children_map[parent].append(child)
        parents_map[child].append(parent)
        in_degree[child] += 1

    # Weakly-connected component check (reject disconnected / isolated nodes when n > 1)
    if len(node_order) > 1:
        visited_undirected: set[str] = {node_order[0]}
        stack: list[str] = [node_order[0]]
        while stack:
            curr = stack.pop()
            for nbr in children_map[curr]:
                if nbr not in visited_undirected:
                    visited_undirected.add(nbr)
                    stack.append(nbr)
            for nbr in parents_map[curr]:
                if nbr not in visited_undirected:
                    visited_undirected.add(nbr)
                    stack.append(nbr)
        if len(visited_undirected) != len(node_order):
            missing = [nid for nid in node_order if nid not in visited_undirected]
            raise ValueError(
                f"Hierarchy graph is disconnected (unreachable nodes from {node_order[0]!r}: {missing})"
            )

    # Topological sort (Kahn's algorithm) for cycle detection & level computation
    rem_in_deg = dict(in_degree)
    queue: list[str] = [nid for nid in node_order if rem_in_deg[nid] == 0]
    topo_order: list[str] = []
    q_head = 0
    while q_head < len(queue):
        curr = queue[q_head]
        q_head += 1
        topo_order.append(curr)
        for child in children_map[curr]:
            rem_in_deg[child] -= 1
            if rem_in_deg[child] == 0:
                queue.append(child)

    if len(topo_order) != len(node_order):
        raise ValueError("Hierarchy graph contains a cycle")

    # Compute node levels (longest path from any root)
    levels: dict[str, int] = {nid: 0 for nid in node_order}
    for nid in topo_order:
        lvl = levels[nid]
        for child in children_map[nid]:
            if lvl + 1 > levels[child]:
                levels[child] = lvl + 1

    root_names = [nid for nid in node_order if in_degree[nid] == 0]
    inferred_bottom = [nid for nid in node_order if not children_map[nid]]
    if not inferred_bottom:
        raise ValueError("Hierarchy must contain at least one bottom-level leaf node")

    if "bottom_nodes" in data and data["bottom_nodes"] is not None:
        raw_bottom = _require_sequence(data["bottom_nodes"], "bottom_nodes")
        explicit_bottom: list[str] = []
        seen_b: set[str] = set()
        for idx, item in enumerate(raw_bottom):
            bid = _as_non_empty_str(item, f"bottom_nodes[{idx}]")
            if bid in seen_b:
                raise ValueError(f"Duplicate node ID in bottom_nodes: {bid!r}")
            seen_b.add(bid)
            explicit_bottom.append(bid)
        if set(explicit_bottom) != set(inferred_bottom):
            raise ValueError(
                "bottom_nodes must match the exact set of leaf nodes in the hierarchy "
                f"(expected {inferred_bottom}, got {explicit_bottom})"
            )
        bottom_names = explicit_bottom
    else:
        bottom_names = inferred_bottom

    bottom_set = set(bottom_names)
    # Order aggregates top-down (topological order preserves root/parent-first order)
    aggregate_names = [nid for nid in topo_order if nid not in bottom_set]
    series_names = aggregate_names + bottom_names

    # Reachable bottom nodes via reverse topological DP
    reachable_leaves: dict[str, set[str]] = {}
    for nid in reversed(topo_order):
        if nid in bottom_set:
            reachable_leaves[nid] = {nid}
        else:
            leaves: set[str] = set()
            for child in children_map[nid]:
                leaves.update(reachable_leaves[child])
            reachable_leaves[nid] = leaves

    bottom_pos = {bid: idx for idx, bid in enumerate(bottom_names)}
    n_bottom = len(bottom_names)
    n_agg = len(aggregate_names)
    n_total = n_agg + n_bottom

    agg_matrix: list[list[float]] = []
    for aid in aggregate_names:
        row = [0.0] * n_bottom
        for bid in reachable_leaves[aid]:
            row[bottom_pos[bid]] = 1.0
        agg_matrix.append(row)

    bottom_eye: list[list[float]] = [
        [1.0 if r == c else 0.0 for c in range(n_bottom)] for r in range(n_bottom)
    ]
    summing_matrix = agg_matrix + bottom_eye

    is_tree = len(root_names) == 1 and all(
        in_degree[nid] == (0 if nid == root_names[0] else 1) for nid in node_order
    )

    return {
        "summing_matrix": summing_matrix,
        "aggregation_matrix": agg_matrix,
        "series_names": series_names,
        "aggregate_names": aggregate_names,
        "bottom_names": bottom_names,
        "n_total": n_total,
        "n_aggregate": n_agg,
        "n_bottom": n_bottom,
        "aggregate_indices": list(range(n_agg)),
        "bottom_indices": list(range(n_agg, n_total)),
        "levels": levels,
        "root_names": root_names,
        "is_tree": is_tree,
        "is_grouped_dag": not is_tree,
        "children_map": {nid: list(children_map[nid]) for nid in node_order},
    }


# ---------------------------------------------------------------------------
# 2. Temporal summing matrix builder (THieF)
# ---------------------------------------------------------------------------


def build_temporal_summing_matrix(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Construct temporal aggregation summing matrix S in {0, 1}^{n x m}.

    Supports either ``base_periods`` + ``aggregation_factors`` (e.g., ``base_periods=96``,
    ``aggregation_factors=[96, 16, 4, 1]`` for 24h / 4h / 1h / 15-min) or
    ``step_durations`` (e.g., ``[15, 60, 240, 1440]`` minutes with optional
    ``horizon_duration``).

    Args:
        payload: Dict defining temporal granularity levels and optional
            ``level_names: Mapping[int, str]`` and ``strict_nesting: bool = False``.

    Returns:
        Dict with ``summing_matrix``, ``aggregation_matrix``, ``series_names``,
        ``aggregate_names``, ``bottom_names``, counts, indices, ``base_periods``,
        ``aggregation_factors`` (sorted descending), ``level_sizes``, and ``level_slices``.
    """
    data = _require_mapping(payload, "payload")
    strict_nesting = _as_bool(data.get("strict_nesting", False), "strict_nesting")

    has_factors = (
        "aggregation_factors" in data and data["aggregation_factors"] is not None
    )
    has_durations = "step_durations" in data and data["step_durations"] is not None
    if has_factors and has_durations:
        raise ValueError(
            "Specify either 'aggregation_factors' or 'step_durations', not both"
        )
    if not has_factors and not has_durations:
        raise ValueError(
            "Provide either 'aggregation_factors' (with 'base_periods') or 'step_durations'"
        )

    auto_labels: dict[int, str] = {}
    if has_durations:
        dur_seq = _require_sequence(data["step_durations"], "step_durations")
        if not dur_seq:
            raise ValueError("step_durations cannot be empty")
        durations = [
            _as_int(item, f"step_durations[{idx}]", min_value=1)
            for idx, item in enumerate(dur_seq)
        ]
        if len(set(durations)) != len(durations):
            raise ValueError("step_durations must not contain duplicates")
        base_dur = min(durations)
        horizon_dur = (
            _as_int(data["horizon_duration"], "horizon_duration", min_value=base_dur)
            if data.get("horizon_duration") is not None
            else max(durations)
        )
        if horizon_dur % base_dur != 0:
            raise ValueError(
                f"horizon_duration ({horizon_dur}) must be an exact multiple of base step ({base_dur})"
            )
        base_periods = horizon_dur // base_dur
        factors: list[int] = []
        for d_val in durations:
            if d_val % base_dur != 0:
                raise ValueError(
                    f"step duration {d_val} must be an exact multiple of base step {base_dur}"
                )
            if horizon_dur % d_val != 0:
                raise ValueError(
                    f"step duration {d_val} must cleanly divide horizon_duration {horizon_dur}"
                )
            k_val = d_val // base_dur
            factors.append(k_val)
            auto_labels[k_val] = f"step{d_val}"
    else:
        base_periods = _as_int(data.get("base_periods"), "base_periods", min_value=1)
        fac_seq = _require_sequence(data["aggregation_factors"], "aggregation_factors")
        if not fac_seq:
            raise ValueError("aggregation_factors cannot be empty")
        factors = [
            _as_int(
                item, f"aggregation_factors[{idx}]", min_value=1, max_value=base_periods
            )
            for idx, item in enumerate(fac_seq)
        ]
        if len(set(factors)) != len(factors):
            raise ValueError("aggregation_factors must not contain duplicates")
        for k_val in factors:
            if base_periods % k_val != 0:
                raise ValueError(
                    f"aggregation factor {k_val} must cleanly divide base_periods ({base_periods})"
                )

    if 1 not in factors:
        raise ValueError("Temporal hierarchy must include base aggregation factor 1")

    factors_sorted = sorted(factors, reverse=True)
    if strict_nesting:
        for idx in range(len(factors_sorted) - 1):
            coarser = factors_sorted[idx]
            finer = factors_sorted[idx + 1]
            if coarser % finer != 0:
                raise ValueError(
                    f"strict_nesting requires {coarser} to be divisible by {finer}"
                )

    custom_labels: dict[int, str] = {}
    if data.get("level_names") is not None:
        raw_labels = _require_mapping(data["level_names"], "level_names")
        for k_raw, label_raw in raw_labels.items():
            k_int = _as_int(k_raw, "level_names key", min_value=1)
            custom_labels[k_int] = _as_non_empty_str(label_raw, f"level_names[{k_int}]")

    aggregate_names: list[str] = []
    agg_matrix: list[list[float]] = []
    level_sizes: dict[int, int] = {}
    level_slices: dict[int, tuple[int, int]] = {}

    cursor = 0
    for k_val in factors_sorted:
        n_blocks = base_periods // k_val
        level_sizes[k_val] = n_blocks
        level_slices[k_val] = (cursor, cursor + n_blocks)
        label = custom_labels.get(k_val, auto_labels.get(k_val, f"k{k_val}"))
        if k_val > 1:
            for block in range(n_blocks):
                row = [0.0] * base_periods
                start = block * k_val
                for col in range(start, start + k_val):
                    row[col] = 1.0
                agg_matrix.append(row)
                aggregate_names.append(f"{label}_{block}")
        cursor += n_blocks

    bottom_label = custom_labels.get(1, auto_labels.get(1, "k1"))
    bottom_names = [f"{bottom_label}_{idx}" for idx in range(base_periods)]
    series_names = aggregate_names + bottom_names
    if len(set(series_names)) != len(series_names):
        raise ValueError(
            "Temporal hierarchy series_names must be unique (check 'level_names' for collisions)"
        )
    bottom_eye = [
        [1.0 if r == c else 0.0 for c in range(base_periods)]
        for r in range(base_periods)
    ]

    n_agg = len(aggregate_names)
    n_bottom = base_periods
    n_total = n_agg + n_bottom

    return {
        "summing_matrix": agg_matrix + bottom_eye,
        "aggregation_matrix": agg_matrix,
        "series_names": series_names,
        "aggregate_names": aggregate_names,
        "bottom_names": bottom_names,
        "n_total": n_total,
        "n_aggregate": n_agg,
        "n_bottom": n_bottom,
        "aggregate_indices": list(range(n_agg)),
        "bottom_indices": list(range(n_agg, n_total)),
        "base_periods": base_periods,
        "aggregation_factors": factors_sorted,
        "level_sizes": level_sizes,
        "level_slices": {k: list(bounds) for k, bounds in level_slices.items()},
    }


# ---------------------------------------------------------------------------
# 3. MinT Shrinkage covariance estimator (Wickramasuriya et al. 2019 / Schafer-Strimmer 2005)
# ---------------------------------------------------------------------------


def _compute_sample_covariance_from_residuals(
    residuals: Sequence[Sequence[float]],
    *,
    center_residuals: bool,
) -> tuple[list[list[float]], list[list[float]], float]:
    """Compute sample covariance Sigma_hat and centered/uncentered residual matrix Z.

    Returns ``(sigma_hat, z_mat, denom)`` where ``sigma_hat = Z^T Z / denom``.
    """
    n_obs = len(residuals)
    n_series = len(residuals[0])
    if center_residuals:
        if n_obs < 2:
            raise ValueError(
                "At least 2 residual observations are required when centering"
            )
        is_constant = [
            all(residuals[t][j] == residuals[0][j] for t in range(1, n_obs))
            for j in range(n_series)
        ]
        means = [
            residuals[0][j]
            if is_constant[j]
            else math.fsum(residuals[t][j] for t in range(n_obs)) / float(n_obs)
            for j in range(n_series)
        ]
        z_mat = [
            [
                0.0 if is_constant[j] else residuals[t][j] - means[j]
                for j in range(n_series)
            ]
            for t in range(n_obs)
        ]
        denom = float(n_obs - 1)
    else:
        z_mat = [list(row) for row in residuals]
        denom = float(n_obs)

    sigma_hat: list[list[float]] = [[0.0] * n_series for _ in range(n_series)]
    for i in range(n_series):
        for j in range(i, n_series):
            val = math.fsum(z_mat[t][i] * z_mat[t][j] for t in range(n_obs)) / denom
            sigma_hat[i][j] = val
            sigma_hat[j][i] = val
    return sigma_hat, z_mat, denom


def estimate_mint_shrinkage_covariance(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Estimate MinT-Shrink covariance with exact Schafer-Strimmer analytical lambda*.

    Computes:
        ``W_shrink = (1 - lambda*) * Sigma_hat + lambda* * diag(Sigma_hat)``
    where ``lambda* in [0, 1]`` is the exact Ledoit-Wolf / Schafer-Strimmer (2005)
    shrinkage intensity on the sample residual correlation matrix:
        ``lambda* = clip_{[0, 1]}( sum_{i != j} Var_hat(r_ij) / sum_{i != j} r_ij^2 )``.

    Args:
        payload: Dict containing:
            - ``residuals``: 2D matrix of shape ``(T, n)`` (forecast errors ``y - y_hat``, ``T >= 2``).
            - ``center_residuals``: bool (default ``False``, matching Wickramasuriya et al. 2019
              zero-mean forecast residual assumption; set ``True`` for centered Schafer-Strimmer 2005).
            - ``min_variance_floor``: float > 0 (default ``1e-12``) for SPD safeguard on zero-variance series.
            - ``ridge_epsilon``: optional float >= 0 explicit diagonal ridge.

    Returns:
        Dict with ``sample_covariance``, ``sample_correlation``, ``sample_variances``,
        ``shrinkage_intensity`` (``lambda*``), ``shrunk_covariance``, ``regularized_covariance``,
        ``regularization_applied``, ``ridge_added``, ``n_observations``, ``n_series``,
        and ``zero_variance_indices``.
    """
    data = _require_mapping(payload, "payload")
    residuals = _validate_matrix(
        data.get("residuals"), "residuals", min_rows=2, min_cols=1
    )
    center_residuals = _as_bool(data.get("center_residuals", False), "center_residuals")
    min_variance_floor = _as_finite_float(
        data.get("min_variance_floor", _DEFAULT_MIN_VARIANCE_FLOOR),
        "min_variance_floor",
        min_value=0.0,
        strict_min=True,
    )
    ridge_epsilon: float | None = None
    if data.get("ridge_epsilon") is not None:
        ridge_epsilon = _as_finite_float(
            data["ridge_epsilon"], "ridge_epsilon", min_value=0.0
        )

    n_obs = len(residuals)
    n_series = len(residuals[0])
    sigma_hat, z_mat, _ = _compute_sample_covariance_from_residuals(
        residuals, center_residuals=center_residuals
    )
    variances = [max(0.0, sigma_hat[i][i]) for i in range(n_series)]
    zero_var_indices = [i for i, v in enumerate(variances) if v == 0.0]
    inv_stds = [1.0 / math.sqrt(v) if v > 0.0 else 0.0 for v in variances]

    # Standardized residuals z_tilde[t][i] = z[t][i] / sqrt(sigma_hat[i][i])
    z_tilde = [
        [z_mat[t][i] * inv_stds[i] for i in range(n_series)] for t in range(n_obs)
    ]

    sample_corr: list[list[float]] = [
        [1.0 if i == j else 0.0 for j in range(n_series)] for i in range(n_series)
    ]

    var_r_terms: list[float] = []
    sq_r_terms: list[float] = []
    t_float = float(n_obs)
    # Exact variance scaling factor:
    # - center_residuals=False (Wickramasuriya 2019 / hts):
    #     r_ij = (1/T) sum_t w_t,  Var_hat(r_ij) = (1 / (T*(T-1))) sum_t (w_t - r_ij)^2
    # - center_residuals=True (Schafer-Strimmer 2005):
    #     r_ij = (1/(T-1)) sum_t w_t = (T/(T-1)) w_bar,
    #     Var_hat(r_ij) = (T / (T-1)^3) sum_t (w_t - w_bar)^2
    var_scale = (
        t_float / ((t_float - 1.0) ** 3)
        if center_residuals
        else 1.0 / (t_float * (t_float - 1.0))
    )

    for i in range(n_series):
        if variances[i] == 0.0:
            continue
        for j in range(i + 1, n_series):
            if variances[j] == 0.0:
                continue
            w_series = [z_tilde[t][i] * z_tilde[t][j] for t in range(n_obs)]
            w_bar = math.fsum(w_series) / t_float
            r_ij = (t_float / (t_float - 1.0)) * w_bar if center_residuals else w_bar
            # Clamp tiny numerical overshoot beyond [-1, 1]
            r_ij = max(-1.0, min(1.0, r_ij))
            sample_corr[i][j] = r_ij
            sample_corr[j][i] = r_ij

            ss_w = math.fsum((w_val - w_bar) * (w_val - w_bar) for w_val in w_series)
            var_r_ij = var_scale * ss_w
            # Both (i, j) and (j, i) contribute equally; factor of 2 cancels in ratio
            var_r_terms.append(var_r_ij)
            sq_r_terms.append(r_ij * r_ij)

    denom_r = math.fsum(sq_r_terms)
    numer_r = math.fsum(var_r_terms)
    if denom_r <= 0.0:
        lambda_star = 1.0
    else:
        lambda_star = max(0.0, min(1.0, numer_r / denom_r))

    one_minus_lam = 1.0 - lambda_star
    shrunk_cov: list[list[float]] = [[0.0] * n_series for _ in range(n_series)]
    for i in range(n_series):
        shrunk_cov[i][i] = sigma_hat[i][i]
        for j in range(i + 1, n_series):
            val = one_minus_lam * sigma_hat[i][j]
            shrunk_cov[i][j] = val
            shrunk_cov[j][i] = val

    spd = _regularize_spd(
        shrunk_cov,
        ridge_epsilon=ridge_epsilon,
        min_variance_floor=min_variance_floor,
        strict_psd_check=False,
    )

    return {
        "sample_covariance": sigma_hat,
        "sample_correlation": sample_corr,
        "sample_variances": variances,
        "shrinkage_intensity": lambda_star,
        "shrunk_covariance": shrunk_cov,
        "regularized_covariance": spd.matrix,
        "regularization_applied": spd.regularization_applied,
        "ridge_added": spd.ridge_added,
        "n_observations": n_obs,
        "n_series": n_series,
        "zero_variance_indices": zero_var_indices,
    }


# ---------------------------------------------------------------------------
# 4. Canonical reconciliation projection matrix builder
# ---------------------------------------------------------------------------


def _compute_top_down_proportions(
    *,
    method: Literal["td_ahp", "td_pha"],
    structure: _SummingStructure,
    historical_actuals: Any,
    historical_bottom_actuals: Any,
) -> list[float]:
    if structure.total_row_index is None:
        raise ValueError(
            "Top-down reconciliation requires a single total root row aggregating all bottom series"
        )
    if historical_actuals is not None and historical_bottom_actuals is not None:
        raise ValueError(
            "Specify either 'historical_actuals' or 'historical_bottom_actuals', not both"
        )
    if historical_actuals is None and historical_bottom_actuals is None:
        raise ValueError(
            f"Method {method!r} requires 'historical_actuals' or 'historical_bottom_actuals'"
        )

    m = structure.n_bottom
    if historical_bottom_actuals is not None:
        bottom_mat = _validate_matrix(
            historical_bottom_actuals,
            "historical_bottom_actuals",
            expected_cols=m,
            min_rows=1,
        )
        totals = [math.fsum(row) for row in bottom_mat]
    else:
        full_mat = _validate_matrix(
            historical_actuals,
            "historical_actuals",
            expected_cols=structure.n_total,
            min_rows=1,
        )
        bottom_mat = [
            [row[b_idx] for b_idx in structure.bottom_indices] for row in full_mat
        ]
        totals = [row[structure.total_row_index] for row in full_mat]
        # Verify historical actuals are coherent at the total level
        for t_idx, (tot_val, b_row) in enumerate(zip(totals, bottom_mat, strict=True)):
            b_sum = math.fsum(b_row)
            scale = max(1.0, abs(tot_val), abs(b_sum))
            if abs(tot_val - b_sum) > 1e-6 * scale:
                raise ValueError(
                    f"historical_actuals[{t_idx}] total ({tot_val}) is incoherent "
                    f"with bottom sum ({b_sum})"
                )

    n_obs = len(bottom_mat)
    if method == "td_ahp":
        for t_idx, tot_val in enumerate(totals):
            if abs(tot_val) <= _DEFAULT_ZERO_ACTUAL_TOL:
                raise ValueError(
                    f"td_ahp requires non-zero historical total at index {t_idx} (got {tot_val})"
                )
        proportions = [
            math.fsum(bottom_mat[t][j] / totals[t] for t in range(n_obs)) / float(n_obs)
            for j in range(m)
        ]
    else:
        total_sum = math.fsum(totals)
        if abs(total_sum) <= _DEFAULT_ZERO_ACTUAL_TOL:
            raise ValueError(
                f"td_pha requires non-zero sum of historical totals (got {total_sum})"
            )
        proportions = [
            math.fsum(bottom_mat[t][j] for t in range(n_obs)) / total_sum
            for j in range(m)
        ]
    return proportions


def _max_abs_diff_matrix(
    left: Sequence[Sequence[float]],
    right: Sequence[Sequence[float]],
) -> float:
    max_err = 0.0
    for row_l, row_r in zip(left, right, strict=True):
        for a, b in zip(row_l, row_r, strict=True):
            diff = abs(a - b)
            if diff > max_err:
                max_err = diff
    return max_err


def _compute_projection_internals(
    *,
    structure: _SummingStructure,
    method: ReconciliationMethod,
    residuals: list[list[float]] | None,
    base_covariance: list[list[float]] | None,
    historical_actuals: Any,
    historical_bottom_actuals: Any,
    center_residuals: bool,
    ridge_epsilon: float | None,
    min_variance_floor: float,
) -> dict[str, Any]:
    s_mat = structure.summing_matrix
    n = structure.n_total
    m = structure.n_bottom

    weight_matrix: list[list[float]] | None = None
    weight_chol: list[list[float]] | None = None
    weight_diag: list[float] | None = None
    shrinkage_intensity: float | None = None
    proportions: list[float] | None = None
    regularization_applied = False
    ridge_added = 0.0
    u_mat: list[list[float]] | None = None
    estimated_base_cov: list[list[float]] | None = None

    if method == "bu":
        p_mat: list[list[float]] = [[0.0] * n for _ in range(m)]
        for j, row_idx in enumerate(structure.bottom_indices):
            p_mat[j][row_idx] = 1.0
    elif method in ("td_ahp", "td_pha"):
        proportions = _compute_top_down_proportions(
            method=method,
            structure=structure,
            historical_actuals=historical_actuals,
            historical_bottom_actuals=historical_bottom_actuals,
        )
        assert structure.total_row_index is not None
        p_mat = [[0.0] * n for _ in range(m)]
        for j in range(m):
            p_mat[j][structure.total_row_index] = proportions[j]
    elif method == "ols":
        weight_diag = [1.0] * n
        weight_matrix = [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
        p_mat, u_mat = _solve_wls_projection_diagonal(s_mat, weight_diag)
    elif method == "wls_structural":
        weight_diag = [float(len(structure.row_supports[i])) for i in range(n)]
        weight_matrix = [
            [weight_diag[i] if i == j else 0.0 for j in range(n)] for i in range(n)
        ]
        p_mat, u_mat = _solve_wls_projection_diagonal(s_mat, weight_diag)
    elif method == "wls_variance":
        if residuals is not None:
            sigma_hat, _, _ = _compute_sample_covariance_from_residuals(
                residuals, center_residuals=center_residuals
            )
            raw_vars = [max(0.0, sigma_hat[i][i]) for i in range(n)]
        elif base_covariance is not None:
            raw_vars = [max(0.0, base_covariance[i][i]) for i in range(n)]
        else:
            raise ValueError("wls_variance requires 'residuals' or 'base_covariance'")

        max_var = max(raw_vars, default=0.0)
        floor_val = (
            max(min_variance_floor, 1e-8 * max_var)
            if max_var > 0.0
            else min_variance_floor
        )
        if ridge_epsilon is not None and ridge_epsilon > 0.0:
            weight_diag = [v + ridge_epsilon for v in raw_vars]
            regularization_applied = True
            ridge_added = ridge_epsilon
        else:
            weight_diag = []
            for v in raw_vars:
                if v < floor_val:
                    weight_diag.append(floor_val)
                    regularization_applied = True
                    ridge_added = max(ridge_added, floor_val - v)
                else:
                    weight_diag.append(v)
        weight_matrix = [
            [weight_diag[i] if i == j else 0.0 for j in range(n)] for i in range(n)
        ]
        p_mat, u_mat = _solve_wls_projection_diagonal(s_mat, weight_diag)
    elif method == "mint_sample":
        if residuals is not None:
            sigma_hat, _, _ = _compute_sample_covariance_from_residuals(
                residuals, center_residuals=center_residuals
            )
            spd = _regularize_spd(
                sigma_hat,
                ridge_epsilon=ridge_epsilon,
                min_variance_floor=min_variance_floor,
                strict_psd_check=False,
            )
            estimated_base_cov = sigma_hat
        elif base_covariance is not None:
            spd = _regularize_spd(
                base_covariance,
                ridge_epsilon=ridge_epsilon,
                min_variance_floor=min_variance_floor,
                strict_psd_check=True,
            )
            estimated_base_cov = base_covariance
        else:
            raise ValueError("mint_sample requires 'residuals' or 'base_covariance'")
        weight_matrix = spd.matrix
        weight_chol = spd.cholesky_lower
        regularization_applied = spd.regularization_applied
        ridge_added = spd.ridge_added
        p_mat, u_mat = _solve_wls_projection_spd(s_mat, weight_chol)
    else:  # mint_shrink
        if residuals is None:
            raise ValueError("mint_shrink requires 'residuals' (T >= 2 observations)")
        shrink_res = estimate_mint_shrinkage_covariance(
            {
                "residuals": residuals,
                "center_residuals": center_residuals,
                "min_variance_floor": min_variance_floor,
                "ridge_epsilon": ridge_epsilon,
            }
        )
        shrinkage_intensity = float(shrink_res["shrinkage_intensity"])
        weight_matrix = shrink_res["regularized_covariance"]
        estimated_base_cov = shrink_res["shrunk_covariance"]
        regularization_applied = bool(shrink_res["regularization_applied"])
        ridge_added = float(shrink_res["ridge_added"])
        chol_w = _cholesky(weight_matrix)
        if (
            chol_w is None
        ):  # pragma: no cover - regularized_covariance is guaranteed SPD
            raise ValueError("Failed to factor shrunk covariance matrix")
        weight_chol = chol_w
        p_mat, u_mat = _solve_wls_projection_spd(s_mat, weight_chol)

    # Reconciliation matrix M = S P (n x n)
    sp_mat = _mat_mul(s_mat, p_mat)
    # Unbiasedness check: ||S P S - S||_inf and ||P S - I_m||_inf
    ps_mat = _mat_mul(p_mat, s_mat)
    eye_m = [[1.0 if i == j else 0.0 for j in range(m)] for i in range(m)]
    unbiasedness_error = _max_abs_diff_matrix(ps_mat, eye_m)
    sps_mat = _mat_mul(sp_mat, s_mat)
    sps_error = _max_abs_diff_matrix(sps_mat, s_mat)
    # Idempotence check: ||(S P)^2 - S P||_inf
    sp_sq = _mat_mul(sp_mat, sp_mat)
    idempotence_error = _max_abs_diff_matrix(sp_sq, sp_mat)
    is_unbiased = unbiasedness_error <= _DEFAULT_COHERENCE_TOL

    return {
        "method": method,
        "projection_matrix": p_mat,
        "reconciliation_matrix": sp_mat,
        "weight_matrix": weight_matrix,
        "weight_chol": weight_chol,
        "weight_diag": weight_diag,
        "u_mat": u_mat,
        "estimated_base_cov": estimated_base_cov,
        "shrinkage_intensity": shrinkage_intensity,
        "proportions": proportions,
        "is_unbiased": is_unbiased,
        "unbiasedness_error": unbiasedness_error,
        "sps_error": sps_error,
        "idempotence_error": idempotence_error,
        "regularization_applied": regularization_applied,
        "ridge_added": ridge_added,
    }


def compute_reconciliation_matrix(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Compute the canonical linear reconciliation projection matrix P (y_tilde = S P y_hat).

    Args:
        payload: Dict with:
            - ``summing_matrix``: binary n x m matrix ``S``.
            - ``method``: one of ``"bu"``, ``"td_ahp"``, ``"td_pha"``, ``"ols"``,
              ``"wls_structural"``, ``"wls_variance"``, ``"mint_sample"``, ``"mint_shrink"``.
            - ``residuals``: optional T x n forecast error matrix (required for ``mint_shrink``;
              required for ``wls_variance`` / ``mint_sample`` unless ``base_covariance`` is given).
            - ``base_covariance``: optional n x n symmetric PSD covariance matrix.
            - ``historical_actuals`` / ``historical_bottom_actuals``: required for ``td_ahp`` / ``td_pha``.
            - ``center_residuals``: bool (default ``False``).
            - ``ridge_epsilon``: optional float >= 0 diagonal ridge.
            - ``min_variance_floor``: float > 0 (default ``1e-12``).

    Returns:
        Dict containing ``method``, ``projection_matrix`` (m x n), ``reconciliation_matrix`` (n x n),
        ``weight_matrix``, ``shrinkage_intensity``, ``proportions``, ``is_unbiased``,
        ``unbiasedness_error``, ``sps_error``, ``idempotence_error``,
        ``regularization_applied``, ``ridge_added``, ``n_total``, and ``n_bottom``.
    """
    data = _require_mapping(payload, "payload")
    structure = _validate_summing_matrix(data.get("summing_matrix"), "summing_matrix")
    method = _normalize_method(data.get("method", "mint_shrink"))
    center_residuals = _as_bool(data.get("center_residuals", False), "center_residuals")
    min_variance_floor = _as_finite_float(
        data.get("min_variance_floor", _DEFAULT_MIN_VARIANCE_FLOOR),
        "min_variance_floor",
        min_value=0.0,
        strict_min=True,
    )
    ridge_epsilon: float | None = None
    if data.get("ridge_epsilon") is not None:
        ridge_epsilon = _as_finite_float(
            data["ridge_epsilon"], "ridge_epsilon", min_value=0.0
        )

    residuals: list[list[float]] | None = None
    if data.get("residuals") is not None:
        residuals = _validate_matrix(
            data["residuals"],
            "residuals",
            expected_cols=structure.n_total,
            min_rows=2,
        )

    base_covariance: list[list[float]] | None = None
    if data.get("base_covariance") is not None:
        base_covariance = _validate_symmetric_matrix(
            data["base_covariance"],
            "base_covariance",
            expected_dim=structure.n_total,
            require_non_negative_diag=True,
        )
        _regularize_spd(
            base_covariance,
            min_variance_floor=min_variance_floor,
            strict_psd_check=True,
        )

    internals = _compute_projection_internals(
        structure=structure,
        method=method,
        residuals=residuals,
        base_covariance=base_covariance,
        historical_actuals=data.get("historical_actuals"),
        historical_bottom_actuals=data.get("historical_bottom_actuals"),
        center_residuals=center_residuals,
        ridge_epsilon=ridge_epsilon,
        min_variance_floor=min_variance_floor,
    )

    return {
        "method": internals["method"],
        "projection_matrix": internals["projection_matrix"],
        "reconciliation_matrix": internals["reconciliation_matrix"],
        "weight_matrix": internals["weight_matrix"],
        "shrinkage_intensity": internals["shrinkage_intensity"],
        "proportions": internals["proportions"],
        "is_unbiased": internals["is_unbiased"],
        "unbiasedness_error": internals["unbiasedness_error"],
        "sps_error": internals["sps_error"],
        "idempotence_error": internals["idempotence_error"],
        "regularization_applied": internals["regularization_applied"],
        "ridge_added": internals["ridge_added"],
        "n_total": structure.n_total,
        "n_bottom": structure.n_bottom,
    }


# ---------------------------------------------------------------------------
# 5. Exact Lawson-Hanson Active-Set QP / NNLS Non-Negative Coherent Projection
# ---------------------------------------------------------------------------


def _solve_spd_submatrix(
    h_mat: Sequence[Sequence[float]],
    c_vec: Sequence[float],
    passive: Sequence[int],
) -> list[float]:
    k = len(passive)
    sub_h = [[h_mat[passive[i]][passive[j]] for j in range(k)] for i in range(k)]
    sub_c = [c_vec[passive[i]] for i in range(k)]
    chol = _cholesky(sub_h)
    if chol is not None:
        return _cholesky_solve_vec(chol, sub_c)
    sol_mat = _lu_solve_mat(sub_h, [[val] for val in sub_c])
    return [row[0] for row in sol_mat]


def _lawson_hanson_nnls(
    u_mat: Sequence[Sequence[float]],
    d_vec: Sequence[float],
    unconstrained_b: Sequence[float] | None = None,
) -> tuple[list[float], int, float]:
    """Exact Householder-QR Lawson-Hanson NNLS solver for min_{b >= 0} ||U b - d||_2^2.

    Solves directly in whitened least-squares form without forming normal equations
    ``U^T U`` (preserving ``O(sqrt(kappa(W)))`` conditioning), uses per-coordinate
    componentwise rounding bounds for entering dual variables ``w_j``, and evicts
    during step-back ONLY indices with ``sub_sol[pos] <= 0.0``.

    Returns ``(b_star, active_set_size, kkt_max_violation)``.
    """
    n = len(u_mat)
    m = len(u_mat[0])
    u_cols = [[u_mat[i][j] for i in range(n)] for j in range(m)]
    col_norm_sq = [math.fsum(val * val for val in col) for col in u_cols]
    col_norms = [math.sqrt(v) for v in col_norm_sq]
    h_scale = max(col_norm_sq, default=1.0)
    if h_scale <= 0.0:
        h_scale = 1.0

    # Fast path: unconstrained solution already non-negative
    if unconstrained_b is not None and all(val >= 0.0 for val in unconstrained_b):
        b_fast = [0.0 if val == 0.0 else float(val) for val in unconstrained_b]
        resid = [
            d_vec[i] - math.fsum(u_mat[i][j] * b_fast[j] for j in range(m))
            for i in range(n)
        ]
        kkt_viol = 0.0
        active_cnt = 0
        for j in range(m):
            w_j = math.fsum(u_cols[j][i] * resid[i] for i in range(n))
            g_scaled = -w_j / h_scale
            if b_fast[j] == 0.0:
                active_cnt += 1
                if -g_scaled > kkt_viol:
                    kkt_viol = -g_scaled
            elif abs(g_scaled) > kkt_viol:
                kkt_viol = abs(g_scaled)
        return b_fast, active_cnt, kkt_viol

    b = [0.0] * m
    in_passive = [False] * m
    passive: list[int] = []
    blocked: set[int] = set()

    r_mat: list[list[float]] = []
    reflectors: list[tuple[int, list[float], float]] = []
    d_rot = list(d_vec)
    d_err = [0.0] * n

    max_outer = max(10 * m, 100)
    max_inner = max(10 * m, 100)

    for _ in range(max_outer):
        k = len(passive)
        best_idx = -1
        best_score = 0.0
        for j in range(m):
            if in_passive[j] or j in blocked:
                continue
            if k > 0:
                u_rot, u_err = _apply_reflectors_with_err(u_cols[j], reflectors)
                w_j = math.fsum(u_rot[i] * d_rot[i] for i in range(k, n))
                bound_j = math.fsum(
                    abs(u_rot[i]) * d_err[i]
                    + u_err[i] * abs(d_rot[i])
                    + 8.0 * _FLOAT_EPS * abs(u_rot[i] * d_rot[i])
                    for i in range(k, n)
                )
            else:
                u_col = u_cols[j]
                w_j = math.fsum(u_col[i] * d_vec[i] for i in range(n))
                bound_j = (
                    8.0
                    * _FLOAT_EPS
                    * math.fsum(abs(u_col[i] * d_vec[i]) for i in range(n))
                )
            if w_j > bound_j:
                score = w_j / col_norms[j] if col_norms[j] > 0.0 else w_j
                if score > best_score:
                    best_score = score
                    best_idx = j

        if best_idx == -1:
            break

        in_passive[best_idx] = True
        passive.append(best_idx)

        for _ in range(max_inner):
            k_cur = len(passive)
            u_sub = [[u_mat[i][p] for p in passive] for i in range(n)]
            r_cand, refs_cand = _householder_qr_reflectors(u_sub)
            d_rot_cand, d_err_cand = _apply_reflectors_with_err(d_vec, refs_cand)
            sub_sol = _backward_substitute_upper_vec(r_cand, d_rot_cand[:k_cur])

            if min(sub_sol) > 0.0:
                for i in range(m):
                    b[i] = 0.0
                for pos, idx in enumerate(passive):
                    b[idx] = sub_sol[pos]
                r_mat = r_cand
                reflectors = refs_cand
                d_rot = d_rot_cand
                d_err = d_err_cand
                blocked.clear()
                break

            # Compute exact maximum feasible step alpha in [0, 1] over sub_sol[pos] <= 0.0
            alpha = 1.0
            blocking_ratios: list[tuple[int, float]] = []
            for pos, idx in enumerate(passive):
                s_val = sub_sol[pos]
                if s_val <= 0.0:
                    denom = b[idx] - s_val
                    ratio = 0.0 if denom <= 0.0 else b[idx] / denom
                    blocking_ratios.append((idx, ratio))
                    if ratio < alpha:
                        alpha = ratio

            if (
                alpha == 0.0
                and best_idx in passive
                and b[best_idx] == 0.0
                and sub_sol[passive.index(best_idx)] <= 0.0
            ):
                # Entering variable cannot move strictly positive; block for current b
                in_passive[best_idx] = False
                passive = [idx for idx in passive if idx != best_idx]
                blocked.add(best_idx)
                break

            # Move b along feasible segment b + alpha * (s - b)
            old_b = {idx: b[idx] for idx in passive}
            for pos, idx in enumerate(passive):
                b[idx] = old_b[idx] + alpha * (sub_sol[pos] - old_b[idx])

            # Evict ONLY indices with sub_sol[pos] <= 0.0 that reached the boundary
            ratio_map = dict(blocking_ratios)
            next_passive: list[int] = []
            removed_any = False
            for pos, idx in enumerate(passive):
                if sub_sol[pos] <= 0.0 and (
                    b[idx] <= 1e-14 * old_b[idx]
                    or ratio_map[idx] <= alpha + 1e-15 * max(1.0, alpha)
                ):
                    b[idx] = 0.0
                    in_passive[idx] = False
                    removed_any = True
                else:
                    if b[idx] < 0.0:
                        b[idx] = 0.0
                    next_passive.append(idx)
            if not removed_any:
                block_idx = min(blocking_ratios, key=lambda pair: pair[1])[0]
                b[block_idx] = 0.0
                in_passive[block_idx] = False
                next_passive = [idx for idx in passive if idx != block_idx]
            passive = next_passive
            blocked.clear()
            if not passive:
                for i in range(m):
                    b[i] = 0.0
                r_mat = []
                reflectors = []
                d_rot = list(d_vec)
                d_err = [0.0] * n
                break

    b = [0.0 if val <= 0.0 else val for val in b]

    # Exact normalized KKT residual via QR orthogonal complement
    k_final = len(passive)
    if k_final > 0:
        r_top = [
            d_rot[i] - math.fsum(r_mat[i][p] * b[passive[p]] for p in range(i, k_final))
            for i in range(k_final)
        ]
        res_rot = r_top + d_rot[k_final:]
    else:
        res_rot = list(d_vec)

    kkt_viol = 0.0
    active_count = 0
    for j in range(m):
        if k_final > 0:
            u_rot_j, _ = _apply_reflectors_with_err(u_cols[j], reflectors)
            w_j = math.fsum(u_rot_j[i] * res_rot[i] for i in range(n))
        else:
            w_j = math.fsum(u_cols[j][i] * res_rot[i] for i in range(n))
        g_scaled = -w_j / h_scale
        if b[j] == 0.0:
            active_count += 1
            if -g_scaled > kkt_viol:
                kkt_viol = -g_scaled
        elif abs(g_scaled) > kkt_viol:
            kkt_viol = abs(g_scaled)
    return b, active_count, kkt_viol


def _lawson_hanson_qp(
    h_mat: Sequence[Sequence[float]],
    c_vec: Sequence[float],
    unconstrained_b: Sequence[float] | None = None,
) -> tuple[list[float], int, float]:
    """Exact Lawson-Hanson active-set solver for min_{b >= 0} 0.5 b^T H b - c^T b.

    Assumes H is symmetric positive definite (strictly convex QP with unique global
    minimizer). Returns ``(b_star, active_set_size, kkt_max_violation)``.
    """
    m = len(c_vec)
    # Normalize objective by max diagonal of H (invariant minimizer b*, scale-invariant KKT)
    h_scale = max((h_mat[i][i] for i in range(m)), default=1.0)
    if h_scale > 0.0 and h_scale != 1.0:
        inv_scale = 1.0 / h_scale
        h_scaled: list[list[float]] = [
            [val * inv_scale for val in row] for row in h_mat
        ]
        c_scaled: list[float] = [val * inv_scale for val in c_vec]
    else:
        h_scaled = [list(row) for row in h_mat]
        c_scaled = list(c_vec)

    # Fast path: unconstrained solution already non-negative
    if unconstrained_b is not None and all(val >= 0.0 for val in unconstrained_b):
        b_fast = [0.0 if val == 0.0 else float(val) for val in unconstrained_b]
        grad = [
            math.fsum(h_scaled[i][j] * b_fast[j] for j in range(m)) - c_scaled[i]
            for i in range(m)
        ]
        kkt_viol = max((abs(g) for g in grad), default=0.0)
        active_cnt = 0
        for val in b_fast:
            if val == 0.0:
                active_cnt += 1
        return b_fast, active_cnt, kkt_viol

    b = [0.0] * m
    in_passive = [False] * m
    passive: list[int] = []
    blocked: set[int] = set()
    diag_sqrt = [
        math.sqrt(h_scaled[i][i]) if h_scaled[i][i] > 0.0 else 1.0 for i in range(m)
    ]

    max_outer = max(10 * m, 100)
    max_inner = max(10 * m, 100)

    for _ in range(max_outer):
        # Negative gradient w = c - H b with per-coordinate rounding bounds
        best_idx = -1
        best_score = 0.0
        for j in range(m):
            if in_passive[j] or j in blocked:
                continue
            hb_j = math.fsum(h_scaled[j][k] * b[k] for k in passive)
            w_j = c_scaled[j] - hb_j
            abs_scale_j = abs(c_scaled[j]) + math.fsum(
                abs(h_scaled[j][k] * b[k]) for k in passive
            )
            bound_j = 64.0 * _FLOAT_EPS * abs_scale_j
            if w_j > bound_j:
                score = w_j / diag_sqrt[j]
                if score > best_score:
                    best_score = score
                    best_idx = j
        if best_idx == -1:
            break

        in_passive[best_idx] = True
        passive.append(best_idx)

        for _ in range(max_inner):
            sub_sol = _solve_spd_submatrix(h_scaled, c_scaled, passive)
            min_sub = min(sub_sol)
            if min_sub > 0.0:
                for i in range(m):
                    b[i] = 0.0
                for pos, idx in enumerate(passive):
                    b[idx] = sub_sol[pos]
                blocked.clear()
                break

            # Compute exact maximum feasible step alpha in [0, 1]
            alpha = 1.0
            blocking_ratios: list[tuple[int, float]] = []
            for pos, idx in enumerate(passive):
                s_val = sub_sol[pos]
                if s_val <= 0.0:
                    denom = b[idx] - s_val
                    ratio = 0.0 if denom <= 0.0 else b[idx] / denom
                    blocking_ratios.append((idx, ratio))
                    if ratio < alpha:
                        alpha = ratio

            if (
                alpha == 0.0
                and best_idx in passive
                and b[best_idx] == 0.0
                and sub_sol[passive.index(best_idx)] <= 0.0
            ):
                # Entering variable cannot move strictly positive; block for current b
                in_passive[best_idx] = False
                passive = [idx for idx in passive if idx != best_idx]
                blocked.add(best_idx)
                break

            # Move b along feasible segment b + alpha * (s - b)
            old_b = {idx: b[idx] for idx in passive}
            for pos, idx in enumerate(passive):
                b[idx] = old_b[idx] + alpha * (sub_sol[pos] - old_b[idx])

            # Evict ONLY indices with sub_sol[pos] <= 0.0 that reached the boundary
            ratio_map = dict(blocking_ratios)
            next_passive: list[int] = []
            removed_any = False
            for pos, idx in enumerate(passive):
                if sub_sol[pos] <= 0.0 and (
                    b[idx] <= 1e-14 * old_b[idx]
                    or ratio_map[idx] <= alpha + 1e-15 * max(1.0, alpha)
                ):
                    b[idx] = 0.0
                    in_passive[idx] = False
                    removed_any = True
                else:
                    if b[idx] < 0.0:
                        b[idx] = 0.0
                    next_passive.append(idx)
            if not removed_any:
                block_idx = min(blocking_ratios, key=lambda pair: pair[1])[0]
                b[block_idx] = 0.0
                in_passive[block_idx] = False
                next_passive = [idx for idx in passive if idx != block_idx]
            passive = next_passive
            blocked.clear()
            if not passive:
                for i in range(m):
                    b[i] = 0.0
                break

    # Final polish on passive set for machine-precision optimality
    if passive:
        final_sub = _solve_spd_submatrix(h_scaled, c_scaled, passive)
        if all(val >= 0.0 for val in final_sub):
            for i in range(m):
                b[i] = 0.0
            for pos, idx in enumerate(passive):
                b[idx] = 0.0 if final_sub[pos] <= 0.0 else final_sub[pos]

    b = [0.0 if val <= 0.0 else val for val in b]

    # Compute exact normalized KKT residual: max(max(-b_j, 0), max(-g_j, 0), max(|b_j * g_j|))
    grad = [
        math.fsum(h_scaled[i][j] * b[j] for j in range(m)) - c_scaled[i]
        for i in range(m)
    ]
    kkt_viol = 0.0
    active_count = 0
    for j in range(m):
        if b[j] == 0.0:
            active_count += 1
            if -grad[j] > kkt_viol:
                kkt_viol = -grad[j]
        else:
            if abs(grad[j]) > kkt_viol:
                kkt_viol = abs(grad[j])
    return b, active_count, kkt_viol


def _reconstruct_from_bottom(
    structure: _SummingStructure,
    bottom_vec: Sequence[float],
) -> list[float]:
    return [
        math.fsum(bottom_vec[col] for col in structure.row_supports[row_idx])
        for row_idx in range(structure.n_total)
    ]


def _compute_max_incoherence(
    structure: _SummingStructure,
    forecasts_2d: Sequence[Sequence[float]],
) -> float:
    max_err = 0.0
    agg_indices = structure.aggregate_indices
    bottom_indices = structure.bottom_indices
    supports = structure.row_supports
    for row in forecasts_2d:
        for agg_idx in agg_indices:
            expected = math.fsum(row[bottom_indices[c]] for c in supports[agg_idx])
            diff = abs(row[agg_idx] - expected)
            if diff > max_err:
                max_err = diff
    return max_err


def project_non_negative_coherent(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Solve exact non-negative coherent projection min_{b >= 0} (S b - y_hat)^T W^{-1} (S b - y_hat).

    Uses Lawson-Hanson active-set QP on ``H = S^T W^{-1} S`` and ``c = S^T W^{-1} y_hat``,
    preserving exact coherence ``y_agg = S_agg b`` and ``b >= 0``.

    Args:
        payload: Dict containing:
            - ``summing_matrix``: binary n x m matrix ``S``.
            - ``base_forecasts`` (or ``base_forecast``): 1D sequence of length n or
              2D sequence of shape ``(H, n)``.
            - ``weight_matrix``: optional n x n symmetric SPD weight matrix ``W`` (defaults to ``I_n``).
            - ``ridge_epsilon``: optional float >= 0 ridge for weight matrix.

    Returns:
        Dict with ``reconciled_bottom`` (H x m), ``reconciled_forecasts`` (H x n),
        ``active_set_sizes``, ``kkt_max_violation``, ``max_incoherence``,
        ``objective_values``, and ``n_horizons``.
    """
    data = _require_mapping(payload, "payload")
    structure = _validate_summing_matrix(data.get("summing_matrix"), "summing_matrix")
    n = structure.n_total

    raw_fc = data.get("base_forecasts")
    if raw_fc is None:
        raw_fc = data.get("base_forecast")
    if raw_fc is None:
        raise ValueError("Provide 'base_forecasts' (or 'base_forecast')")

    fc_seq = _require_sequence(raw_fc, "base_forecasts")
    if not fc_seq:
        raise ValueError("base_forecasts cannot be empty")
    is_single = not isinstance(fc_seq[0], Sequence) or isinstance(
        fc_seq[0], (str, bytes)
    )
    if is_single:
        fc_2d = [_validate_vector(fc_seq, "base_forecasts", expected_length=n)]
    else:
        fc_2d = _validate_matrix(fc_seq, "base_forecasts", expected_cols=n, min_rows=1)

    ridge_epsilon: float | None = None
    if data.get("ridge_epsilon") is not None:
        ridge_epsilon = _as_finite_float(
            data["ridge_epsilon"], "ridge_epsilon", min_value=0.0
        )

    if data.get("weight_matrix") is not None:
        w_mat = _validate_symmetric_matrix(
            data["weight_matrix"],
            "weight_matrix",
            expected_dim=n,
            require_non_negative_diag=True,
        )
        spd = _regularize_spd(w_mat, ridge_epsilon=ridge_epsilon, strict_psd_check=True)
        p_mat, u_mat = _solve_wls_projection_spd(
            structure.summing_matrix, spd.cholesky_lower
        )
        chol_w: list[list[float]] | None = spd.cholesky_lower
    else:
        diag_ones = [1.0] * n
        p_mat, u_mat = _solve_wls_projection_diagonal(
            structure.summing_matrix, diag_ones
        )
        chol_w = None

    reconciled_bottom: list[list[float]] = []
    reconciled_forecasts: list[list[float]] = []
    active_set_sizes: list[int] = []
    objective_values: list[float] = []
    max_kkt = 0.0

    for y_hat in fc_2d:
        unconstrained_b = _mat_vec(p_mat, y_hat)
        d_vec = _forward_substitute_vec(chol_w, y_hat) if chol_w is not None else y_hat
        b_star, active_sz, kkt_v = _lawson_hanson_nnls(
            u_mat, d_vec, unconstrained_b=unconstrained_b
        )
        if kkt_v > max_kkt:
            max_kkt = kkt_v
        y_tilde = _reconstruct_from_bottom(structure, b_star)
        resid = [y_tilde[i] - y_hat[i] for i in range(n)]
        if chol_w is not None:
            whitened = _forward_substitute_vec(chol_w, resid)
            obj_val = math.fsum(val * val for val in whitened)
        else:
            obj_val = math.fsum(val * val for val in resid)
        reconciled_bottom.append(b_star)
        reconciled_forecasts.append(y_tilde)
        active_set_sizes.append(active_sz)
        objective_values.append(obj_val)

    return {
        "reconciled_bottom": reconciled_bottom,
        "reconciled_forecasts": reconciled_forecasts,
        "active_set_sizes": active_set_sizes,
        "kkt_max_violation": max_kkt,
        "max_incoherence": _compute_max_incoherence(structure, reconciled_forecasts),
        "objective_values": objective_values,
        "n_horizons": len(fc_2d),
    }


# ---------------------------------------------------------------------------
# 6. Pre- vs Post-Reconciliation Accuracy & Skill-Score Evaluation
# ---------------------------------------------------------------------------


def _compute_error_metrics(
    actuals_flat: Sequence[float],
    preds_flat: Sequence[float],
) -> dict[str, float | None]:
    count = len(actuals_flat)
    sq_errs = [(a - p) * (a - p) for a, p in zip(actuals_flat, preds_flat, strict=True)]
    abs_errs = [abs(a - p) for a, p in zip(actuals_flat, preds_flat, strict=True)]
    abs_actuals = [abs(a) for a in actuals_flat]

    mse = math.fsum(sq_errs) / float(count)
    rmse = math.sqrt(mse)
    mae = math.fsum(abs_errs) / float(count)

    denom_wape = math.fsum(abs_actuals)
    wape: float | None = (
        100.0 * math.fsum(abs_errs) / denom_wape
        if denom_wape > _DEFAULT_ZERO_ACTUAL_TOL
        else None
    )

    ape_terms: list[float] = []
    for a, ae in zip(actuals_flat, abs_errs, strict=True):
        if abs(a) > _DEFAULT_ZERO_ACTUAL_TOL:
            ape_terms.append(ae / abs(a))
    mape: float | None = (
        100.0 * math.fsum(ape_terms) / float(len(ape_terms)) if ape_terms else None
    )

    return {
        "mse": mse,
        "rmse": rmse,
        "mae": mae,
        "wape": wape,
        "mape": mape,
    }


def _skill_score(base_val: float, rec_val: float) -> float | None:
    if base_val == 0.0:
        return 0.0 if rec_val == 0.0 else None
    return 1.0 - (rec_val / base_val)


def _compare_metric_dicts(
    base_m: Mapping[str, float | None],
    rec_m: Mapping[str, float | None],
) -> dict[str, Any]:
    base_rmse = float(base_m["rmse"] or 0.0)
    rec_rmse = float(rec_m["rmse"] or 0.0)
    base_mae = float(base_m["mae"] or 0.0)
    rec_mae = float(rec_m["mae"] or 0.0)
    base_mse = float(base_m["mse"] or 0.0)
    rec_mse = float(rec_m["mse"] or 0.0)

    base_wape = base_m["wape"]
    rec_wape = rec_m["wape"]
    base_mape = base_m["mape"]
    rec_mape = rec_m["mape"]

    return {
        "base": dict(base_m),
        "reconciled": dict(rec_m),
        "deltas": {
            "rmse_delta": rec_rmse - base_rmse,
            "mae_delta": rec_mae - base_mae,
            "mse_delta": rec_mse - base_mse,
            "wape_delta": (
                rec_wape - base_wape
                if base_wape is not None and rec_wape is not None
                else None
            ),
            "mape_delta": (
                rec_mape - base_mape
                if base_mape is not None and rec_mape is not None
                else None
            ),
        },
        "skill_scores": {
            "rmse_skill_score": _skill_score(base_rmse, rec_rmse),
            "mae_skill_score": _skill_score(base_mae, rec_mae),
            "mse_skill_score": _skill_score(base_mse, rec_mse),
        },
    }


def evaluate_reconciliation_accuracy(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate pre- vs post-reconciliation RMSE, MAE, WAPE, MAPE, and skill scores.

    Args:
        payload: Dict containing:
            - ``actuals``: 2D matrix ``(H, n)`` of realized values.
            - ``base_forecasts``: 2D matrix ``(H, n)`` of unreconciled base forecasts.
            - ``reconciled_forecasts``: 2D matrix ``(H, n)`` of reconciled forecasts.
            - ``series_names``: optional length-n list of series identifiers.
            - ``summing_matrix``: optional binary n x m summing matrix ``S`` for
              aggregate/bottom subgroup metrics and coherence diagnostics.
            - ``prediction_intervals``: optional dict ``{level_str: {"lower": (H, n), "upper": (H, n)}}``
              for empirical interval coverage (PICP) and mean width (MPIW).

    Returns:
        Dict with ``overall``, ``per_series``, optional ``aggregate`` and ``bottom``
        comparisons, optional ``coherence``, and optional ``interval_evaluation``.
    """
    data = _require_mapping(payload, "payload")
    actuals = _validate_matrix(data.get("actuals"), "actuals", min_rows=1, min_cols=1)
    n_horizons = len(actuals)
    n_series = len(actuals[0])

    base_fc = _validate_matrix(
        data.get("base_forecasts"),
        "base_forecasts",
        expected_rows=n_horizons,
        expected_cols=n_series,
    )
    rec_fc = _validate_matrix(
        data.get("reconciled_forecasts"),
        "reconciled_forecasts",
        expected_rows=n_horizons,
        expected_cols=n_series,
    )

    if data.get("series_names") is not None:
        raw_names = _require_sequence(data["series_names"], "series_names")
        if len(raw_names) != n_series:
            raise ValueError(
                f"series_names must have length {n_series} (got {len(raw_names)})"
            )
        series_names = [
            _as_non_empty_str(item, f"series_names[{idx}]")
            for idx, item in enumerate(raw_names)
        ]
        if len(set(series_names)) != n_series:
            raise ValueError("series_names must not contain duplicates")
    else:
        series_names = [f"s{idx}" for idx in range(n_series)]

    per_series: dict[str, dict[str, Any]] = {}
    for col in range(n_series):
        a_col = [actuals[t][col] for t in range(n_horizons)]
        b_col = [base_fc[t][col] for t in range(n_horizons)]
        r_col = [rec_fc[t][col] for t in range(n_horizons)]
        per_series[series_names[col]] = _compare_metric_dicts(
            _compute_error_metrics(a_col, b_col),
            _compute_error_metrics(a_col, r_col),
        )

    all_a = [actuals[t][c] for t in range(n_horizons) for c in range(n_series)]
    all_b = [base_fc[t][c] for t in range(n_horizons) for c in range(n_series)]
    all_r = [rec_fc[t][c] for t in range(n_horizons) for c in range(n_series)]
    overall = _compare_metric_dicts(
        _compute_error_metrics(all_a, all_b),
        _compute_error_metrics(all_a, all_r),
    )

    aggregate_eval: dict[str, Any] | None = None
    bottom_eval: dict[str, Any] | None = None
    coherence_diag: dict[str, Any] | None = None

    if data.get("summing_matrix") is not None:
        structure = _validate_summing_matrix(data["summing_matrix"], "summing_matrix")
        if structure.n_total != n_series:
            raise ValueError(
                f"summing_matrix row count ({structure.n_total}) must match series count ({n_series})"
            )
        if structure.aggregate_indices:
            agg_a = [
                actuals[t][c]
                for t in range(n_horizons)
                for c in structure.aggregate_indices
            ]
            agg_b = [
                base_fc[t][c]
                for t in range(n_horizons)
                for c in structure.aggregate_indices
            ]
            agg_r = [
                rec_fc[t][c]
                for t in range(n_horizons)
                for c in structure.aggregate_indices
            ]
            aggregate_eval = _compare_metric_dicts(
                _compute_error_metrics(agg_a, agg_b),
                _compute_error_metrics(agg_a, agg_r),
            )
        bot_a = [
            actuals[t][c] for t in range(n_horizons) for c in structure.bottom_indices
        ]
        bot_b = [
            base_fc[t][c] for t in range(n_horizons) for c in structure.bottom_indices
        ]
        bot_r = [
            rec_fc[t][c] for t in range(n_horizons) for c in structure.bottom_indices
        ]
        bottom_eval = _compare_metric_dicts(
            _compute_error_metrics(bot_a, bot_b),
            _compute_error_metrics(bot_a, bot_r),
        )
        base_incoh = _compute_max_incoherence(structure, base_fc)
        rec_incoh = _compute_max_incoherence(structure, rec_fc)
        coherence_diag = {
            "base_max_incoherence": base_incoh,
            "reconciled_max_incoherence": rec_incoh,
            "incoherence_reduction": base_incoh - rec_incoh,
        }

    interval_eval: dict[str, dict[str, float]] | None = None
    if data.get("prediction_intervals") is not None:
        raw_intervals = _require_mapping(
            data["prediction_intervals"], "prediction_intervals"
        )
        interval_eval = {}
        total_points = float(n_horizons * n_series)
        for lvl_key, band_raw in raw_intervals.items():
            lvl_str = _as_non_empty_str(lvl_key, "prediction_intervals key")
            band = _require_mapping(band_raw, f"prediction_intervals[{lvl_str!r}]")
            low_mat = _validate_matrix(
                band.get("lower"),
                f"prediction_intervals[{lvl_str!r}].lower",
                expected_rows=n_horizons,
                expected_cols=n_series,
            )
            high_mat = _validate_matrix(
                band.get("upper"),
                f"prediction_intervals[{lvl_str!r}].upper",
                expected_rows=n_horizons,
                expected_cols=n_series,
            )
            covered_count = 0
            widths: list[float] = []
            for t in range(n_horizons):
                for c in range(n_series):
                    lo = low_mat[t][c]
                    hi = high_mat[t][c]
                    if lo > hi:
                        raise ValueError(
                            f"prediction_intervals[{lvl_str!r}] has lower > upper at ({t}, {c})"
                        )
                    widths.append(hi - lo)
                    if lo <= actuals[t][c] <= hi:
                        covered_count += 1
            interval_eval[lvl_str] = {
                "empirical_coverage": float(covered_count) / total_points,
                "mean_interval_width": math.fsum(widths) / total_points,
            }

    return {
        "n_horizons": n_horizons,
        "n_series": n_series,
        "overall": overall,
        "aggregate": aggregate_eval,
        "bottom": bottom_eval,
        "per_series": per_series,
        "coherence": coherence_diag,
        "interval_evaluation": interval_eval,
    }


# ---------------------------------------------------------------------------
# 7. Unified End-to-End Reconciliation Entrypoint
# ---------------------------------------------------------------------------


def _coerce_series_matrix(
    raw: Any,
    name: str,
    *,
    series_names: Sequence[str],
    allow_single_step: bool = True,
    min_rows: int = 1,
) -> tuple[list[list[float]], bool]:
    """Coerce 1D vector, 2D (H, n) matrix, or {series_name: values} mapping to (H, n)."""
    n_series = len(series_names)
    if isinstance(raw, Mapping):
        missing = [s for s in series_names if s not in raw]
        if missing:
            raise ValueError(f"{name} mapping is missing series: {missing}")
        extra = [k for k in raw if k not in set(series_names)]
        if extra:
            raise ValueError(f"{name} mapping contains unknown series: {extra}")
        first_val = raw[series_names[0]]
        if isinstance(first_val, (int, float)) and not isinstance(first_val, bool):
            if not allow_single_step:
                raise ValueError(
                    f"{name} must contain at least {min_rows} time step(s) per series"
                )
            row = [
                _as_finite_float(raw[sname], f"{name}[{sname!r}]")
                for sname in series_names
            ]
            return [row], True
        cols: list[list[float]] = []
        n_rows: int | None = None
        for sname in series_names:
            vec = _validate_vector(
                raw[sname], f"{name}[{sname!r}]", min_length=min_rows
            )
            if n_rows is None:
                n_rows = len(vec)
            elif len(vec) != n_rows:
                raise ValueError(
                    f"{name}[{sname!r}] length ({len(vec)}) must match other series ({n_rows})"
                )
            cols.append(vec)
        assert n_rows is not None
        mat = [[cols[c][r] for c in range(n_series)] for r in range(n_rows)]
        return mat, False

    seq = _require_sequence(raw, name)
    if not seq:
        raise ValueError(f"{name} cannot be empty")
    first = seq[0]
    is_1d = not isinstance(first, Sequence) or isinstance(
        first, (str, bytes, bytearray)
    )
    if is_1d:
        if not allow_single_step:
            raise ValueError(
                f"{name} must be a 2D matrix with at least {min_rows} row(s)"
            )
        return [_validate_vector(seq, name, expected_length=n_series)], True
    return _validate_matrix(seq, name, expected_cols=n_series, min_rows=min_rows), False


def reconcile_hierarchical_forecasts(payload: Mapping[str, Any]) -> dict[str, Any]:
    """End-to-end coherent hierarchical & temporal LEC forecast reconciliation.

    Args:
        payload: Dict containing:
            - Hierarchy definition (exactly one of):
              * ``summing_matrix``: binary n x m matrix ``S`` (optional ``series_names``)
              * ``hierarchy``: dict for ``build_cross_sectional_summing_matrix``
              * ``temporal_hierarchy``: dict for ``build_temporal_summing_matrix``
            - ``base_forecasts``: 1D length-n vector, 2D ``(H, n)`` matrix, or
              ``{series_name: float | Sequence[float]}`` mapping.
            - ``method``: reconciliation method (default ``"mint_shrink"``):
              ``"bu"``, ``"td_ahp"``, ``"td_pha"``, ``"ols"``, ``"wls_structural"``,
              ``"wls_variance"``, ``"mint_sample"``, ``"mint_shrink"``.
            - ``residuals``: optional ``(T, n)`` matrix or series mapping of 1-step-ahead
              historical forecast errors (``T >= 2``).
            - ``historical_actuals`` / ``historical_bottom_actuals``: for top-down methods.
            - ``base_covariance``: optional n x n symmetric PSD base forecast covariance matrix.
            - ``non_negative``: bool (default ``False``) for exact non-negative coherent projection.
            - ``confidence_levels``: optional sequence of floats in ``(0, 1)`` (e.g., ``[0.8, 0.95]``)
              for coherent Gaussian prediction intervals using ``Sigma_tilde = S P Sigma P^T S^T``.
            - ``quantiles``: optional sequence of floats in ``(0, 1)`` for coherent quantiles.
            - ``clip_intervals_non_negative``: bool (default ``False``) to floor interval/quantile
              bounds at ``0.0``.
            - ``actuals``: optional ``(H, n)`` matrix or series mapping for pre- vs post-reconciliation
              accuracy and skill-score evaluation.
            - ``center_residuals``: bool (default ``False``).
            - ``ridge_epsilon``: optional float >= 0 diagonal ridge.
            - ``min_variance_floor``: float > 0 (default ``1e-12``).
            - ``include_matrices``: bool (default ``True``) to include ``S``, ``P``, and ``S P`` in output.

    Returns:
        Dict with reconciled forecasts (matrix and series-keyed), reconciled bottom series,
        coherence and unbiasedness diagnostics, reconciled predictive covariance and intervals
        (when covariance/residuals are available), and optional accuracy evaluation.
    """
    data = _require_mapping(payload, "payload")

    has_s = data.get("summing_matrix") is not None
    has_hier = data.get("hierarchy") is not None
    has_temp = data.get("temporal_hierarchy") is not None
    spec_count = (1 if has_s else 0) + (1 if has_hier else 0) + (1 if has_temp else 0)
    if spec_count != 1:
        raise ValueError(
            "Provide exactly one of 'summing_matrix', 'hierarchy', or 'temporal_hierarchy'"
        )

    hierarchy_meta: dict[str, Any] | None = None
    if has_hier:
        hierarchy_meta = build_cross_sectional_summing_matrix(data["hierarchy"])
        structure = _validate_summing_matrix(
            hierarchy_meta["summing_matrix"], "summing_matrix"
        )
        series_names: list[str] = list(hierarchy_meta["series_names"])
        aggregate_names: list[str] = list(hierarchy_meta["aggregate_names"])
        bottom_names: list[str] = list(hierarchy_meta["bottom_names"])
    elif has_temp:
        hierarchy_meta = build_temporal_summing_matrix(data["temporal_hierarchy"])
        structure = _validate_summing_matrix(
            hierarchy_meta["summing_matrix"], "summing_matrix"
        )
        series_names = list(hierarchy_meta["series_names"])
        aggregate_names = list(hierarchy_meta["aggregate_names"])
        bottom_names = list(hierarchy_meta["bottom_names"])
    else:
        structure = _validate_summing_matrix(data["summing_matrix"], "summing_matrix")
        if data.get("series_names") is not None:
            raw_names = _require_sequence(data["series_names"], "series_names")
            if len(raw_names) != structure.n_total:
                raise ValueError(
                    f"series_names must have length {structure.n_total} (got {len(raw_names)})"
                )
            series_names = [
                _as_non_empty_str(item, f"series_names[{idx}]")
                for idx, item in enumerate(raw_names)
            ]
            if len(set(series_names)) != structure.n_total:
                raise ValueError("series_names must not contain duplicates")
        else:
            series_names = [f"s{idx}" for idx in range(structure.n_total)]
        aggregate_names = [series_names[idx] for idx in structure.aggregate_indices]
        bottom_names = [series_names[idx] for idx in structure.bottom_indices]

    method = _normalize_method(data.get("method", "mint_shrink"))
    non_negative = _as_bool(data.get("non_negative", False), "non_negative")
    clip_intervals_nn = _as_bool(
        data.get("clip_intervals_non_negative", False),
        "clip_intervals_non_negative",
    )
    center_residuals = _as_bool(data.get("center_residuals", False), "center_residuals")
    include_matrices = _as_bool(data.get("include_matrices", True), "include_matrices")
    min_variance_floor = _as_finite_float(
        data.get("min_variance_floor", _DEFAULT_MIN_VARIANCE_FLOOR),
        "min_variance_floor",
        min_value=0.0,
        strict_min=True,
    )
    ridge_epsilon: float | None = None
    if data.get("ridge_epsilon") is not None:
        ridge_epsilon = _as_finite_float(
            data["ridge_epsilon"], "ridge_epsilon", min_value=0.0
        )

    if data.get("base_forecasts") is None:
        raise ValueError("base_forecasts is required")
    base_fc_2d, _ = _coerce_series_matrix(
        data["base_forecasts"],
        "base_forecasts",
        series_names=series_names,
        allow_single_step=True,
        min_rows=1,
    )
    n_horizons = len(base_fc_2d)
    n_total = structure.n_total
    n_bottom = structure.n_bottom

    residuals_2d: list[list[float]] | None = None
    if data.get("residuals") is not None:
        residuals_2d, _ = _coerce_series_matrix(
            data["residuals"],
            "residuals",
            series_names=series_names,
            allow_single_step=False,
            min_rows=2,
        )

    base_cov: list[list[float]] | None = None
    if data.get("base_covariance") is not None:
        base_cov = _validate_symmetric_matrix(
            data["base_covariance"],
            "base_covariance",
            expected_dim=n_total,
            require_non_negative_diag=True,
        )
        _regularize_spd(
            base_cov,
            min_variance_floor=min_variance_floor,
            strict_psd_check=True,
        )

    hist_actuals_coerced: Any = None
    if data.get("historical_actuals") is not None:
        hist_actuals_coerced, _ = _coerce_series_matrix(
            data["historical_actuals"],
            "historical_actuals",
            series_names=series_names,
            allow_single_step=True,
            min_rows=1,
        )

    hist_bottom_coerced: Any = None
    if data.get("historical_bottom_actuals") is not None:
        hist_bottom_coerced, _ = _coerce_series_matrix(
            data["historical_bottom_actuals"],
            "historical_bottom_actuals",
            series_names=bottom_names,
            allow_single_step=True,
            min_rows=1,
        )

    conf_levels: list[float] | None = None
    if data.get("confidence_levels") is not None:
        raw_cl = _require_sequence(data["confidence_levels"], "confidence_levels")
        if not raw_cl:
            raise ValueError("confidence_levels cannot be empty")
        conf_levels = [
            _as_finite_float(
                item,
                f"confidence_levels[{idx}]",
                min_value=0.0,
                max_value=1.0,
                strict_min=True,
                strict_max=True,
            )
            for idx, item in enumerate(raw_cl)
        ]

    quantiles_req: list[float] | None = None
    if data.get("quantiles") is not None:
        raw_q = _require_sequence(data["quantiles"], "quantiles")
        if not raw_q:
            raise ValueError("quantiles cannot be empty")
        quantiles_req = [
            _as_finite_float(
                item,
                f"quantiles[{idx}]",
                min_value=0.0,
                max_value=1.0,
                strict_min=True,
                strict_max=True,
            )
            for idx, item in enumerate(raw_q)
        ]

    internals = _compute_projection_internals(
        structure=structure,
        method=method,
        residuals=residuals_2d,
        base_covariance=base_cov,
        historical_actuals=hist_actuals_coerced,
        historical_bottom_actuals=hist_bottom_coerced,
        center_residuals=center_residuals,
        ridge_epsilon=ridge_epsilon,
        min_variance_floor=min_variance_floor,
    )

    p_mat: list[list[float]] = internals["projection_matrix"]
    u_mat: list[list[float]] | None = internals["u_mat"]
    weight_chol: list[list[float]] | None = internals["weight_chol"]
    weight_diag: list[float] | None = internals["weight_diag"]
    inv_sqrt_w: list[float] | None = (
        [1.0 / math.sqrt(w) for w in weight_diag] if weight_diag is not None else None
    )

    # Pre-index non-zero entries of P for fast zero-drift batch projection (8,760 / 35,040 steps)
    p_nonzero: list[tuple[tuple[int, float], ...]] = [
        tuple((c, val) for c, val in enumerate(p_row) if val != 0.0) for p_row in p_mat
    ]
    supports = structure.row_supports

    reconciled_bottom: list[list[float]] = []
    reconciled_forecasts: list[list[float]] = []
    nn_kkt_max: float | None = 0.0 if non_negative else None
    nn_projected_horizons = 0

    for y_hat in base_fc_2d:
        b_tilde = [
            math.fsum(p_val * y_hat[c] for c, p_val in row_nz) for row_nz in p_nonzero
        ]
        if non_negative and any(val < 0.0 for val in b_tilde):
            nn_projected_horizons += 1
            if u_mat is not None:
                if weight_chol is not None:
                    d_vec = _forward_substitute_vec(weight_chol, y_hat)
                else:
                    assert inv_sqrt_w is not None
                    d_vec = [y_hat[i] * inv_sqrt_w[i] for i in range(n_total)]
                b_tilde, _, kkt_v = _lawson_hanson_nnls(
                    u_mat, d_vec, unconstrained_b=b_tilde
                )
                assert nn_kkt_max is not None
                if kkt_v > nn_kkt_max:
                    nn_kkt_max = kkt_v
            else:
                # BU / TD non-negative coherent bottom projection
                b_tilde = [0.0 if val < 0.0 else val for val in b_tilde]
        elif non_negative:
            b_tilde = [0.0 if val == 0.0 else val for val in b_tilde]

        y_tilde = [math.fsum(b_tilde[col] for col in sup) for sup in supports]
        reconciled_bottom.append(b_tilde)
        reconciled_forecasts.append(y_tilde)

    base_incoh = _compute_max_incoherence(structure, base_fc_2d)
    rec_incoh = _compute_max_incoherence(structure, reconciled_forecasts)

    # Probabilistic coherent covariance Sigma_tilde = S P Sigma_base P^T S^T
    sigma_source: list[list[float]] | None = None
    if base_cov is not None:
        sigma_source = base_cov
    elif internals["estimated_base_cov"] is not None:
        sigma_source = internals["estimated_base_cov"]
    elif residuals_2d is not None:
        shrink_cov_info = estimate_mint_shrinkage_covariance(
            {
                "residuals": residuals_2d,
                "center_residuals": center_residuals,
                "min_variance_floor": min_variance_floor,
                "ridge_epsilon": ridge_epsilon,
            }
        )
        sigma_source = shrink_cov_info["shrunk_covariance"]

    reconciled_cov: list[list[float]] | None = None
    reconciled_std: list[float] | None = None
    reconciled_trace: float | None = None
    prediction_intervals: dict[str, dict[str, list[list[float]]]] | None = None
    reconciled_quantiles: dict[str, list[list[float]]] | None = None

    if sigma_source is not None:
        # Sigma_b = P Sigma P^T (m x m), Sigma_tilde = S Sigma_b S^T (n x n)
        p_sigma = _mat_mul(p_mat, sigma_source)
        p_t = _transpose(p_mat)
        sigma_b = _mat_mul(p_sigma, p_t)
        # Symmetrize Sigma_b
        for i in range(n_bottom):
            for j in range(i + 1, n_bottom):
                avg = 0.5 * (sigma_b[i][j] + sigma_b[j][i])
                sigma_b[i][j] = avg
                sigma_b[j][i] = avg
        s_sigma_b = _mat_mul(structure.summing_matrix, sigma_b)
        s_t = _transpose(structure.summing_matrix)
        reconciled_cov = _mat_mul(s_sigma_b, s_t)
        for i in range(n_total):
            for j in range(i + 1, n_total):
                avg = 0.5 * (reconciled_cov[i][j] + reconciled_cov[j][i])
                reconciled_cov[i][j] = avg
                reconciled_cov[j][i] = avg
        reconciled_std = [
            math.sqrt(max(0.0, reconciled_cov[i][i])) for i in range(n_total)
        ]
        reconciled_trace = math.fsum(
            max(0.0, reconciled_cov[i][i]) for i in range(n_total)
        )

        if conf_levels is not None:
            prediction_intervals = {}
            for lvl in conf_levels:
                z_val = _norm_ppf(0.5 * (1.0 + lvl))
                low_rows: list[list[float]] = []
                high_rows: list[list[float]] = []
                for y_row in reconciled_forecasts:
                    lo_row = [
                        max(0.0, y_row[i] - z_val * reconciled_std[i])
                        if clip_intervals_nn
                        else y_row[i] - z_val * reconciled_std[i]
                        for i in range(n_total)
                    ]
                    hi_row = [
                        max(0.0, y_row[i] + z_val * reconciled_std[i])
                        if clip_intervals_nn
                        else y_row[i] + z_val * reconciled_std[i]
                        for i in range(n_total)
                    ]
                    low_rows.append(lo_row)
                    high_rows.append(hi_row)
                prediction_intervals[f"{lvl:g}"] = {
                    "lower": low_rows,
                    "upper": high_rows,
                }

        if quantiles_req is not None:
            reconciled_quantiles = {}
            for q_prob in quantiles_req:
                z_q = _norm_ppf(q_prob)
                q_rows: list[list[float]] = []
                for y_row in reconciled_forecasts:
                    q_row = [
                        max(0.0, y_row[i] + z_q * reconciled_std[i])
                        if clip_intervals_nn
                        else y_row[i] + z_q * reconciled_std[i]
                        for i in range(n_total)
                    ]
                    q_rows.append(q_row)
                reconciled_quantiles[f"{q_prob:g}"] = q_rows
    elif conf_levels is not None or quantiles_req is not None:
        raise ValueError(
            "confidence_levels and quantiles require 'residuals' or 'base_covariance' "
            "to compute reconciled predictive variance"
        )

    evaluation: dict[str, Any] | None = None
    if data.get("actuals") is not None:
        actuals_2d, _ = _coerce_series_matrix(
            data["actuals"],
            "actuals",
            series_names=series_names,
            allow_single_step=True,
            min_rows=1,
        )
        if len(actuals_2d) != n_horizons:
            raise ValueError(
                f"actuals horizon count ({len(actuals_2d)}) must match base_forecasts ({n_horizons})"
            )
        evaluation = evaluate_reconciliation_accuracy(
            {
                "actuals": actuals_2d,
                "base_forecasts": base_fc_2d,
                "reconciled_forecasts": reconciled_forecasts,
                "series_names": series_names,
                "summing_matrix": [list(r) for r in structure.summing_matrix],
                "prediction_intervals": prediction_intervals,
            }
        )

    reconciled_by_series = {
        series_names[c]: [reconciled_forecasts[t][c] for t in range(n_horizons)]
        for c in range(n_total)
    }

    result: dict[str, Any] = {
        "method": internals["method"],
        "n_total": n_total,
        "n_aggregate": len(structure.aggregate_indices),
        "n_bottom": n_bottom,
        "n_horizons": n_horizons,
        "series_names": series_names,
        "aggregate_names": aggregate_names,
        "bottom_names": bottom_names,
        "reconciled_forecasts": reconciled_forecasts,
        "reconciled_by_series": reconciled_by_series,
        "reconciled_bottom": reconciled_bottom,
        "shrinkage_intensity": internals["shrinkage_intensity"],
        "proportions": internals["proportions"],
        "regularization_applied": internals["regularization_applied"],
        "ridge_added": internals["ridge_added"],
        "non_negative": non_negative,
        "non_negative_projected_horizons": nn_projected_horizons,
        "non_negative_kkt_max_violation": nn_kkt_max,
        "coherence": {
            "base_max_incoherence": base_incoh,
            "reconciled_max_incoherence": rec_incoh,
            "is_coherent": rec_incoh <= _DEFAULT_COHERENCE_TOL,
        },
        "unbiasedness": {
            "is_unbiased": internals["is_unbiased"],
            "unbiasedness_error": internals["unbiasedness_error"],
            "sps_error": internals["sps_error"],
            "idempotence_error": internals["idempotence_error"],
        },
        "reconciled_covariance": reconciled_cov,
        "reconciled_std": reconciled_std,
        "reconciled_trace": reconciled_trace,
        "prediction_intervals": prediction_intervals,
        "reconciled_quantiles": reconciled_quantiles,
        "evaluation": evaluation,
    }

    if include_matrices:
        result["summing_matrix"] = [list(r) for r in structure.summing_matrix]
        result["projection_matrix"] = p_mat
        result["reconciliation_matrix"] = internals["reconciliation_matrix"]

    if hierarchy_meta is not None:
        result["hierarchy_metadata"] = {
            k: v
            for k, v in hierarchy_meta.items()
            if k not in ("summing_matrix", "aggregation_matrix")
        }

    return result
