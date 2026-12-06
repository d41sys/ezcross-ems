"""ISO 50001 / ISO 50006 EnPI, CUSUM tracking, and ASHRAE 14 / IPMVP Option C M&V engine.

Pure, deterministic calculation module grounded in:
- ASHRAE Guideline 14-2014 (Measurement of Energy, Demand, and Water Savings):
  weather-normalized change-point OLS baseline regression (2P, 3P_H, 3P_C, 5P),
  goodness-of-fit validation (R^2, RMSE, CV(RMSE), NMBE with n - p degrees of
  freedom), and Fractional Savings Uncertainty (FSU).
- EVO IPMVP Option C (Whole Facility): adjusted baseline projection with
  optional non-routine adjustments (NRA) and avoided-energy accounting.
- ISO 50001 / ISO 50006: Energy Performance Indicators (EnPI), Energy Baselines
  (EnB), cumulative sum of avoided energy (CUSUM), and sustained-drift anomaly
  detection.

All public functions are side-effect free, stdlib-only, dict-in / dict-out,
and use ``math.fsum`` with scaled ``math.isclose`` for numerical conservation.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

__all__ = [
    "evaluate_ashrae14_fit",
    "evaluate_ipmvp_mv_study",
    "evaluate_ipmvp_savings_and_cusum",
    "fit_ipmvp_baseline_model",
]

# ---------------------------------------------------------------------------
# Standard constants (ASHRAE Guideline 14-2014 & ISO 50006)
# ---------------------------------------------------------------------------
_ASHRAE14_LIMITS: dict[str, tuple[float, float]] = {
    # (max CV(RMSE) %, max |NMBE| %)
    "monthly": (15.0, 5.0),
    "hourly": (30.0, 10.0),
}
_ASHRAE14_FSU_FACTOR = 1.26
_ASHRAE14_FSU_MAX_PCT = 50.0

_MODEL_PARAMETER_COUNTS: dict[str, int] = {
    "2P": 2,
    "3P_H": 3,
    "3P_C": 3,
    "5P": 5,
}
_MODEL_ALIASES: dict[str, str] = {
    "2P": "2P",
    "3P_H": "3P_H",
    "3P-H": "3P_H",
    "3P_C": "3P_C",
    "3P-C": "3P_C",
    "5P": "5P",
}

_DEFAULT_GRANULARITY = "monthly"
_DEFAULT_CONFIDENCE_LEVEL_PCT = 90.0
_DEFAULT_3P_GRID_STEP_C = 0.5
_DEFAULT_5P_GRID_STEP_C = 1.0
_DEFAULT_MIN_CONSECUTIVE_STEPS = 3
_DEFAULT_ANOMALY_THRESHOLD_KWH = 0.0

_SINGULAR_PIVOT_TOL = 1e-12
_GOLDEN_RATIO_CONJ = (math.sqrt(5.0) - 1.0) / 2.0
_GOLDEN_ITERATIONS = 45
_TOP_CANDIDATES_EXACT_CHECK = 5

# Exact two-tailed Student-t critical values for df = 1..30 at 90% and 95%
_STUDENT_T_90: dict[int, float] = {
    1: 6.313752,
    2: 2.919986,
    3: 2.353363,
    4: 2.131847,
    5: 2.015048,
    6: 1.943180,
    7: 1.894579,
    8: 1.859548,
    9: 1.833113,
    10: 1.812461,
    11: 1.795885,
    12: 1.782288,
    13: 1.770933,
    14: 1.761310,
    15: 1.753050,
    16: 1.745884,
    17: 1.739607,
    18: 1.734064,
    19: 1.729133,
    20: 1.724718,
    21: 1.720743,
    22: 1.717144,
    23: 1.713872,
    24: 1.710882,
    25: 1.708141,
    26: 1.705618,
    27: 1.703288,
    28: 1.701131,
    29: 1.699127,
    30: 1.697261,
}
_STUDENT_T_95: dict[int, float] = {
    1: 12.706205,
    2: 4.302653,
    3: 3.182446,
    4: 2.776445,
    5: 2.570582,
    6: 2.446912,
    7: 2.364624,
    8: 2.306004,
    9: 2.262157,
    10: 2.228139,
    11: 2.200985,
    12: 2.178813,
    13: 2.160369,
    14: 2.144787,
    15: 2.131450,
    16: 2.119905,
    17: 2.109816,
    18: 2.100922,
    19: 2.093024,
    20: 2.085963,
    21: 2.079614,
    22: 2.073873,
    23: 2.068658,
    24: 2.063899,
    25: 2.059539,
    26: 2.055529,
    27: 2.051831,
    28: 2.048407,
    29: 2.045230,
    30: 2.042272,
}
_NORMAL_Z: dict[float, float] = {
    90.0: 1.6448536269514722,
    95.0: 1.959963984540054,
}

_ASHRAE14_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "actual_kwh",
        "predicted_kwh",
        "parameter_count",
        "granularity",
        "confidence_level_pct",
        "t_stat",
        "n_reporting",
        "savings_fraction",
    }
)
_FIT_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "baseline_temp_c",
        "baseline_energy_kwh",
        "model_type",
        "granularity",
        "balance_temp_heat_c",
        "balance_temp_cool_c",
        "candidate_temps_c",
        "grid_step_c",
        "confidence_level_pct",
    }
)
_SAVINGS_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "baseline_model",
        "reporting_temp_c",
        "reporting_energy_kwh",
        "non_routine_adjustments_kwh",
        "enpi_denominator",
        "anomaly_threshold_kwh",
        "min_consecutive_steps",
    }
)
_STUDY_ALLOWED_KEYS: frozenset[str] = frozenset(
    {
        "baseline_temp_c",
        "baseline_energy_kwh",
        "reporting_temp_c",
        "reporting_energy_kwh",
        "model_type",
        "granularity",
        "balance_temp_heat_c",
        "balance_temp_cool_c",
        "candidate_temps_c",
        "grid_step_c",
        "confidence_level_pct",
        "t_stat",
        "non_routine_adjustments_kwh",
        "enpi_denominator",
        "anomaly_threshold_kwh",
        "min_consecutive_steps",
    }
)


# ---------------------------------------------------------------------------
# Validation & numerical helpers
# ---------------------------------------------------------------------------
def _require_mapping(
    value: Any,
    name: str,
    allowed_keys: frozenset[str] | None = None,
) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"'{name}' must be a mapping/dict")
    if allowed_keys is not None:
        unknown = sorted(str(k) for k in value if k not in allowed_keys)
        if unknown:
            raise ValueError(f"Unexpected key(s) in '{name}': {', '.join(unknown)}")
    return value


def _require_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{name}' must be a finite number (not bool)")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"'{name}' must be finite (got {value!r})")
    return result


def _require_positive_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result <= 0.0:
        raise ValueError(f"'{name}' must be strictly positive (got {result})")
    return result


def _require_non_negative_float(value: Any, name: str) -> float:
    result = _require_finite_float(value, name)
    if result < 0.0:
        raise ValueError(f"'{name}' must be non-negative (got {result})")
    return result


def _require_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be a positive integer (not bool)")
    if value <= 0:
        raise ValueError(f"'{name}' must be >= 1 (got {value})")
    return value


def _require_float_sequence(value: Any, name: str) -> list[float]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"'{name}' must be a non-empty sequence of finite numbers")
    if len(value) == 0:
        raise ValueError(f"'{name}' must not be empty")
    return [
        _require_finite_float(item, f"{name}[{idx}]") for idx, item in enumerate(value)
    ]


def _normalize_model_type(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError(
            "'model_type' must be a string ('2P', '3P_H', '3P_C', or '5P')"
        )
    key = value.strip().upper()
    canonical = _MODEL_ALIASES.get(key)
    if canonical is None:
        raise ValueError(
            f"Unsupported model_type {value!r}; expected one of '2P', '3P_H', '3P_C', '5P'"
        )
    return canonical


def _normalize_granularity(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("'granularity' must be 'monthly' or 'hourly'")
    normalized = value.strip().lower()
    if normalized not in _ASHRAE14_LIMITS:
        raise ValueError(
            f"Unsupported granularity {value!r}; expected 'monthly' or 'hourly'"
        )
    return normalized


def _scaled_isclose(
    a: float,
    b: float,
    scale: float = 1.0,
    rel_tol: float = 1e-9,
    abs_tol_base: float = 1e-9,
) -> bool:
    ref_scale = max(abs(scale), abs(a), abs(b), 1.0)
    return math.isclose(
        a, b, rel_tol=rel_tol, abs_tol=max(abs_tol_base, rel_tol * ref_scale)
    )


def _running_fsum(values: Sequence[float]) -> list[float]:
    """Compute exact Shewchuk running cumulative sums via ``math.fsum`` in O(n)."""
    partials: list[float] = []
    cumulative: list[float] = []
    for value in values:
        x = value
        write_idx = 0
        for y in partials:
            if abs(x) < abs(y):
                x, y = y, x
            hi = x + y
            lo = y - (hi - x)
            if lo != 0.0:
                partials[write_idx] = lo
                write_idx += 1
            x = hi
        partials[write_idx:] = [x]
        cumulative.append(math.fsum(partials))
    return cumulative


def _student_t_critical(df: int, confidence_level_pct: float) -> float:
    """Return two-tailed Student-t critical value for ``df >= 1`` at 90% or 95%."""
    if confidence_level_pct not in _NORMAL_Z:
        raise ValueError(
            f"Unsupported confidence_level_pct {confidence_level_pct}; expected 90.0 or 95.0"
        )
    if df <= 30:
        table = _STUDENT_T_90 if confidence_level_pct == 90.0 else _STUDENT_T_95
        return table[df]
    # 4th-order Cornish-Fisher expansion (max error < 3e-8 for df > 30)
    z = _NORMAL_Z[confidence_level_pct]
    z2 = z * z
    z3 = z2 * z
    z5 = z3 * z2
    z7 = z5 * z2
    z9 = z7 * z2
    d = float(df)
    g1 = (z3 + z) / (4.0 * d)
    g2 = (5.0 * z5 + 16.0 * z3 + 3.0 * z) / (96.0 * d * d)
    g3 = (3.0 * z7 + 19.0 * z5 + 17.0 * z3 - 15.0 * z) / (384.0 * d * d * d)
    g4 = (79.0 * z9 + 776.0 * z7 + 1482.0 * z5 - 1920.0 * z3 - 945.0 * z) / (
        92160.0 * d * d * d * d
    )
    return math.fsum((z, g1, g2, g3, g4))


# ---------------------------------------------------------------------------
# Pure stdlib OLS linear solver (column-scaled Gaussian elimination + pivoting)
# ---------------------------------------------------------------------------
def _solve_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Solve ``matrix @ x = rhs`` using Gaussian elimination with partial pivoting.

    Expects a square system where ``matrix`` is unit-diagonal scaled so the
    singularity threshold is scale-invariant.
    """
    k = len(rhs)
    aug = [list(matrix[row]) + [rhs[row]] for row in range(k)]

    for col in range(k):
        pivot_row = col
        pivot_abs = abs(aug[col][col])
        for row in range(col + 1, k):
            cand_abs = abs(aug[row][col])
            if cand_abs > pivot_abs:
                pivot_abs = cand_abs
                pivot_row = row

        if pivot_abs <= _SINGULAR_PIVOT_TOL:
            raise ValueError("Design matrix is singular or collinear")

        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        pivot_val = aug[col][col]
        for row in range(col + 1, k):
            factor = aug[row][col] / pivot_val
            aug[row][col] = 0.0
            for j in range(col + 1, k + 1):
                aug[row][j] -= factor * aug[col][j]

    solution = [0.0] * k
    for row in range(k - 1, -1, -1):
        tail = math.fsum(aug[row][j] * solution[j] for j in range(row + 1, k))
        solution[row] = (aug[row][k] - tail) / aug[row][row]
    return solution


