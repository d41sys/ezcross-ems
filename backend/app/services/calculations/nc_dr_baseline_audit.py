"""Pure-Python EU Network Code on Demand Response (NC DR) CBL & 15-Min MTU Auditor.

Implements deterministic, standard-library-only calculations for:
1. ``benchmark_nc_dr_cbl_methods`` — Five canonical Customer Baseline Load (CBL)
   methodologies benchmarked against Dedicated Measurement Device (DMD)
   counterfactual ground truth with exact Aggregator/BRP settlement conservation.
2. ``audit_baseline_gaming_risk`` — Four-indicator pre-event sandbagging,
   Same-Day Adjustment (SDA) manipulation, post-event rebound, and DMD
   unearned-payout auditor with weather-shift normalization.
3. ``evaluate_mtu_15min_settlement_alignment`` — 60-minute hourly baseline vs
   15-minute Market Time Unit (MTU) SDAC/MARI/PICASSO settlement alignment with
   exact energy conservation receipts, peak visibility delta, negative-price
   exposure avoidance, and BRP structural ramp-imbalance reduction.

All floating-point accumulations use ``math.fsum``. Zero DB, I/O, or third-party
framework imports.
"""

from __future__ import annotations

import math
from typing import Any

METHOD_ORDER: tuple[str, ...] = (
    "ten_of_ten",
    "high_4_of_5",
    "middle_4_of_6",
    "same_day_adjusted",
    "weather_regression",
)

METHOD_LABELS: dict[str, str] = {
    "ten_of_ten": "10-of-10 Unadjusted (Baseline)",
    "high_4_of_5": "High 4-of-5",
    "middle_4_of_6": "Middle 4-of-6",
    "same_day_adjusted": "High 4-of-5 + Symmetric SDA",
    "weather_regression": "Weather Regression (HDH/CDH OLS)",
}