def _solve_normal_equations(
    gram: list[list[float]],
    rhs: list[float],
) -> list[float]:
    """Column-scale normal equations ``(X^T X) beta = X^T y`` and solve."""
    k = len(rhs)
    scales: list[float] = []
    for j in range(k):
        diag = gram[j][j]
        if diag <= 0.0 or not math.isfinite(diag):
            raise ValueError("Design matrix is singular or collinear")
        scales.append(math.sqrt(diag))

    scaled_gram = [
        [gram[i][j] / (scales[i] * scales[j]) for j in range(k)] for i in range(k)
    ]
    scaled_rhs = [rhs[i] / scales[i] for i in range(k)]
    scaled_beta = _solve_linear_system(scaled_gram, scaled_rhs)
    return [scaled_beta[i] / scales[i] for i in range(k)]


def _fit_ols_direct(
    columns: Sequence[Sequence[float]],
    targets: Sequence[float],
) -> tuple[list[float], list[float], list[float], float]:
    """Fit exact OLS coefficients using ``math.fsum`` normal equations.

    Returns ``(beta, predicted, residuals, sse)``.
    """
    k = len(columns)
    n = len(targets)
    gram: list[list[float]] = [[0.0] * k for _ in range(k)]
    rhs: list[float] = [0.0] * k

    for i in range(k):
        col_i = columns[i]
        rhs[i] = math.fsum(col_i[row] * targets[row] for row in range(n))
        for j in range(i, k):
            col_j = columns[j]
            dot = math.fsum(col_i[row] * col_j[row] for row in range(n))
            gram[i][j] = dot
            gram[j][i] = dot

    beta = _solve_normal_equations(gram, rhs)
    predicted = [
        math.fsum(beta[j] * columns[j][row] for j in range(k)) for row in range(n)
    ]
    residuals = [targets[row] - predicted[row] for row in range(n)]
    sse = math.fsum(r * r for r in residuals)
    return beta, predicted, residuals, sse


# ---------------------------------------------------------------------------
# Fast prefix-sum sufficient-statistics evaluator for change-point search
# ---------------------------------------------------------------------------
def _bisect_left(sorted_vals: Sequence[float], target: float) -> int:
    lo = 0
    hi = len(sorted_vals)
    while lo < hi:
        mid = (lo + hi) // 2
        if sorted_vals[mid] < target:
            lo = mid + 1
        else:
            hi = mid
    return lo


def _bisect_right(sorted_vals: Sequence[float], target: float) -> int:
    lo = 0
    hi = len(sorted_vals)
    while lo < hi:
        mid = (lo + hi) // 2
        if sorted_vals[mid] <= target:
            lo = mid + 1
        else:
            hi = mid
    return lo


class _SortedPrefixStats:
    """O(log n) change-point OLS sufficient statistics over temperature-sorted data."""

    __slots__ = (
        "n",
        "mean_y",
        "ss_tot",
        "temps",
        "energies",
        "p_t",
        "p_t2",
        "p_yc",
        "p_tyc",
    )

    def __init__(self, temps: Sequence[float], energy: Sequence[float]) -> None:
        self.n = len(temps)
        self.mean_y = math.fsum(energy) / self.n
        paired = sorted(zip(temps, energy), key=lambda pair: pair[0])
        sorted_t = [pair[0] for pair in paired]
        sorted_e = [pair[1] for pair in paired]
        centered_y = [val - self.mean_y for val in sorted_e]
        self.ss_tot = math.fsum(yc * yc for yc in centered_y)
        self.temps = sorted_t
        self.energies = sorted_e
        self.p_t = [0.0, *_running_fsum(sorted_t)]
        self.p_t2 = [0.0, *_running_fsum([t * t for t in sorted_t])]
        self.p_yc = [0.0, *_running_fsum(centered_y)]
        self.p_tyc = [
            0.0,
            *_running_fsum([t * yc for t, yc in zip(sorted_t, centered_y)]),
        ]

    def eval_3p_h(self, t_bh: float) -> tuple[float, float] | None:
        """Return ``(sse, beta_h)`` for 3P_H at ``t_bh``, or ``None`` if singular."""
        m = _bisect_left(self.temps, t_bh)
        if m == 0:
            return None
        s_h = m * t_bh - self.p_t[m]
        s_h2 = math.fsum((m * t_bh * t_bh, -2.0 * t_bh * self.p_t[m], self.p_t2[m]))
        s_hy = t_bh * self.p_yc[m] - self.p_tyc[m]
        gram = [[float(self.n), s_h], [s_h, s_h2]]
        rhs = [0.0, s_hy]
        try:
            beta_c = _solve_normal_equations(gram, rhs)
        except ValueError:
            return None
        explained = math.fsum(
            (
                2.0 * beta_c[1] * s_hy,
                -(
                    beta_c[0] * beta_c[0] * self.n
                    + 2.0 * beta_c[0] * beta_c[1] * s_h
                    + beta_c[1] * beta_c[1] * s_h2
                ),
            )
        )
        sse = max(0.0, self.ss_tot - explained)
        return sse, beta_c[1]

    def eval_3p_c(self, t_bc: float) -> tuple[float, float] | None:
        """Return ``(sse, beta_c)`` for 3P_C at ``t_bc``, or ``None`` if singular."""
        m = _bisect_right(self.temps, t_bc)
        count_c = self.n - m
        if count_c == 0:
            return None
        sum_t = self.p_t[self.n] - self.p_t[m]
        sum_t2 = self.p_t2[self.n] - self.p_t2[m]
        sum_yc = self.p_yc[self.n] - self.p_yc[m]
        sum_tyc = self.p_tyc[self.n] - self.p_tyc[m]
        s_c = sum_t - count_c * t_bc
        s_c2 = math.fsum((sum_t2, -2.0 * t_bc * sum_t, count_c * t_bc * t_bc))
        s_cy = sum_tyc - t_bc * sum_yc
        gram = [[float(self.n), s_c], [s_c, s_c2]]
        rhs = [0.0, s_cy]
        try:
            beta_c = _solve_normal_equations(gram, rhs)
        except ValueError:
            return None
        explained = math.fsum(
            (
                2.0 * beta_c[1] * s_cy,
                -(
                    beta_c[0] * beta_c[0] * self.n
                    + 2.0 * beta_c[0] * beta_c[1] * s_c
                    + beta_c[1] * beta_c[1] * s_c2
                ),
            )
        )
        sse = max(0.0, self.ss_tot - explained)
        return sse, beta_c[1]

    def eval_5p(self, t_bh: float, t_bc: float) -> tuple[float, float, float] | None:
        """Return ``(sse, beta_h, beta_c)`` for 5P with ``t_bh <= t_bc``, or ``None``."""
        if t_bh > t_bc:
            return None
        m_h = _bisect_left(self.temps, t_bh)
        m_c = _bisect_right(self.temps, t_bc)
        count_c = self.n - m_c
        if m_h == 0 or count_c == 0:
            return None

        s_h = m_h * t_bh - self.p_t[m_h]
        s_h2 = math.fsum(
            (m_h * t_bh * t_bh, -2.0 * t_bh * self.p_t[m_h], self.p_t2[m_h])
        )
        s_hy = t_bh * self.p_yc[m_h] - self.p_tyc[m_h]

        sum_t = self.p_t[self.n] - self.p_t[m_c]
        sum_t2 = self.p_t2[self.n] - self.p_t2[m_c]
        sum_yc = self.p_yc[self.n] - self.p_yc[m_c]
        sum_tyc = self.p_tyc[self.n] - self.p_tyc[m_c]
        s_c = sum_t - count_c * t_bc
        s_c2 = math.fsum((sum_t2, -2.0 * t_bc * sum_t, count_c * t_bc * t_bc))
        s_cy = sum_tyc - t_bc * sum_yc

        gram = [
            [float(self.n), s_h, s_c],
            [s_h, s_h2, 0.0],
            [s_c, 0.0, s_c2],
        ]
        rhs = [0.0, s_hy, s_cy]
        try:
            beta_c = _solve_normal_equations(gram, rhs)
        except ValueError:
            return None

        b0, bh, bc = beta_c
        quad = math.fsum(
            (
                b0 * b0 * self.n,
                bh * bh * s_h2,
                bc * bc * s_c2,
                2.0 * b0 * bh * s_h,
                2.0 * b0 * bc * s_c,
            )
        )
        explained = math.fsum((2.0 * bh * s_hy, 2.0 * bc * s_cy, -quad))
        sse = max(0.0, self.ss_tot - explained)
        return sse, bh, bc


def _build_default_candidate_grid(
    temps: Sequence[float],
    grid_step_c: float,
    max_points: int,
) -> tuple[list[float], float]:
    t_min = min(temps)
    t_max = max(temps)
    span = t_max - t_min
    if span <= 0.0:
        raise ValueError(
            "Design matrix is singular or collinear (constant baseline temperature)"
        )

    effective_step = max(grid_step_c, span / float(max_points))
    start_k = math.floor(t_min / effective_step) + 1
    end_k = math.ceil(t_max / effective_step) - 1
    candidates = [
        k * effective_step
        for k in range(start_k, end_k + 1)
        if t_min < k * effective_step < t_max
    ]

    if len(candidates) < 3:
        unique_t = sorted(set(temps))
        midpoints = [
            0.5 * (unique_t[i] + unique_t[i + 1]) for i in range(len(unique_t) - 1)
        ]
        candidates = sorted(set(candidates) | set(midpoints))
        if len(candidates) >= 2:
            max_gap = max(
                candidates[i + 1] - candidates[i] for i in range(len(candidates) - 1)
            )
            effective_step = max(effective_step, max_gap)
    return candidates, effective_step


def _golden_section_refine_1d(
    lo: float,
    hi: float,
    objective: Callable[[float], float | None],
) -> float | None:
    """Deterministic golden-section search minimizing ``objective(x) -> float | None``."""
    if hi <= lo:
        return None
    a = lo
    b = hi
    c = b - _GOLDEN_RATIO_CONJ * (b - a)
    d = a + _GOLDEN_RATIO_CONJ * (b - a)
    fc = objective(c)
    fd = objective(d)

    for _ in range(_GOLDEN_ITERATIONS):
        if fc is None and fd is None:
            return None
        if fd is None or (fc is not None and fc <= fd):
            b = d
            d = c
            fd = fc
            c = b - _GOLDEN_RATIO_CONJ * (b - a)
            fc = objective(c)
        else:
            a = c
            c = d
            fc = fd
            d = a + _GOLDEN_RATIO_CONJ * (b - a)
            fd = objective(d)

    if fc is None and fd is None:
        return None
    if fd is None or (fc is not None and fc <= fd):
        return c
    return d


def _build_design_columns(
    model_type: str,
    temps: Sequence[float],
    t_bh: float | None,
    t_bc: float | None,
) -> list[list[float]]:
    ones = [1.0] * len(temps)
    if model_type == "2P":
        return [ones, list(temps)]
    if model_type == "3P_H":
        assert t_bh is not None
        return [ones, [max(0.0, t_bh - t) for t in temps]]
    if model_type == "3P_C":
        assert t_bc is not None
        return [ones, [max(0.0, t - t_bc) for t in temps]]
    assert t_bh is not None and t_bc is not None
    return [
        ones,
        [max(0.0, t_bh - t) for t in temps],
        [max(0.0, t - t_bc) for t in temps],
    ]


def _line_intersection_at_level(
    xs: Sequence[float],
    ys: Sequence[float],
    level: float,
    lo: float,
    hi: float,
) -> float | None:
    """Fit ``y = a + s * x`` and return ``x`` where ``y == level`` if inside ``[lo, hi]``."""
    if len(xs) < 2:
        return None
    try:
        beta, _, _, _ = _fit_ols_direct([[1.0] * len(xs), list(xs)], ys)
    except ValueError:
        return None
    slope = beta[1]
    if abs(slope) <= _SINGULAR_PIVOT_TOL:
        return None
    x_star = (level - beta[0]) / slope
    return x_star if lo <= x_star <= hi else None