_RIDGE_SLOPE_REGULARIZATION = 1e-9
_SETTLEMENT_CONSERVATION_TOL_EUR = 1e-6
_ENERGY_CONSERVATION_TOL_KWH = 1e-9


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    """Validate that ``value`` is a finite real number (rejecting ``bool``)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    numeric = float(value)
    if not math.isfinite(numeric):
        raise ValueError(f"{name} must be a finite number")
    if strictly_positive and numeric <= 0.0:
        raise ValueError(f"{name} must be > 0")
    if min_value is not None and numeric < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and numeric > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    return numeric


def _require_float_list(
    raw: Any,
    name: str,
    *,
    min_len: int = 1,
    expected_len: int | None = None,
    min_value: float | None = None,
) -> list[float]:
    """Validate a sequence of finite floats."""
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{name} must be a list of finite numbers")
    if len(raw) < min_len:
        raise ValueError(f"{name} must contain at least {min_len} values")
    if expected_len is not None and len(raw) != expected_len:
        raise ValueError(f"{name} must have length {expected_len}, got {len(raw)}")
    return [
        _require_finite_float(item, f"{name}[{idx}]", min_value=min_value)
        for idx, item in enumerate(raw)
    ]


def _require_day_matrix(
    raw: Any,
    name: str,
    *,
    min_days: int,
    expected_days: int | None = None,
    expected_steps: int | None = None,
    min_value: float | None = None,
) -> list[list[float]]:
    """Validate a 2D list of daily step profiles with uniform row lengths."""
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{name} must be a list of daily profiles")
    if len(raw) < min_days:
        raise ValueError(f"{name} must contain at least {min_days} days")
    if expected_days is not None and len(raw) != expected_days:
        raise ValueError(f"{name} must contain {expected_days} days, got {len(raw)}")

    rows: list[list[float]] = []
    step_count = expected_steps
    for day_idx, day in enumerate(raw):
        parsed = _require_float_list(
            day,
            f"{name}[{day_idx}]",
            min_len=4,
            expected_len=step_count,
            min_value=min_value,
        )
        if step_count is None:
            step_count = len(parsed)
        rows.append(parsed)
    return rows


def _require_sorted_unique_indices(
    raw: Any,
    name: str,
    *,
    n_steps: int,
    allow_empty: bool = False,
) -> list[int]:
    """Validate sorted unique step indices inside ``[0, n_steps - 1]``."""
    if not isinstance(raw, (list, tuple)):
        raise ValueError(f"{name} must be a list of integer step indices")
    if not raw and not allow_empty:
        raise ValueError(f"{name} must not be empty")
    parsed: list[int] = []
    prev = -1
    for pos, item in enumerate(raw):
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError(f"{name}[{pos}] must be an integer")
        if item < 0 or item >= n_steps:
            raise ValueError(f"{name}[{pos}]={item} is out of range [0, {n_steps - 1}]")
        if item <= prev:
            raise ValueError(f"{name} must be strictly increasing unique indices")
        parsed.append(item)
        prev = item
    return parsed


def _default_pre_event_indices(
    event_indices: list[int],
    dt_hours: float,
) -> list[int]:
    """Build default pre-event window (up to 3 hours immediately before event)."""
    first_event = event_indices[0]
    if first_event <= 0:
        raise ValueError(
            "pre_event_window_indices cannot be inferred when event starts at step 0"
        )
    window_steps = max(1, int(round(3.0 / dt_hours)))
    start = max(0, first_event - window_steps)
    return list(range(start, first_event))


def _default_post_event_indices(
    event_indices: list[int],
    n_steps: int,
    dt_hours: float,
) -> list[int]:
    """Build default post-event rebound window (up to 2 hours immediately after event)."""
    after_start = event_indices[-1] + 1
    if after_start >= n_steps:
        return []
    window_steps = max(1, int(round(2.0 / dt_hours)))
    end = min(n_steps, after_start + window_steps)
    return list(range(after_start, end))


def _stepwise_mean(days: list[list[float]], n_steps: int) -> list[float]:
    """Compute step-wise arithmetic mean across daily profiles using ``math.fsum``."""
    n_days = float(len(days))
    return [math.fsum(day[t] for day in days) / n_days for t in range(n_steps)]


def _solve_linear_system_3x3(
    matrix: list[list[float]], rhs: list[float]
) -> list[float]:
    """Solve a 3x3 linear system via Gaussian elimination with partial pivoting."""
    aug = [
        [matrix[0][0], matrix[0][1], matrix[0][2], rhs[0]],
        [matrix[1][0], matrix[1][1], matrix[1][2], rhs[1]],
        [matrix[2][0], matrix[2][1], matrix[2][2], rhs[2]],
    ]

    for col in range(3):
        pivot_row = col
        pivot_abs = abs(aug[col][col])
        for row in range(col + 1, 3):
            cand = abs(aug[row][col])
            if cand > pivot_abs:
                pivot_abs = cand
                pivot_row = row
        if pivot_abs <= 1e-18:
            raise ValueError("Singular normal equations in weather regression CBL")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        pivot = aug[col][col]
        for row in range(col + 1, 3):
            factor = aug[row][col] / pivot
            aug[row][col] = 0.0
            for j in range(col + 1, 4):
                aug[row][j] -= factor * aug[col][j]

    solution = [0.0, 0.0, 0.0]
    for row in range(2, -1, -1):
        tail = math.fsum(aug[row][j] * solution[j] for j in range(row + 1, 3))
        solution[row] = (aug[row][3] - tail) / aug[row][row]
    return solution


def _compute_weather_regression_cbl(
    historical_days_kw: list[list[float]],
    historical_days_temp_c: list[list[float]] | None,
    event_day_temp_c: list[float] | None,
    heating_base_temp_c: float,
    cooling_base_temp_c: float,
    n_steps: int,
) -> tuple[list[float], bool]:
    """Fit per-step regularized OLS ``y = b0 + b1*HDH + b2*CDH`` across history."""
    if historical_days_temp_c is None or event_day_temp_c is None:
        return _stepwise_mean(historical_days_kw, n_steps), False

    n_days = len(historical_days_kw)
    cbl_kw: list[float] = []
    for t in range(n_steps):
        hdh_vals = [
            max(0.0, heating_base_temp_c - historical_days_temp_c[d][t])
            for d in range(n_days)
        ]
        cdh_vals = [
            max(0.0, historical_days_temp_c[d][t] - cooling_base_temp_c)
            for d in range(n_days)
        ]
        y_vals = [historical_days_kw[d][t] for d in range(n_days)]

        s_1 = float(n_days)
        s_h = math.fsum(hdh_vals)
        s_c = math.fsum(cdh_vals)
        s_hh = math.fsum(h * h for h in hdh_vals) + _RIDGE_SLOPE_REGULARIZATION
        s_cc = math.fsum(c * c for c in cdh_vals) + _RIDGE_SLOPE_REGULARIZATION
        s_hc = math.fsum(hdh_vals[d] * cdh_vals[d] for d in range(n_days))

        r_0 = math.fsum(y_vals)
        r_1 = math.fsum(hdh_vals[d] * y_vals[d] for d in range(n_days))
        r_2 = math.fsum(cdh_vals[d] * y_vals[d] for d in range(n_days))

        beta_0, beta_1, beta_2 = _solve_linear_system_3x3(
            [
                [s_1, s_h, s_c],
                [s_h, s_hh, s_hc],
                [s_c, s_hc, s_cc],
            ],
            [r_0, r_1, r_2],
        )

        evt_hdh = max(0.0, heating_base_temp_c - event_day_temp_c[t])
        evt_cdh = max(0.0, event_day_temp_c[t] - cooling_base_temp_c)
        pred = math.fsum([beta_0, beta_1 * evt_hdh, beta_2 * evt_cdh])
        cbl_kw.append(max(0.0, pred))

    return cbl_kw, True


def benchmark_nc_dr_cbl_methods(payload: dict[str, Any]) -> dict[str, Any]:
    """Benchmark 5 canonical EU NC DR CBL methodologies against DMD ground truth.

    Evaluates ``ten_of_ten`` (named unadjusted baseline), ``high_4_of_5``,
    ``middle_4_of_6``, ``same_day_adjusted``, and ``weather_regression`` over
    ``event_window_indices`` with exact zero-sum Aggregator/BRP settlement
    conservation relative to true DMD value.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")

    historical_days_kw = _require_day_matrix(
        payload.get("historical_days_kw"),
        "historical_days_kw",
        min_days=10,
        min_value=0.0,
    )
    n_days = len(historical_days_kw)
    n_steps = len(historical_days_kw[0])

    event_day_metered_kw = _require_float_list(
        payload.get("event_day_metered_kw"),
        "event_day_metered_kw",
        expected_len=n_steps,
        min_value=0.0,
    )
    counterfactual_true_load_kw = _require_float_list(
        payload.get("counterfactual_true_load_kw"),
        "counterfactual_true_load_kw",
        expected_len=n_steps,
        min_value=0.0,
    )
    dt_hours = _require_finite_float(
        payload.get("dt_hours", 1.0), "dt_hours", strictly_positive=True
    )
    dr_price = _require_finite_float(
        payload.get("dr_activation_price_eur_per_mwh", 180.0),
        "dr_activation_price_eur_per_mwh",
        min_value=0.0,
    )
    brp_imbalance_price = _require_finite_float(
        payload.get("brp_imbalance_price_eur_per_mwh", 120.0),
        "brp_imbalance_price_eur_per_mwh",
        min_value=0.0,
    )
    sda_cap_fraction = _require_finite_float(
        payload.get("sda_cap_fraction", 0.20),
        "sda_cap_fraction",
        min_value=0.0,
        max_value=1.0,
    )
    heating_base_temp_c = _require_finite_float(
        payload.get("heating_base_temp_c", 18.0), "heating_base_temp_c"
    )
    cooling_base_temp_c = _require_finite_float(
        payload.get("cooling_base_temp_c", 22.0), "cooling_base_temp_c"
    )
    if heating_base_temp_c > cooling_base_temp_c:
        raise ValueError("heating_base_temp_c must be <= cooling_base_temp_c")

    event_window_indices = _require_sorted_unique_indices(
        payload.get("event_window_indices"),
        "event_window_indices",
        n_steps=n_steps,
    )
    raw_pre = payload.get("pre_event_window_indices")
    if raw_pre is None:
        pre_event_window_indices = _default_pre_event_indices(
            event_window_indices, dt_hours
        )
    else:
        pre_event_window_indices = _require_sorted_unique_indices(
            raw_pre,
            "pre_event_window_indices",
            n_steps=n_steps,
        )
    if pre_event_window_indices[-1] >= event_window_indices[0]:
        raise ValueError(
            "pre_event_window_indices must strictly precede event_window_indices"
        )

    raw_hist_temp = payload.get("historical_days_temp_c")
    raw_evt_temp = payload.get("event_day_temp_c")
    if (raw_hist_temp is None) != (raw_evt_temp is None):
        raise ValueError(
            "historical_days_temp_c and event_day_temp_c must both be provided or both omitted"
        )
    historical_days_temp_c: list[list[float]] | None = None
    event_day_temp_c: list[float] | None = None
    if raw_hist_temp is not None and raw_evt_temp is not None:
        historical_days_temp_c = _require_day_matrix(
            raw_hist_temp,
            "historical_days_temp_c",
            min_days=10,
            expected_days=n_days,
            expected_steps=n_steps,
        )
        event_day_temp_c = _require_float_list(
            raw_evt_temp,
            "event_day_temp_c",
            expected_len=n_steps,
        )

    # 1. ten_of_ten (10 most recent historical days)
    recent_10 = historical_days_kw[-10:]
    cbl_ten_of_ten = _stepwise_mean(recent_10, n_steps)

    # 2. high_4_of_5 (top 4 event-window energy days of 5 most recent days)
    recent_5 = historical_days_kw[-5:]
    ranked_5 = sorted(
        enumerate(recent_5),
        key=lambda pair: (
            math.fsum(pair[1][t] * dt_hours for t in event_window_indices),
            pair[0],
        ),
        reverse=True,
    )
    high_4_days = [day for _, day in ranked_5[:4]]
    cbl_high_4_of_5 = _stepwise_mean(high_4_days, n_steps)

    # 3. middle_4_of_6 (drop highest and lowest event-window energy of 6 most recent days)
    recent_6 = historical_days_kw[-6:]
    ranked_6 = sorted(
        enumerate(recent_6),
        key=lambda pair: (
            math.fsum(pair[1][t] * dt_hours for t in event_window_indices),
            pair[0],
        ),
    )
    middle_4_days = [day for _, day in ranked_6[1:5]]
    cbl_middle_4_of_6 = _stepwise_mean(middle_4_days, n_steps)

    # 4. same_day_adjusted (High 4-of-5 scaled by symmetrically capped pre-event ratio)
    n_pre = float(len(pre_event_window_indices))
    pre_metered_mean = (
        math.fsum(event_day_metered_kw[t] for t in pre_event_window_indices) / n_pre
    )
    pre_cbl_mean = (
        math.fsum(cbl_high_4_of_5[t] for t in pre_event_window_indices) / n_pre
    )
    if pre_cbl_mean <= 1e-12:
        sda_raw_ratio = 1.0
    else:
        sda_raw_ratio = pre_metered_mean / pre_cbl_mean
    lower_bound = 1.0 - sda_cap_fraction
    upper_bound = 1.0 + sda_cap_fraction
    sda_applied_ratio = max(lower_bound, min(upper_bound, sda_raw_ratio))
    sda_was_capped = (
        sda_raw_ratio < lower_bound - 1e-12 or sda_raw_ratio > upper_bound + 1e-12
    )
    cbl_same_day_adjusted = [
        max(0.0, value * sda_applied_ratio) for value in cbl_high_4_of_5
    ]

    # 5. weather_regression (per-step regularized HDH/CDH OLS)
    cbl_weather_regression, weather_used_temperature = _compute_weather_regression_cbl(
        historical_days_kw=historical_days_kw,
        historical_days_temp_c=historical_days_temp_c,
        event_day_temp_c=event_day_temp_c,
        heating_base_temp_c=heating_base_temp_c,
        cooling_base_temp_c=cooling_base_temp_c,
        n_steps=n_steps,
    )

    cbl_curves: dict[str, list[float]] = {
        "ten_of_ten": cbl_ten_of_ten,
        "high_4_of_5": cbl_high_4_of_5,
        "middle_4_of_6": cbl_middle_4_of_6,
        "same_day_adjusted": cbl_same_day_adjusted,
        "weather_regression": cbl_weather_regression,
    }

    # Ground-truth DMD metrics over event window
    n_evt = float(len(event_window_indices))
    true_curtailment_kwh = math.fsum(
        max(0.0, counterfactual_true_load_kw[t] - event_day_metered_kw[t]) * dt_hours
        for t in event_window_indices
    )
    mean_true_event_kw = (
        math.fsum(counterfactual_true_load_kw[t] for t in event_window_indices) / n_evt
    )
    dr_price_eur_per_kwh = dr_price / 1000.0
    brp_imb_eur_per_kwh = brp_imbalance_price / 1000.0
    fair_dmd_value_eur = true_curtailment_kwh * dr_price_eur_per_kwh

    method_results: list[dict[str, Any]] = []
    for method_id in METHOD_ORDER:
        curve = cbl_curves[method_id]
        claimed_curtailment_kwh = math.fsum(
            max(0.0, curve[t] - event_day_metered_kw[t]) * dt_hours
            for t in event_window_indices
        )
        signed_curtailment_error_kwh = claimed_curtailment_kwh - true_curtailment_kwh
        bias_kw = (
            math.fsum(
                curve[t] - counterfactual_true_load_kw[t] for t in event_window_indices
            )
            / n_evt
        )
        mae_kw = (
            math.fsum(
                abs(curve[t] - counterfactual_true_load_kw[t])
                for t in event_window_indices
            )
            / n_evt
        )
        rmse_kw = math.sqrt(
            math.fsum(
                (curve[t] - counterfactual_true_load_kw[t]) ** 2
                for t in event_window_indices
            )
            / n_evt
        )
        if mean_true_event_kw > 1e-12:
            relative_bias_pct = (bias_kw / mean_true_event_kw) * 100.0
            rrmse_pct = (rmse_kw / mean_true_event_kw) * 100.0
        else:
            relative_bias_pct = 0.0
            rrmse_pct = 0.0

        aggregator_settlement_eur = claimed_curtailment_kwh * dr_price_eur_per_kwh
        brp_transfer_eur = (
            true_curtailment_kwh - claimed_curtailment_kwh
        ) * dr_price_eur_per_kwh
        conservation_err_eur = abs(
            math.fsum([aggregator_settlement_eur, brp_transfer_eur])
            - fair_dmd_value_eur
        )
        settlement_conserved = conservation_err_eur <= _SETTLEMENT_CONSERVATION_TOL_EUR
        brp_imbalance_exposure_eur = (
            abs(signed_curtailment_error_kwh) * brp_imb_eur_per_kwh
        )

        entry: dict[str, Any] = {
            "method_id": method_id,
            "method_label": METHOD_LABELS[method_id],
            "cbl_kw": curve,
            "event_window_cbl_kw": [curve[t] for t in event_window_indices],
            "true_curtailment_kwh": true_curtailment_kwh,
            "claimed_curtailment_kwh": claimed_curtailment_kwh,
            "signed_curtailment_error_kwh": signed_curtailment_error_kwh,
            "bias_kw": bias_kw,
            "relative_bias_pct": relative_bias_pct,
            "rrmse_pct": rrmse_pct,
            "mae_kw": mae_kw,
            "fair_dmd_value_eur": fair_dmd_value_eur,
            "aggregator_settlement_eur": aggregator_settlement_eur,
            "brp_transfer_eur": brp_transfer_eur,
            "settlement_conservation_error_eur": conservation_err_eur,
            "settlement_conserved": settlement_conserved,
            "brp_imbalance_exposure_eur": brp_imbalance_exposure_eur,
        }
        if method_id == "weather_regression":
            entry["used_temperature"] = weather_used_temperature
        method_results.append(entry)

    baseline_ref = method_results[0]  # ten_of_ten
    baseline_delta_vs_ten_of_ten: dict[str, dict[str, float]] = {}
    for entry in method_results:
        rrmse_reduction_pct = baseline_ref["rrmse_pct"] - entry["rrmse_pct"]
        abs_error_reduction_eur = abs(baseline_ref["brp_transfer_eur"]) - abs(
            entry["brp_transfer_eur"]
        )
        entry["rrmse_reduction_vs_ten_of_ten_pct"] = rrmse_reduction_pct
        entry["abs_settlement_error_reduction_vs_ten_of_ten_eur"] = (
            abs_error_reduction_eur
        )
        baseline_delta_vs_ten_of_ten[entry["method_id"]] = {
            "rrmse_reduction_pct": rrmse_reduction_pct,
            "abs_settlement_error_reduction_eur": abs_error_reduction_eur,
        }

    best_entry = min(
        method_results,
        key=lambda item: (
            abs(item["brp_transfer_eur"]),
            item["rrmse_pct"],
            METHOD_ORDER.index(item["method_id"]),
        ),
    )

    return {
        "n_historical_days": n_days,
        "n_steps": n_steps,
        "dt_hours": dt_hours,
        "event_window_indices": event_window_indices,
        "pre_event_window_indices": pre_event_window_indices,
        "dr_activation_price_eur_per_mwh": dr_price,
        "brp_imbalance_price_eur_per_mwh": brp_imbalance_price,
        "sda_cap_fraction": sda_cap_fraction,
        "sda_raw_ratio": sda_raw_ratio,
        "sda_applied_ratio": sda_applied_ratio,
        "sda_was_capped": sda_was_capped,
        "weather_regression_used_temperature": weather_used_temperature,
        "true_curtailment_kwh": true_curtailment_kwh,
        "fair_dmd_value_eur": fair_dmd_value_eur,
        "best_method_id": best_entry["method_id"],
        "all_settlements_conserved": all(
            item["settlement_conserved"] for item in method_results
        ),
        "methods": method_results,
        "baseline_delta_vs_ten_of_ten": baseline_delta_vs_ten_of_ten,
    }