def _polish_3p_change_point(
    model_type: str,
    stats: _SortedPrefixStats,
    cand_temp: float,
) -> float | None:
    """Closed-form intersection polish for an active 3P temperature partition."""
    if model_type == "3P_H":
        m = _bisect_left(stats.temps, cand_temp)
        if m < 2 or m >= stats.n:
            return None
        beta_0 = math.fsum(stats.energies[m:]) / float(stats.n - m)
        return _line_intersection_at_level(
            stats.temps[:m],
            stats.energies[:m],
            beta_0,
            stats.temps[m - 1],
            stats.temps[m],
        )

    m = _bisect_right(stats.temps, cand_temp)
    if m < 1 or stats.n - m < 2:
        return None
    beta_0 = math.fsum(stats.energies[:m]) / float(m)
    return _line_intersection_at_level(
        stats.temps[m:], stats.energies[m:], beta_0, stats.temps[m - 1], stats.temps[m]
    )


def _polish_5p_change_points(
    stats: _SortedPrefixStats,
    cand_bh: float,
    cand_bc: float,
    fixed_t_bh: float | None,
    fixed_t_bc: float | None,
) -> tuple[float, float] | None:
    """Closed-form intersection polish for an active 5P temperature partition."""
    m_h = _bisect_left(stats.temps, cand_bh)
    m_c = _bisect_right(stats.temps, cand_bc)
    if m_h >= m_c:
        return None
    beta_0 = math.fsum(stats.energies[m_h:m_c]) / float(m_c - m_h)

    pol_bh = cand_bh
    if fixed_t_bh is None and m_h >= 2:
        exact_bh = _line_intersection_at_level(
            stats.temps[:m_h],
            stats.energies[:m_h],
            beta_0,
            stats.temps[m_h - 1],
            stats.temps[m_h],
        )
        if exact_bh is not None:
            pol_bh = exact_bh

    pol_bc = cand_bc
    if fixed_t_bc is None and stats.n - m_c >= 2:
        exact_bc = _line_intersection_at_level(
            stats.temps[m_c:],
            stats.energies[m_c:],
            beta_0,
            stats.temps[m_c - 1],
            stats.temps[m_c],
        )
        if exact_bc is not None:
            pol_bc = exact_bc

    if pol_bh <= pol_bc and (pol_bh != cand_bh or pol_bc != cand_bc):
        return pol_bh, pol_bc
    return None


def _select_best_3p_change_point(
    model_type: str,
    temps: Sequence[float],
    energy: Sequence[float],
    stats: _SortedPrefixStats,
    candidates: Sequence[float],
    allow_refinement: bool,
    step_c: float,
) -> float:
    eval_fn = stats.eval_3p_h if model_type == "3P_H" else stats.eval_3p_c
    positive_hits: list[tuple[float, float]] = []
    any_hits: list[tuple[float, float]] = []

    for cand in candidates:
        res = eval_fn(cand)
        if res is None:
            continue
        sse, slope = res
        any_hits.append((sse, cand))
        if slope > 0.0:
            positive_hits.append((sse, cand))

    pool = positive_hits if positive_hits else any_hits
    if not pool:
        raise ValueError(
            f"No valid non-singular change-point found for model_type={model_type!r}"
        )

    pool.sort(key=lambda item: (item[0], item[1]))
    top = pool[:_TOP_CANDIDATES_EXACT_CHECK]

    best_temp = top[0][1]
    best_sse = math.inf
    for _, cand in top:
        cols = _build_design_columns(
            model_type,
            temps,
            cand if model_type == "3P_H" else None,
            cand if model_type == "3P_C" else None,
        )
        try:
            _, _, _, exact_sse = _fit_ols_direct(cols, energy)
        except ValueError:
            continue
        if exact_sse < best_sse:
            best_sse = exact_sse
            best_temp = cand

    exact_zero_tol = 1e-24 * max(stats.ss_tot, 1.0)
    if allow_refinement and best_sse > exact_zero_tol:
        t_min = stats.temps[0]
        t_max = stats.temps[-1]
        lo = max(t_min, best_temp - step_c)
        hi = min(t_max, best_temp + step_c)

        def _obj(x: float) -> float | None:
            r = eval_fn(x)
            if r is None:
                return None
            if positive_hits and r[1] <= 0.0:
                return None
            return r[0]

        refined = _golden_section_refine_1d(lo, hi, _obj)
        probe_temps = [refined] if refined is not None else []
        if refined is not None:
            polished = _polish_3p_change_point(model_type, stats, refined)
            if polished is not None:
                probe_temps.append(polished)

        for probe in probe_temps:
            cols = _build_design_columns(
                model_type,
                temps,
                probe if model_type == "3P_H" else None,
                probe if model_type == "3P_C" else None,
            )
            try:
                _, _, _, probe_sse = _fit_ols_direct(cols, energy)
            except ValueError:
                continue
            if probe_sse < best_sse:
                best_sse = probe_sse
                best_temp = probe

    return best_temp


def _select_best_5p_change_points(
    temps: Sequence[float],
    energy: Sequence[float],
    stats: _SortedPrefixStats,
    fixed_t_bh: float | None,
    fixed_t_bc: float | None,
    candidates: Sequence[float],
    allow_refinement: bool,
    step_c: float,
) -> tuple[float, float]:
    h_cands = [fixed_t_bh] if fixed_t_bh is not None else list(candidates)
    c_cands = [fixed_t_bc] if fixed_t_bc is not None else list(candidates)

    positive_hits: list[tuple[float, float, float]] = []
    any_hits: list[tuple[float, float, float]] = []

    for t_bh in h_cands:
        for t_bc in c_cands:
            if t_bh > t_bc:
                continue
            res = stats.eval_5p(t_bh, t_bc)
            if res is None:
                continue
            sse, bh, bc = res
            any_hits.append((sse, t_bh, t_bc))
            if bh > 0.0 and bc > 0.0:
                positive_hits.append((sse, t_bh, t_bc))

    pool = positive_hits if positive_hits else any_hits
    if not pool:
        raise ValueError(
            "No valid non-singular change-point pair found for model_type='5P'"
        )

    pool.sort(key=lambda item: (item[0], item[1], item[2]))
    top = pool[:_TOP_CANDIDATES_EXACT_CHECK]

    best_bh = top[0][1]
    best_bc = top[0][2]
    best_sse = math.inf
    for _, cand_bh, cand_bc in top:
        cols = _build_design_columns("5P", temps, cand_bh, cand_bc)
        try:
            _, _, _, exact_sse = _fit_ols_direct(cols, energy)
        except ValueError:
            continue
        if exact_sse < best_sse:
            best_sse = exact_sse
            best_bh = cand_bh
            best_bc = cand_bc

    exact_zero_tol = 1e-24 * max(stats.ss_tot, 1.0)
    if allow_refinement and best_sse > exact_zero_tol:
        t_min = stats.temps[0]
        t_max = stats.temps[-1]
        cur_bh = best_bh
        cur_bc = best_bc
        require_pos = bool(positive_hits)

        for _ in range(8):
            prev_bh = cur_bh
            prev_bc = cur_bc
            if fixed_t_bh is None:
                lo_h = max(t_min, cur_bh - step_c)
                hi_h = min(cur_bc, cur_bh + step_c)

                def _obj_h(x: float, bc_fixed: float = cur_bc) -> float | None:
                    r = stats.eval_5p(x, bc_fixed)
                    if r is None:
                        return None
                    if require_pos and (r[1] <= 0.0 or r[2] <= 0.0):
                        return None
                    return r[0]

                ref_h = _golden_section_refine_1d(lo_h, hi_h, _obj_h)
                if ref_h is not None:
                    cur_bh = ref_h

            if fixed_t_bc is None:
                lo_c = max(cur_bh, cur_bc - step_c)
                hi_c = min(t_max, cur_bc + step_c)

                def _obj_c(x: float, bh_fixed: float = cur_bh) -> float | None:
                    r = stats.eval_5p(bh_fixed, x)
                    if r is None:
                        return None
                    if require_pos and (r[1] <= 0.0 or r[2] <= 0.0):
                        return None
                    return r[0]

                ref_c = _golden_section_refine_1d(lo_c, hi_c, _obj_c)
                if ref_c is not None:
                    cur_bc = ref_c

            if abs(cur_bh - prev_bh) + abs(cur_bc - prev_bc) <= 1e-10:
                break

        probe_pairs: list[tuple[float, float]] = [(cur_bh, cur_bc)]
        polished_pair = _polish_5p_change_points(
            stats, cur_bh, cur_bc, fixed_t_bh, fixed_t_bc
        )
        if polished_pair is not None:
            probe_pairs.append(polished_pair)

        for probe_bh, probe_bc in probe_pairs:
            cols = _build_design_columns("5P", temps, probe_bh, probe_bc)
            try:
                _, _, _, probe_sse = _fit_ols_direct(cols, energy)
            except ValueError:
                continue
            if probe_sse < best_sse:
                best_sse = probe_sse
                best_bh, best_bc = probe_bh, probe_bc

    return best_bh, best_bc


def _predict_baseline_series(
    baseline_model: Mapping[str, Any],
    temps: Sequence[float],
) -> list[float]:
    """Apply a fitted IPMVP baseline model to outdoor dry-bulb temperatures (°C)."""
    model_type = _normalize_model_type(baseline_model.get("model_type"))
    raw_coeffs = baseline_model.get("coefficients")
    coeffs = _require_mapping(raw_coeffs, "baseline_model.coefficients")

    intercept = _require_finite_float(coeffs.get("intercept"), "coefficients.intercept")
    if model_type == "2P":
        slope = _require_finite_float(
            coeffs.get("temp_slope"), "coefficients.temp_slope"
        )
        return [intercept + slope * t for t in temps]

    if model_type == "3P_H":
        heating_slope = _require_finite_float(
            coeffs.get("heating_slope"), "coefficients.heating_slope"
        )
        t_bh = _require_finite_float(
            baseline_model.get("balance_temp_heat_c"),
            "baseline_model.balance_temp_heat_c",
        )
        return [intercept + heating_slope * max(0.0, t_bh - t) for t in temps]

    if model_type == "3P_C":
        cooling_slope = _require_finite_float(
            coeffs.get("cooling_slope"), "coefficients.cooling_slope"
        )
        t_bc = _require_finite_float(
            baseline_model.get("balance_temp_cool_c"),
            "baseline_model.balance_temp_cool_c",
        )
        return [intercept + cooling_slope * max(0.0, t - t_bc) for t in temps]

    heating_slope = _require_finite_float(
        coeffs.get("heating_slope"), "coefficients.heating_slope"
    )
    cooling_slope = _require_finite_float(
        coeffs.get("cooling_slope"), "coefficients.cooling_slope"
    )
    t_bh = _require_finite_float(
        baseline_model.get("balance_temp_heat_c"),
        "baseline_model.balance_temp_heat_c",
    )
    t_bc = _require_finite_float(
        baseline_model.get("balance_temp_cool_c"),
        "baseline_model.balance_temp_cool_c",
    )
    if t_bh > t_bc:
        raise ValueError(
            "baseline_model requires balance_temp_heat_c <= balance_temp_cool_c for '5P'"
        )
    return [
        math.fsum(
            (
                intercept,
                heating_slope * max(0.0, t_bh - t),
                cooling_slope * max(0.0, t - t_bc),
            )
        )
        for t in temps
    ]