def audit_baseline_gaming_risk(payload: dict[str, Any]) -> dict[str, Any]:
    """Audit pre-event sandbagging, SDA manipulation, rebound, and DMD divergence.

    Subtracts ``expected_weather_shift_kw`` before z-score and manipulation
    scoring so legitimate cold/hot weather load shifts remain classified as
    ``"low"`` risk, while unexplained pre-event load inflation triggers
    ``"high"`` risk with positive ``unearned_payout_eur`` and actionable NC DR
    mitigation codes.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")

    benchmark = benchmark_nc_dr_cbl_methods(payload)

    historical_days_kw: list[list[float]] = payload["historical_days_kw"]
    event_day_metered_kw: list[float] = payload["event_day_metered_kw"]
    n_steps = benchmark["n_steps"]
    dt_hours = benchmark["dt_hours"]
    dr_price = benchmark["dr_activation_price_eur_per_mwh"]
    event_window_indices: list[int] = benchmark["event_window_indices"]
    pre_event_window_indices: list[int] = benchmark["pre_event_window_indices"]

    expected_weather_shift_kw = _require_finite_float(
        payload.get("expected_weather_shift_kw", 0.0), "expected_weather_shift_kw"
    )
    raw_dmd_submeter = payload.get("dmd_submeter_curtailment_kwh")
    if raw_dmd_submeter is not None:
        true_dmd_kwh = _require_finite_float(
            raw_dmd_submeter, "dmd_submeter_curtailment_kwh", min_value=0.0
        )
    else:
        true_dmd_kwh = float(benchmark["true_curtailment_kwh"])

    raw_post = payload.get("post_event_window_indices")
    if raw_post is None:
        post_event_window_indices = _default_post_event_indices(
            event_window_indices, n_steps, dt_hours
        )
    else:
        post_event_window_indices = _require_sorted_unique_indices(
            raw_post,
            "post_event_window_indices",
            n_steps=n_steps,
            allow_empty=True,
        )
        if (
            post_event_window_indices
            and post_event_window_indices[0] <= event_window_indices[-1]
        ):
            raise ValueError(
                "post_event_window_indices must strictly follow event_window_indices"
            )

    # Indicator 1: Pre-event inflation z-score (weather-shift adjusted)
    n_pre = float(len(pre_event_window_indices))
    hist_pre_means = [
        math.fsum(day[t] for t in pre_event_window_indices) / n_pre
        for day in historical_days_kw
    ]
    n_hist = float(len(hist_pre_means))
    hist_pre_mean = math.fsum(hist_pre_means) / n_hist
    variance = math.fsum((val - hist_pre_mean) ** 2 for val in hist_pre_means) / max(
        n_hist - 1.0, 1.0
    )
    hist_pre_std = math.sqrt(variance)
    std_floor = max(0.01 * hist_pre_mean, 1e-6)
    effective_std = max(hist_pre_std, std_floor)

    event_pre_mean = (
        math.fsum(event_day_metered_kw[t] for t in pre_event_window_indices) / n_pre
    )
    unexplained_pre_shift_kw = (
        event_pre_mean - hist_pre_mean - expected_weather_shift_kw
    )
    pre_event_inflation_zscore = unexplained_pre_shift_kw / effective_std

    # Indicator 2: SDA manipulation index
    denom = max(hist_pre_mean, 1e-6)
    sda_manipulation_index_raw = unexplained_pre_shift_kw / denom
    sda_manipulation_index = max(0.0, sda_manipulation_index_raw)

    # Extract SDA and 10-of-10 claimed curtailment from benchmark
    methods_by_id = {m["method_id"]: m for m in benchmark["methods"]}
    sda_claimed_kwh = float(
        methods_by_id["same_day_adjusted"]["claimed_curtailment_kwh"]
    )
    ten_of_ten_claimed_kwh = float(
        methods_by_id["ten_of_ten"]["claimed_curtailment_kwh"]
    )

    # Indicator 3: Post-event rebound ratio
    if post_event_window_indices:
        recent_10 = historical_days_kw[-10:]
        hist_post_mean_by_step = {
            t: math.fsum(day[t] for day in recent_10) / 10.0
            for t in post_event_window_indices
        }
        post_event_excess_kwh = math.fsum(
            max(
                0.0,
                event_day_metered_kw[t]
                - (hist_post_mean_by_step[t] + expected_weather_shift_kw),
            )
            * dt_hours
            for t in post_event_window_indices
        )
        post_event_rebound_ratio = (
            post_event_excess_kwh / sda_claimed_kwh if sda_claimed_kwh > 1e-9 else 0.0
        )
    else:
        post_event_excess_kwh = 0.0
        post_event_rebound_ratio = 0.0

    # Indicator 4: DMD divergence and unearned payout
    dmd_divergence_kwh = max(0.0, sda_claimed_kwh - true_dmd_kwh)
    dr_price_eur_per_kwh = dr_price / 1000.0
    unearned_payout_eur = dmd_divergence_kwh * dr_price_eur_per_kwh
    ten_of_ten_overpayment_eur = (
        max(0.0, ten_of_ten_claimed_kwh - true_dmd_kwh) * dr_price_eur_per_kwh
    )
    sda_vs_unadjusted_overpayment_delta_eur = (
        unearned_payout_eur - ten_of_ten_overpayment_eur
    )
    dmd_divergence_ratio = (
        dmd_divergence_kwh / max(true_dmd_kwh, 1e-6)
        if dmd_divergence_kwh > 1e-12
        else 0.0
    )

    # Composite risk score (0..100)
    z_score_pts = min(35.0, max(0.0, (pre_event_inflation_zscore - 1.0) / 3.0) * 35.0)
    sda_manip_pts = min(30.0, max(0.0, (sda_manipulation_index - 0.03) / 0.17) * 30.0)
    dmd_div_pts = min(25.0, max(0.0, (dmd_divergence_ratio - 0.05) / 0.25) * 25.0)
    rebound_pts = min(10.0, max(0.0, (post_event_rebound_ratio - 0.15) / 0.45) * 10.0)
    composite_risk_score = min(
        100.0,
        math.fsum([z_score_pts, sda_manip_pts, dmd_div_pts, rebound_pts]),
    )

    if composite_risk_score >= 60.0:
        risk_tier = "high"
    elif composite_risk_score >= 25.0:
        risk_tier = "moderate"
    else:
        risk_tier = "low"

    mitigation_flags: list[str] = []
    if dmd_divergence_kwh > 1e-6 and (
        risk_tier == "high" or dmd_divergence_ratio >= 0.15
    ):
        mitigation_flags.append("REQUIRE_DMD_SUBMETER")
    if pre_event_inflation_zscore >= 2.0 or sda_manipulation_index >= 0.10:
        mitigation_flags.append("SWITCH_TO_WEATHER_REGRESSION_CBL")
        mitigation_flags.append("CAP_SDA_SYMMETRIC")
    if post_event_rebound_ratio >= 0.30:
        mitigation_flags.append("MONITOR_POST_EVENT_REBOUND")

    return {
        "pre_event_window_indices": pre_event_window_indices,
        "post_event_window_indices": post_event_window_indices,
        "historical_pre_event_mean_kw": hist_pre_mean,
        "historical_pre_event_std_kw": hist_pre_std,
        "event_pre_event_mean_kw": event_pre_mean,
        "expected_weather_shift_kw": expected_weather_shift_kw,
        "unexplained_pre_event_shift_kw": unexplained_pre_shift_kw,
        "pre_event_inflation_zscore": pre_event_inflation_zscore,
        "sda_manipulation_index_raw": sda_manipulation_index_raw,
        "sda_manipulation_index": sda_manipulation_index,
        "post_event_excess_kwh": post_event_excess_kwh,
        "post_event_rebound_ratio": post_event_rebound_ratio,
        "true_dmd_curtailment_kwh": true_dmd_kwh,
        "sda_claimed_curtailment_kwh": sda_claimed_kwh,
        "ten_of_ten_claimed_curtailment_kwh": ten_of_ten_claimed_kwh,
        "dmd_divergence_kwh": dmd_divergence_kwh,
        "dmd_divergence_ratio": dmd_divergence_ratio,
        "unearned_payout_eur": unearned_payout_eur,
        "ten_of_ten_overpayment_eur": ten_of_ten_overpayment_eur,
        "sda_vs_unadjusted_overpayment_delta_eur": sda_vs_unadjusted_overpayment_delta_eur,
        "score_breakdown": {
            "pre_event_zscore_points": z_score_pts,
            "sda_manipulation_points": sda_manip_pts,
            "dmd_divergence_points": dmd_div_pts,
            "post_event_rebound_points": rebound_pts,
        },
        "composite_risk_score": composite_risk_score,
        "risk_tier": risk_tier,
        "mitigation_flags": mitigation_flags,
    }


def evaluate_mtu_15min_settlement_alignment(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare 60-min hourly baseline settlement vs 15-min MTU SDAC/MARI/PICASSO.

    Guarantees exact 15-min vs 60-min net energy conservation (``<= 1e-9 kWh``)
    and ``peak_15min_kw >= peak_60min_kw`` while quantifying intra-hour BESS
    ramp capture, price-volume covariance savings, negative-price export
    avoidance, and BRP structural ramp-imbalance reduction.
    """
    if not isinstance(payload, dict):
        raise ValueError("payload must be a dict")

    load_15 = _require_float_list(
        payload.get("load_15min_kw"),
        "load_15min_kw",
        min_len=4,
        min_value=0.0,
    )
    n_quarters = len(load_15)
    if n_quarters % 4 != 0:
        raise ValueError(
            f"load_15min_kw length must be divisible by 4, got {n_quarters}"
        )
    n_hours = n_quarters // 4

    pv_15 = _require_float_list(
        payload.get("pv_15min_kw"),
        "pv_15min_kw",
        expected_len=n_quarters,
        min_value=0.0,
    )

    raw_bess = payload.get("bess_dispatch_15min_kw")
    if raw_bess is None:
        bess_15 = [0.0] * n_quarters
    else:
        bess_15 = _require_float_list(
            raw_bess,
            "bess_dispatch_15min_kw",
            expected_len=n_quarters,
        )

    price_15 = _require_float_list(
        payload.get("price_15min_eur_per_mwh"),
        "price_15min_eur_per_mwh",
        expected_len=n_quarters,
    )

    raw_imbalance = payload.get("imbalance_price_15min_eur_per_mwh")
    if raw_imbalance is None:
        imbalance_15 = [abs(p) + 25.0 for p in price_15]
    else:
        imbalance_15 = _require_float_list(
            raw_imbalance,
            "imbalance_price_15min_eur_per_mwh",
            expected_len=n_quarters,
            min_value=0.0,
        )

    raw_committed_60 = payload.get("committed_schedule_60min_kw")
    if raw_committed_60 is None:
        committed_60 = [
            0.25 * math.fsum(load_15[q] - pv_15[q] for q in range(4 * h, 4 * h + 4))
            for h in range(n_hours)
        ]
    else:
        committed_60 = _require_float_list(
            raw_committed_60,
            "committed_schedule_60min_kw",
            expected_len=n_hours,
        )

    capacity_tariff = _require_finite_float(
        payload.get("capacity_tariff_eur_per_kw", 0.0),
        "capacity_tariff_eur_per_kw",
        min_value=0.0,
    )

    # Physical 15-min net grid flow (>0 import, <0 export)
    net_15 = [load_15[q] - pv_15[q] - bess_15[q] for q in range(n_quarters)]
    no_bess_net_15 = [load_15[q] - pv_15[q] for q in range(n_quarters)]

    # Exact 60-min block averages
    net_60 = [0.25 * math.fsum(net_15[4 * h : 4 * h + 4]) for h in range(n_hours)]
    price_60 = [0.25 * math.fsum(price_15[4 * h : 4 * h + 4]) for h in range(n_hours)]
    bess_60 = [0.25 * math.fsum(bess_15[4 * h : 4 * h + 4]) for h in range(n_hours)]

    # Exact energy conservation receipt
    total_net_energy_15min_kwh = math.fsum(p * 0.25 for p in net_15)
    total_net_energy_60min_kwh = math.fsum(p * 1.0 for p in net_60)
    energy_conservation_error_kwh = abs(
        total_net_energy_15min_kwh - total_net_energy_60min_kwh
    )
    energy_conserved = energy_conservation_error_kwh <= _ENERGY_CONSERVATION_TOL_KWH

    # Energy cost: 60-min hourly baseline vs 15-min MTU
    energy_cost_60min_eur = math.fsum(
        net_60[h] * (price_60[h] / 1000.0) for h in range(n_hours)
    )
    energy_cost_15min_eur = math.fsum(
        net_15[q] * 0.25 * (price_15[q] / 1000.0) for q in range(n_quarters)
    )
    energy_cost_delta_eur = energy_cost_15min_eur - energy_cost_60min_eur

    # Intra-hour ramp capture and BESS arbitrage uplift
    intra_hour_ramp_capture_kwh = math.fsum(
        abs(bess_15[q] - bess_60[q // 4]) * 0.25 for q in range(n_quarters)
    )
    bess_value_15min_eur = math.fsum(
        bess_15[q] * 0.25 * (price_15[q] / 1000.0) for q in range(n_quarters)
    )
    bess_value_60min_eur = math.fsum(
        bess_60[h] * (price_60[h] / 1000.0) for h in range(n_hours)
    )
    intra_hour_arbitrage_gain_eur = bess_value_15min_eur - bess_value_60min_eur

    # Peak demand visibility & capacity tariff delta (peak_15 >= peak_60 by Jensen)
    peak_60min_kw = max((max(0.0, p) for p in net_60), default=0.0)
    peak_15min_kw = max((max(0.0, p) for p in net_15), default=0.0)
    peak_visibility_delta_kw = peak_15min_kw - peak_60min_kw
    peak_tariff_60min_eur = peak_60min_kw * capacity_tariff
    peak_tariff_15min_eur = peak_15min_kw * capacity_tariff
    peak_tariff_delta_eur = peak_tariff_15min_eur - peak_tariff_60min_eur

    # Negative-price export exposure & BESS avoidance
    negative_price_export_kwh_60min = math.fsum(
        -net_60[h] for h in range(n_hours) if price_60[h] < 0.0 and net_60[h] < 0.0
    )
    negative_price_export_kwh_15min = math.fsum(
        (-net_15[q]) * 0.25
        for q in range(n_quarters)
        if price_15[q] < 0.0 and net_15[q] < 0.0
    )
    negative_price_export_cost_15min_eur = math.fsum(
        (-net_15[q]) * 0.25 * (-price_15[q] / 1000.0)
        for q in range(n_quarters)
        if price_15[q] < 0.0 and net_15[q] < 0.0
    )
    no_bess_negative_export_cost_15min_eur = math.fsum(
        (-no_bess_net_15[q]) * 0.25 * (-price_15[q] / 1000.0)
        for q in range(n_quarters)
        if price_15[q] < 0.0 and no_bess_net_15[q] < 0.0
    )
    negative_price_exposure_avoided_eur = max(
        0.0,
        no_bess_negative_export_cost_15min_eur - negative_price_export_cost_15min_eur,
    )

    # BRP imbalance: 60-min flat schedule vs 15-min MTU shape-aligned schedule
    brp_imbalance_kwh_60min = math.fsum(
        abs(net_15[q] - committed_60[q // 4]) * 0.25 for q in range(n_quarters)
    )
    brp_imbalance_penalty_60min_eur = math.fsum(
        abs(net_15[q] - committed_60[q // 4]) * 0.25 * (imbalance_15[q] / 1000.0)
        for q in range(n_quarters)
    )
    # 15-min MTU schedule eliminates intra-hour structural ramp while retaining hourly mismatch
    brp_imbalance_kwh_15min = math.fsum(
        abs(net_60[q // 4] - committed_60[q // 4]) * 0.25 for q in range(n_quarters)
    )
    brp_imbalance_penalty_15min_eur = math.fsum(
        abs(net_60[q // 4] - committed_60[q // 4]) * 0.25 * (imbalance_15[q] / 1000.0)
        for q in range(n_quarters)
    )
    brp_imbalance_reduction_eur = (
        brp_imbalance_penalty_60min_eur - brp_imbalance_penalty_15min_eur
    )
    brp_imbalance_reduction_pct = (
        ((brp_imbalance_kwh_60min - brp_imbalance_kwh_15min) / brp_imbalance_kwh_60min)
        * 100.0
        if brp_imbalance_kwh_60min > 1e-12
        else 0.0
    )

    # Expanded 60-min step series for quarter-hourly chart overlays
    net_60_expanded = [net_60[q // 4] for q in range(n_quarters)]
    price_60_expanded = [price_60[q // 4] for q in range(n_quarters)]
    committed_60_expanded = [committed_60[q // 4] for q in range(n_quarters)]

    return {
        "n_quarters": n_quarters,
        "n_hours": n_hours,
        "dt_hours": 0.25,
        "total_net_energy_15min_kwh": total_net_energy_15min_kwh,
        "total_net_energy_60min_kwh": total_net_energy_60min_kwh,
        "energy_conservation_error_kwh": energy_conservation_error_kwh,
        "energy_conserved": energy_conserved,
        "energy_cost_60min_eur": energy_cost_60min_eur,
        "energy_cost_15min_eur": energy_cost_15min_eur,
        "energy_cost_delta_eur": energy_cost_delta_eur,
        "intra_hour_ramp_capture_kwh": intra_hour_ramp_capture_kwh,
        "intra_hour_arbitrage_gain_eur": intra_hour_arbitrage_gain_eur,
        "peak_60min_kw": peak_60min_kw,
        "peak_15min_kw": peak_15min_kw,
        "peak_visibility_delta_kw": peak_visibility_delta_kw,
        "capacity_tariff_eur_per_kw": capacity_tariff,
        "peak_tariff_60min_eur": peak_tariff_60min_eur,
        "peak_tariff_15min_eur": peak_tariff_15min_eur,
        "peak_tariff_delta_eur": peak_tariff_delta_eur,
        "negative_price_export_kwh_60min": negative_price_export_kwh_60min,
        "negative_price_export_kwh_15min": negative_price_export_kwh_15min,
        "negative_price_exposure_avoided_eur": negative_price_exposure_avoided_eur,
        "brp_imbalance_kwh_60min": brp_imbalance_kwh_60min,
        "brp_imbalance_kwh_15min": brp_imbalance_kwh_15min,
        "brp_imbalance_penalty_60min_eur": brp_imbalance_penalty_60min_eur,
        "brp_imbalance_penalty_15min_eur": brp_imbalance_penalty_15min_eur,
        "brp_imbalance_reduction_eur": brp_imbalance_reduction_eur,
        "brp_imbalance_reduction_pct": brp_imbalance_reduction_pct,
        "series": {
            "net_15min_kw": net_15,
            "net_60min_expanded_kw": net_60_expanded,
            "price_15min_eur_per_mwh": price_15,
            "price_60min_expanded_eur_per_mwh": price_60_expanded,
            "bess_dispatch_15min_kw": bess_15,
            "committed_60min_expanded_kw": committed_60_expanded,
        },
    }