def _detect_sustained_drifts(
    avoided_energy_kwh: Sequence[float],
    cusum_kwh: Sequence[float],
    adjusted_baseline_kwh: Sequence[float],
    reporting_energy_kwh: Sequence[float],
    min_consecutive_steps: int,
    anomaly_threshold_kwh: float,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Detect contiguous negative-drift (excess consumption) and positive-drift runs.

    Per-step avoided-energy values within scaled floating-point zero tolerance
    (``_scaled_isclose`` against the local energy scale) are treated as zero so
    numerical roundoff on zero-drift series never triggers false drift events.
    """
    negative_anomalies: list[dict[str, Any]] = []
    positive_events: list[dict[str, Any]] = []

    n = len(avoided_energy_kwh)
    signs: list[int] = []
    for idx in range(n):
        val = avoided_energy_kwh[idx]
        step_scale = max(
            abs(adjusted_baseline_kwh[idx]),
            abs(reporting_energy_kwh[idx]),
            1.0,
        )
        if _scaled_isclose(val, 0.0, scale=step_scale):
            signs.append(0)
        elif val < 0.0:
            signs.append(-1)
        else:
            signs.append(1)

    idx = 0
    while idx < n:
        sign = signs[idx]
        if sign == 0:
            idx += 1
            continue

        start = idx
        while idx < n and signs[idx] == sign:
            idx += 1
        end = idx - 1
        length = end - start + 1

        run_avoided = math.fsum(avoided_energy_kwh[start : end + 1])
        magnitude = abs(run_avoided)
        run_scale = max(
            math.fsum(abs(adjusted_baseline_kwh[k]) for k in range(start, end + 1)),
            math.fsum(abs(reporting_energy_kwh[k]) for k in range(start, end + 1)),
            1.0,
        )
        exceeds_threshold = (
            not _scaled_isclose(magnitude, 0.0, scale=run_scale)
            if anomaly_threshold_kwh == 0.0
            else magnitude >= anomaly_threshold_kwh
        )

        if length >= min_consecutive_steps and exceeds_threshold:
            is_negative = sign < 0
            event: dict[str, Any] = {
                "direction": "negative_drift" if is_negative else "positive_drift",
                "start_index": start,
                "end_index": end,
                "consecutive_steps": length,
                "cumulative_avoided_kwh": run_avoided,
                "magnitude_kwh": magnitude,
                "cusum_at_end_kwh": cusum_kwh[end],
            }
            if is_negative:
                negative_anomalies.append(event)
            else:
                positive_events.append(event)

    return negative_anomalies, positive_events


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def evaluate_ashrae14_fit(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate ASHRAE Guideline 14-2014 baseline goodness-of-fit and FSU.

    Computes ``R^2``, ``RMSE``, ``CV(RMSE)``, and ``NMBE`` using ``n - p``
    degrees of freedom per ASHRAE Guideline 14-2014:

    - ``RMSE = sqrt(sum((y - y_hat)^2) / (n - p))``
    - ``CV(RMSE) [%] = 100 * RMSE / mean_actual``
    - ``NMBE [%] = 100 * sum(y - y_hat) / ((n - p) * mean_actual)``

    Compliance thresholds:
    - ``"monthly"``: ``CV(RMSE) <= 15.0%`` and ``|NMBE| <= 5.0%``
    - ``"hourly"``: ``CV(RMSE) <= 30.0%`` and ``|NMBE| <= 10.0%``

    When ``savings_fraction`` (dimensionless avoided / adjusted-baseline energy
    ratio) is provided, computes ASHRAE 14 Fractional Savings Uncertainty (FSU):

    - ``FSU [%] = t_stat * 1.26 * CV(RMSE) / savings_fraction * sqrt((n + 2) / (n * m))``
    - Statistically significant when ``savings_fraction > 0`` and ``FSU < 50.0%``.

    Args:
        payload: Dict with ``actual_kwh`` (kWh), ``predicted_kwh`` (kWh),
            optional ``parameter_count`` (int, default 2), ``granularity``
            (``"monthly"`` or ``"hourly"``, default ``"monthly"``),
            ``confidence_level_pct`` (90.0 or 95.0, default 90.0) or explicit
            ``t_stat`` (mutually exclusive), optional ``n_reporting`` (int),
            and optional ``savings_fraction`` (float).

    Returns:
        Dict with goodness-of-fit statistics, compliance booleans, and FSU metrics.
    """
    data = _require_mapping(payload, "payload", _ASHRAE14_ALLOWED_KEYS)

    actual = _require_float_sequence(data.get("actual_kwh"), "actual_kwh")
    predicted = _require_float_sequence(data.get("predicted_kwh"), "predicted_kwh")
    if len(actual) != len(predicted):
        raise ValueError(
            f"'actual_kwh' (len={len(actual)}) and 'predicted_kwh' (len={len(predicted)}) "
            "must have the same length"
        )

    n = len(actual)
    raw_p = data.get("parameter_count", 2)
    parameter_count = _require_positive_int(raw_p, "parameter_count")
    if n <= parameter_count:
        raise ValueError(
            f"Insufficient samples: n={n} must be strictly greater than "
            f"parameter_count={parameter_count} (degrees of freedom n - p >= 1)"
        )

    granularity = _normalize_granularity(data.get("granularity", _DEFAULT_GRANULARITY))
    cv_rmse_limit, nmbe_limit = _ASHRAE14_LIMITS[granularity]

    has_t_stat = "t_stat" in data and data["t_stat"] is not None
    has_conf = (
        "confidence_level_pct" in data and data["confidence_level_pct"] is not None
    )
    if has_t_stat and has_conf:
        raise ValueError("Specify either 't_stat' or 'confidence_level_pct', not both")

    df = n - parameter_count
    confidence_level_pct: float | None
    if has_t_stat:
        t_stat = _require_positive_float(data["t_stat"], "t_stat")
        confidence_level_pct = None
    else:
        confidence_level_pct = _require_finite_float(
            data.get("confidence_level_pct", _DEFAULT_CONFIDENCE_LEVEL_PCT),
            "confidence_level_pct",
        )
        t_stat = _student_t_critical(df, confidence_level_pct)

    mean_actual = math.fsum(actual) / n
    if mean_actual <= 0.0:
        raise ValueError(
            f"'actual_kwh' mean must be strictly positive for ASHRAE 14 normalization "
            f"(got {mean_actual})"
        )

    residuals = [a - p for a, p in zip(actual, predicted)]
    ss_res = math.fsum(r * r for r in residuals)
    ss_tot = math.fsum((a - mean_actual) ** 2 for a in actual)

    rmse = math.sqrt(ss_res / df)
    std_actual = math.sqrt(ss_tot / n)
    if _scaled_isclose(
        std_actual, 0.0, scale=mean_actual, rel_tol=1e-12, abs_tol_base=1e-12
    ):
        r_squared = 1.0 if _scaled_isclose(rmse, 0.0, scale=mean_actual) else 0.0
    else:
        r_squared = 1.0 - (ss_res / ss_tot)
    cv_rmse_pct = 100.0 * rmse / mean_actual
    bias_sum = math.fsum(residuals)
    nmbe_pct = 100.0 * bias_sum / (df * mean_actual)

    cv_rmse_compliant = cv_rmse_pct <= cv_rmse_limit
    nmbe_compliant = abs(nmbe_pct) <= nmbe_limit
    ashrae14_compliant = cv_rmse_compliant and nmbe_compliant

    raw_n_rep = data.get("n_reporting")
    n_reporting: int | None = (
        _require_positive_int(raw_n_rep, "n_reporting")
        if raw_n_rep is not None
        else None
    )

    raw_savings_frac = data.get("savings_fraction")
    savings_fraction: float | None = (
        _require_finite_float(raw_savings_frac, "savings_fraction")
        if raw_savings_frac is not None
        else None
    )

    fsu_pct: float | None = None
    savings_statistically_significant: bool | None = None
    if savings_fraction is not None:
        m = n_reporting if n_reporting is not None else n
        n_reporting = m
        if savings_fraction <= 0.0:
            fsu_pct = None
            savings_statistically_significant = False
        else:
            sample_factor = math.sqrt((n + 2.0) / (n * m))
            fsu_pct = (
                t_stat
                * _ASHRAE14_FSU_FACTOR
                * cv_rmse_pct
                / savings_fraction
                * sample_factor
            )
            savings_statistically_significant = fsu_pct < _ASHRAE14_FSU_MAX_PCT

    return {
        "granularity": granularity,
        "n_samples": n,
        "parameter_count": parameter_count,
        "degrees_of_freedom": df,
        "mean_actual": mean_actual,
        "ss_res": ss_res,
        "ss_tot": ss_tot,
        "r_squared": r_squared,
        "rmse": rmse,
        "cv_rmse_pct": cv_rmse_pct,
        "nmbe_pct": nmbe_pct,
        "cv_rmse_limit_pct": cv_rmse_limit,
        "nmbe_limit_pct": nmbe_limit,
        "cv_rmse_compliant": cv_rmse_compliant,
        "nmbe_compliant": nmbe_compliant,
        "ashrae14_compliant": ashrae14_compliant,
        "confidence_level_pct": confidence_level_pct,
        "t_stat": t_stat,
        "n_reporting": n_reporting,
        "savings_fraction": savings_fraction,
        "fsu_pct": fsu_pct,
        "fsu_limit_pct": _ASHRAE14_FSU_MAX_PCT,
        "savings_statistically_significant": savings_statistically_significant,
    }


def fit_ipmvp_baseline_model(payload: dict[str, Any]) -> dict[str, Any]:
    """Fit a weather-normalized IPMVP / ASHRAE 14 baseline OLS regression model.

    Supported models:
    - ``"2P"``: ``E = beta_0 + beta_1 * T``
    - ``"3P_H"``: ``E = beta_0 + beta_h * max(0, T_bh - T)``
    - ``"3P_C"``: ``E = beta_0 + beta_c * max(0, T - T_bc)``
    - ``"5P"``: ``E = beta_0 + beta_h * max(0, T_bh - T) + beta_c * max(0, T - T_bc)``
      with ``T_bh <= T_bc``.

    When a change-point temperature is omitted for ``3P_H``, ``3P_C``, or ``5P``,
    performs a deterministic SSE-minimizing grid search (with local golden-section
    refinement when ``candidate_temps_c`` is not explicitly constrained).

    Args:
        payload: Dict containing ``baseline_temp_c`` (°C), ``baseline_energy_kwh``
            (kWh), ``model_type`` (``"2P"``, ``"3P_H"``, ``"3P_C"``, or ``"5P"``),
            optional ``granularity`` (``"monthly"`` or ``"hourly"``), optional
            ``balance_temp_heat_c`` (°C), ``balance_temp_cool_c`` (°C),
            ``candidate_temps_c`` (°C), ``grid_step_c`` (°C), and
            ``confidence_level_pct`` (90.0 or 95.0).

    Returns:
        Dict with fitted coefficients, change-point temperatures, predictions,
        residuals, SSE, totals, and nested ``ashrae14_fit`` metrics.
    """
    data = _require_mapping(payload, "payload", _FIT_ALLOWED_KEYS)

    temps = _require_float_sequence(data.get("baseline_temp_c"), "baseline_temp_c")
    energy = _require_float_sequence(
        data.get("baseline_energy_kwh"), "baseline_energy_kwh"
    )
    if len(temps) != len(energy):
        raise ValueError(
            f"'baseline_temp_c' (len={len(temps)}) and 'baseline_energy_kwh' "
            f"(len={len(energy)}) must have the same length"
        )

    model_type = _normalize_model_type(data.get("model_type"))
    parameter_count = _MODEL_PARAMETER_COUNTS[model_type]
    if len(temps) <= parameter_count:
        raise ValueError(
            f"Insufficient baseline points for model_type={model_type!r}: "
            f"n={len(temps)} must be > parameter_count={parameter_count}"
        )

    granularity = _normalize_granularity(data.get("granularity", _DEFAULT_GRANULARITY))

    raw_t_bh = data.get("balance_temp_heat_c")
    raw_t_bc = data.get("balance_temp_cool_c")
    raw_cands = data.get("candidate_temps_c")
    raw_step = data.get("grid_step_c")

    if model_type in ("2P", "3P_C") and raw_t_bh is not None:
        raise ValueError(
            f"'balance_temp_heat_c' is not applicable for model_type={model_type!r}"
        )
    if model_type in ("2P", "3P_H") and raw_t_bc is not None:
        raise ValueError(
            f"'balance_temp_cool_c' is not applicable for model_type={model_type!r}"
        )
    if raw_cands is not None and raw_step is not None:
        raise ValueError(
            "Specify either 'candidate_temps_c' or 'grid_step_c', not both"
        )

    fixed_t_bh = (
        _require_finite_float(raw_t_bh, "balance_temp_heat_c")
        if raw_t_bh is not None
        else None
    )
    fixed_t_bc = (
        _require_finite_float(raw_t_bc, "balance_temp_cool_c")
        if raw_t_bc is not None
        else None
    )

    if model_type == "5P" and fixed_t_bh is not None and fixed_t_bc is not None:
        if fixed_t_bh > fixed_t_bc:
            raise ValueError(
                "'balance_temp_heat_c' must be <= 'balance_temp_cool_c' for model_type='5P'"
            )

    needs_search = (
        (model_type == "3P_H" and fixed_t_bh is None)
        or (model_type == "3P_C" and fixed_t_bc is None)
        or (model_type == "5P" and (fixed_t_bh is None or fixed_t_bc is None))
    )
    if not needs_search and (raw_cands is not None or raw_step is not None):
        raise ValueError(
            "'candidate_temps_c' and 'grid_step_c' are only valid when searching "
            "for an omitted change-point temperature"
        )

    t_bh: float | None = fixed_t_bh
    t_bc: float | None = fixed_t_bc

    if needs_search:
        stats = _SortedPrefixStats(temps, energy)
        allow_refinement = raw_cands is None
        default_step = (
            _DEFAULT_5P_GRID_STEP_C if model_type == "5P" else _DEFAULT_3P_GRID_STEP_C
        )
        step_c = (
            _require_positive_float(raw_step, "grid_step_c")
            if raw_step is not None
            else default_step
        )
        if raw_cands is not None:
            candidates = sorted(
                set(_require_float_sequence(raw_cands, "candidate_temps_c"))
            )
            refine_step_c = step_c
        else:
            max_pts = 60 if model_type == "5P" else 200
            candidates, refine_step_c = _build_default_candidate_grid(
                temps, step_c, max_pts
            )

        if model_type == "3P_H":
            t_bh = _select_best_3p_change_point(
                "3P_H",
                temps,
                energy,
                stats,
                candidates,
                allow_refinement,
                refine_step_c,
            )
        elif model_type == "3P_C":
            t_bc = _select_best_3p_change_point(
                "3P_C",
                temps,
                energy,
                stats,
                candidates,
                allow_refinement,
                refine_step_c,
            )
        else:
            t_bh, t_bc = _select_best_5p_change_points(
                temps,
                energy,
                stats,
                fixed_t_bh,
                fixed_t_bc,
                candidates,
                allow_refinement,
                refine_step_c,
            )

    columns = _build_design_columns(model_type, temps, t_bh, t_bc)
    beta, predicted, residuals, sse = _fit_ols_direct(columns, energy)

    coefficients: dict[str, float | None] = {
        "intercept": beta[0],
        "temp_slope": beta[1] if model_type == "2P" else None,
        "heating_slope": beta[1] if model_type in ("3P_H", "5P") else None,
        "cooling_slope": (
            beta[1]
            if model_type == "3P_C"
            else (beta[2] if model_type == "5P" else None)
        ),
    }

    fit_eval_payload: dict[str, Any] = {
        "actual_kwh": energy,
        "predicted_kwh": predicted,
        "parameter_count": parameter_count,
        "granularity": granularity,
    }
    if "confidence_level_pct" in data and data["confidence_level_pct"] is not None:
        fit_eval_payload["confidence_level_pct"] = data["confidence_level_pct"]
    ashrae14_fit = evaluate_ashrae14_fit(fit_eval_payload)

    return {
        "model_type": model_type,
        "parameter_count": parameter_count,
        "coefficients": coefficients,
        "balance_temp_heat_c": t_bh,
        "balance_temp_cool_c": t_bc,
        "change_point_searched": needs_search,
        "predicted_kwh": predicted,
        "residuals_kwh": residuals,
        "sse": sse,
        "baseline_total_kwh": math.fsum(energy),
        "predicted_total_kwh": math.fsum(predicted),
        "ashrae14_fit": ashrae14_fit,
    }


def evaluate_ipmvp_savings_and_cusum(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute IPMVP Option C avoided energy, ISO 50006 EnPI, and CUSUM drift tracking.

    Projects the fitted baseline model onto ``reporting_temp_c`` (°C), applies
    optional non-routine adjustments (``adjusted_baseline_kwh = modeled_baseline_kwh
    + non_routine_adjustments_kwh``), computes per-step avoided energy
    (``adjusted_baseline_kwh - reporting_energy_kwh``), running exact CUSUM via
    ``math.fsum``, ISO 50006 EnPI indicators, sustained drift anomalies, and
    exact conservation reconciliation via scaled ``math.isclose``.

    Args:
        payload: Dict with ``baseline_model`` (output of
            :func:`fit_ipmvp_baseline_model`), ``reporting_temp_c`` (°C),
            ``reporting_energy_kwh`` (kWh), optional
            ``non_routine_adjustments_kwh`` (kWh), optional ``enpi_denominator``
            (positive float, e.g. floor area m^2 or production units; defaults to
            reporting step count), optional ``anomaly_threshold_kwh`` (>= 0 kWh,
            default 0.0), and optional ``min_consecutive_steps`` (>= 1, default 3).

    Returns:
        Dict with reporting-period time series, totals, ISO 50006 EnPI metrics,
        CUSUM sustained-drift anomaly records, and reconciliation booleans.
    """
    data = _require_mapping(payload, "payload", _SAVINGS_ALLOWED_KEYS)

    baseline_model = _require_mapping(data.get("baseline_model"), "baseline_model")
    reporting_temp_c = _require_float_sequence(
        data.get("reporting_temp_c"), "reporting_temp_c"
    )
    reporting_energy_kwh = _require_float_sequence(
        data.get("reporting_energy_kwh"), "reporting_energy_kwh"
    )
    n_rep = len(reporting_temp_c)
    if len(reporting_energy_kwh) != n_rep:
        raise ValueError(
            f"'reporting_temp_c' (len={n_rep}) and 'reporting_energy_kwh' "
            f"(len={len(reporting_energy_kwh)}) must have the same length"
        )

    raw_nra = data.get("non_routine_adjustments_kwh")
    if raw_nra is None:
        nra_kwh = [0.0] * n_rep
    else:
        nra_kwh = _require_float_sequence(raw_nra, "non_routine_adjustments_kwh")
        if len(nra_kwh) != n_rep:
            raise ValueError(
                f"'non_routine_adjustments_kwh' (len={len(nra_kwh)}) must match "
                f"'reporting_energy_kwh' (len={n_rep})"
            )

    raw_denom = data.get("enpi_denominator")
    enpi_denominator = (
        _require_positive_float(raw_denom, "enpi_denominator")
        if raw_denom is not None
        else float(n_rep)
    )

    anomaly_threshold_kwh = _require_non_negative_float(
        data.get("anomaly_threshold_kwh", _DEFAULT_ANOMALY_THRESHOLD_KWH),
        "anomaly_threshold_kwh",
    )
    min_consecutive_steps = _require_positive_int(
        data.get("min_consecutive_steps", _DEFAULT_MIN_CONSECUTIVE_STEPS),
        "min_consecutive_steps",
    )

    modeled_baseline_kwh = _predict_baseline_series(baseline_model, reporting_temp_c)
    adjusted_baseline_kwh = [
        base + adj for base, adj in zip(modeled_baseline_kwh, nra_kwh)
    ]
    avoided_energy_kwh = [
        adj_base - actual
        for adj_base, actual in zip(adjusted_baseline_kwh, reporting_energy_kwh)
    ]
    cusum_kwh = _running_fsum(avoided_energy_kwh)

    total_modeled_baseline_kwh = math.fsum(modeled_baseline_kwh)
    total_nra_kwh = math.fsum(nra_kwh)
    total_adjusted_baseline_kwh = math.fsum(adjusted_baseline_kwh)
    total_reporting_kwh = math.fsum(reporting_energy_kwh)
    total_avoided_kwh = math.fsum(avoided_energy_kwh)

    if total_adjusted_baseline_kwh <= 0.0:
        raise ValueError(
            "total_adjusted_baseline_kwh must be strictly positive to compute "
            f"savings percentage and ISO 50006 EnPI (got {total_adjusted_baseline_kwh})"
        )

    savings_fraction = total_avoided_kwh / total_adjusted_baseline_kwh
    savings_pct = 100.0 * savings_fraction

    enpi_baseline = total_adjusted_baseline_kwh / enpi_denominator
    enpi_reporting = total_reporting_kwh / enpi_denominator
    enpi_ratio = enpi_reporting / enpi_baseline
    enpi_improvement_pct = 100.0 * (enpi_baseline - enpi_reporting) / enpi_baseline

    negative_anomalies, positive_events = _detect_sustained_drifts(
        avoided_energy_kwh=avoided_energy_kwh,
        cusum_kwh=cusum_kwh,
        adjusted_baseline_kwh=adjusted_baseline_kwh,
        reporting_energy_kwh=reporting_energy_kwh,
        min_consecutive_steps=min_consecutive_steps,
        anomaly_threshold_kwh=anomaly_threshold_kwh,
    )

    energy_scale = max(
        abs(total_modeled_baseline_kwh),
        abs(total_nra_kwh),
        abs(total_adjusted_baseline_kwh),
        abs(total_reporting_kwh),
        abs(total_avoided_kwh),
        1.0,
    )
    baseline_adjustment_reconciled = _scaled_isclose(
        total_modeled_baseline_kwh + total_nra_kwh,
        total_adjusted_baseline_kwh,
        scale=energy_scale,
    )
    savings_balance_reconciled = _scaled_isclose(
        total_adjusted_baseline_kwh - total_reporting_kwh,
        total_avoided_kwh,
        scale=energy_scale,
    )
    cusum_terminal_reconciled = _scaled_isclose(
        cusum_kwh[-1],
        total_avoided_kwh,
        scale=energy_scale,
    )
    all_reconciled = (
        baseline_adjustment_reconciled
        and savings_balance_reconciled
        and cusum_terminal_reconciled
    )

    return {
        "n_reporting": n_rep,
        "modeled_baseline_kwh": modeled_baseline_kwh,
        "non_routine_adjustments_kwh": nra_kwh,
        "adjusted_baseline_kwh": adjusted_baseline_kwh,
        "reporting_energy_kwh": reporting_energy_kwh,
        "avoided_energy_kwh": avoided_energy_kwh,
        "cusum_kwh": cusum_kwh,
        "total_modeled_baseline_kwh": total_modeled_baseline_kwh,
        "total_non_routine_adjustments_kwh": total_nra_kwh,
        "total_adjusted_baseline_kwh": total_adjusted_baseline_kwh,
        "total_reporting_kwh": total_reporting_kwh,
        "total_avoided_kwh": total_avoided_kwh,
        "savings_fraction": savings_fraction,
        "savings_pct": savings_pct,
        "enpi_denominator": enpi_denominator,
        "enpi_baseline": enpi_baseline,
        "enpi_reporting": enpi_reporting,
        "enpi_ratio": enpi_ratio,
        "enpi_improvement_pct": enpi_improvement_pct,
        "anomaly_threshold_kwh": anomaly_threshold_kwh,
        "min_consecutive_steps": min_consecutive_steps,
        "anomaly_detected": len(negative_anomalies) > 0,
        "anomalies": negative_anomalies,
        "sustained_positive_drift_detected": len(positive_events) > 0,
        "positive_drift_events": positive_events,
        "reconciliation": {
            "baseline_adjustment_reconciled": baseline_adjustment_reconciled,
            "savings_balance_reconciled": savings_balance_reconciled,
            "cusum_terminal_reconciled": cusum_terminal_reconciled,
            "all_reconciled": all_reconciled,
        },
    }


def evaluate_ipmvp_mv_study(payload: dict[str, Any]) -> dict[str, Any]:
    """Run an end-to-end IPMVP Option C / ASHRAE 14 / ISO 50006 M&V study.

    Orchestrates:
    1. Baseline weather-normalized regression (:func:`fit_ipmvp_baseline_model`)
    2. Reporting-period savings, EnPI, and CUSUM tracking
       (:func:`evaluate_ipmvp_savings_and_cusum`)
    3. Reporting-coupled ASHRAE Guideline 14 validation & FSU significance
       (:func:`evaluate_ashrae14_fit`)

    Args:
        payload: Unified study payload containing baseline series, reporting
            series, model configuration, optional non-routine adjustments,
            EnPI denominator, CUSUM anomaly settings, and confidence level or
            explicit ``t_stat`` (mutually exclusive).

    Returns:
        Complete M&V audit receipt containing ``baseline_model``,
        ``ashrae14_verification``, ``reporting_savings``, and ``audit_summary``.
    """
    data = _require_mapping(payload, "payload", _STUDY_ALLOWED_KEYS)

    has_t_stat = "t_stat" in data and data["t_stat"] is not None
    has_conf = (
        "confidence_level_pct" in data and data["confidence_level_pct"] is not None
    )
    if has_t_stat and has_conf:
        raise ValueError("Specify either 't_stat' or 'confidence_level_pct', not both")

    granularity = _normalize_granularity(data.get("granularity", _DEFAULT_GRANULARITY))

    fit_payload: dict[str, Any] = {
        "baseline_temp_c": data.get("baseline_temp_c"),
        "baseline_energy_kwh": data.get("baseline_energy_kwh"),
        "model_type": data.get("model_type"),
        "granularity": granularity,
    }
    for key in (
        "balance_temp_heat_c",
        "balance_temp_cool_c",
        "candidate_temps_c",
        "grid_step_c",
    ):
        if key in data and data[key] is not None:
            fit_payload[key] = data[key]
    if has_conf:
        fit_payload["confidence_level_pct"] = data["confidence_level_pct"]

    baseline_model = fit_ipmvp_baseline_model(fit_payload)

    savings_payload: dict[str, Any] = {
        "baseline_model": baseline_model,
        "reporting_temp_c": data.get("reporting_temp_c"),
        "reporting_energy_kwh": data.get("reporting_energy_kwh"),
    }
    for key in (
        "non_routine_adjustments_kwh",
        "enpi_denominator",
        "anomaly_threshold_kwh",
        "min_consecutive_steps",
    ):
        if key in data and data[key] is not None:
            savings_payload[key] = data[key]

    reporting_savings = evaluate_ipmvp_savings_and_cusum(savings_payload)

    ashrae14_payload: dict[str, Any] = {
        "actual_kwh": data["baseline_energy_kwh"],
        "predicted_kwh": baseline_model["predicted_kwh"],
        "parameter_count": baseline_model["parameter_count"],
        "granularity": granularity,
        "n_reporting": reporting_savings["n_reporting"],
        "savings_fraction": reporting_savings["savings_fraction"],
    }
    if has_t_stat:
        ashrae14_payload["t_stat"] = data["t_stat"]
    elif has_conf:
        ashrae14_payload["confidence_level_pct"] = data["confidence_level_pct"]

    ashrae14_verification = evaluate_ashrae14_fit(ashrae14_payload)

    all_reconciled = bool(reporting_savings["reconciliation"]["all_reconciled"])
    ashrae14_compliant = bool(ashrae14_verification["ashrae14_compliant"])
    savings_significant = bool(
        ashrae14_verification["savings_statistically_significant"]
    )

    return {
        "standard_references": [
            "ASHRAE Guideline 14-2014",
            "IPMVP Option C (Whole Facility)",
            "ISO 50001 / ISO 50006 EnPI & CUSUM",
        ],
        "granularity": granularity,
        "model_type": baseline_model["model_type"],
        "baseline_model": baseline_model,
        "ashrae14_verification": ashrae14_verification,
        "reporting_savings": reporting_savings,
        "audit_summary": {
            "ashrae14_compliant": ashrae14_compliant,
            "savings_statistically_significant": savings_significant,
            "total_adjusted_baseline_kwh": reporting_savings[
                "total_adjusted_baseline_kwh"
            ],
            "total_reporting_kwh": reporting_savings["total_reporting_kwh"],
            "total_avoided_kwh": reporting_savings["total_avoided_kwh"],
            "savings_pct": reporting_savings["savings_pct"],
            "fsu_pct": ashrae14_verification["fsu_pct"],
            "enpi_improvement_pct": reporting_savings["enpi_improvement_pct"],
            "anomaly_detected": reporting_savings["anomaly_detected"],
            "anomaly_count": len(reporting_savings["anomalies"]),
            "all_reconciled": all_reconciled,
            "mv_verified": ashrae14_compliant
            and savings_significant
            and all_reconciled,
        },
    }
