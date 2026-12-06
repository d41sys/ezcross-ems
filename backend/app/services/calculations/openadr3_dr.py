"""OpenADR 3.0 event/DOE dispatch and High-X-of-Y CBL demand response M&V settlement.

Provides pure, deterministic calculation functions using Python stdlib only:
1. ``resolve_openadr3_events``: OpenADR 3.0 event schedule & payload resolver with
   priority ordering, opt-in/opt-out handling, and conservative min-envelope semantics.
2. ``enforce_dynamic_operating_envelope``: Dynamic Operating Envelope (DOE) import and
   export limit compliance evaluation, clipping, and energy reconciliation.
3. ``compute_high_x_of_y_cbl``: PJM/NAESB/IPMVP High-X-of-Y Customer Baseline Load
   (default High 4 of 5) with optional bounded symmetric/asymmetric same-day adjustment.
4. ``settle_dr_event_mv``: Demand Response Measurement & Verification (M&V) settlement
   with curtailment/rebound decomposition, performance ratio, penalties, and payouts.
5. ``evaluate_openadr3_dr_study``: End-to-end orchestrator returning resolved events,
   DOE compliance, CBL, M&V settlement, and an OpenADR 3.0 ``REPORT`` summary payload.

All functions are side-effect free (no DB access, no I/O) and use ``dict`` in /
``dict`` out interfaces. Interval sums use ``math.fsum`` and reconciliation checks
use scaled ``math.isclose``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# ---------------------------------------------------------------------------
# Module-level constants
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS: float = 0.25
_DEFAULT_ENVELOPE_CONFLICT_MODE: str = "conservative_min"
_DEFAULT_X_DAYS: int = 4
_DEFAULT_Y_DAYS: int = 5
_DEFAULT_ADJUSTMENT_CAP_PCT: float = 20.0
_DEFAULT_SYMMETRIC_ADJUSTMENT: bool = True
_DEFAULT_MIN_PERFORMANCE_RATIO: float = 0.75
_DEFAULT_PROGRAM_ID: str = "openadr3-dr-program"
_DEFAULT_EVENT_ID: str = "dr-event"
_DEFAULT_VEN_ID: str = "ven-site-01"

_RECONCILIATION_REL_TOL: float = 1e-9
_RECONCILIATION_ABS_TOL: float = 1e-12

_VALID_ENVELOPE_CONFLICT_MODES: frozenset[str] = frozenset(
    {"conservative_min", "priority"}
)
_VALID_OPT_STATES: frozenset[str] = frozenset({"opt_in", "opt_out"})
_ENVELOPE_PAYLOAD_TYPES: frozenset[str] = frozenset(
    {"IMPORT_CAPACITY_LIMIT", "EXPORT_CAPACITY_LIMIT"}
)
_NON_NEGATIVE_PAYLOAD_TYPES: frozenset[str] = frozenset(
    {"IMPORT_CAPACITY_LIMIT", "EXPORT_CAPACITY_LIMIT", "GHG"}
)
_ALL_PAYLOAD_TYPES: tuple[str, ...] = (
    "IMPORT_CAPACITY_LIMIT",
    "EXPORT_CAPACITY_LIMIT",
    "LOAD_DISPATCH",
    "PRICE",
    "GHG",
)
_VALID_PAYLOAD_TYPES: frozenset[str] = frozenset(_ALL_PAYLOAD_TYPES)


# ---------------------------------------------------------------------------
# Validation & numerical helpers
# ---------------------------------------------------------------------------
def _reconciles(actual: float, expected: float, *, scale: float = 0.0) -> bool:
    """Return True when ``actual`` and ``expected`` agree within scaled tolerance."""
    abs_tol = max(_RECONCILIATION_ABS_TOL, _RECONCILIATION_REL_TOL * abs(scale))
    return math.isclose(
        actual,
        expected,
        rel_tol=_RECONCILIATION_REL_TOL,
        abs_tol=abs_tol,
    )


def _require_mapping(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    return value


def _require_sequence(value: Any, name: str) -> Sequence[Any]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise ValueError(f"{name} must be a list or sequence")
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def _require_non_empty_str(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    return value


def _require_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite (no NaN or Inf)")
    if strictly_positive and result <= 0.0:
        raise ValueError(f"{name} must be > 0")
    if min_value is not None and result < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and result > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    return result


def _require_float_list(
    value: Any,
    name: str,
    *,
    non_empty: bool = True,
    expected_length: int | None = None,
    min_value: float | None = None,
) -> list[float]:
    seq = _require_sequence(value, name)
    if non_empty and len(seq) == 0:
        raise ValueError(f"{name} must not be empty")
    if expected_length is not None and len(seq) != expected_length:
        raise ValueError(
            f"{name} length ({len(seq)}) must match expected length ({expected_length})"
        )
    return [
        _require_float(item, f"{name}[{idx}]", min_value=min_value)
        for idx, item in enumerate(seq)
    ]


def _require_optional_limit_list(
    value: Any,
    name: str,
    *,
    expected_length: int,
) -> list[float | None]:
    if value is None:
        return [None] * expected_length
    seq = _require_sequence(value, name)
    if len(seq) != expected_length:
        raise ValueError(
            f"{name} length ({len(seq)}) must match expected length ({expected_length})"
        )
    out: list[float | None] = []
    for idx, item in enumerate(seq):
        if item is None:
            out.append(None)
        else:
            out.append(_require_float(item, f"{name}[{idx}]", min_value=0.0))
    return out


def _priority_sort_key(priority: int | None, event_id: str) -> tuple[int, int, str]:
    """Build deterministic priority key: lower int priority wins; None is lowest."""
    if priority is None:
        return (1, 0, event_id)
    return (0, priority, event_id)


def _normalize_zero(value: float) -> float:
    return 0.0 if value == 0.0 else value


# ---------------------------------------------------------------------------
# 1. OpenADR 3.0 Event & Payload Resolver
# ---------------------------------------------------------------------------
def resolve_openadr3_events(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate and resolve OpenADR 3.0 event schedules into per-step signals.

    Args:
        payload: Input dictionary with:
            - ``horizon`` (int): Number of simulation steps (>= 1).
            - ``dt_hours`` (float, optional): Interval duration in hours (> 0, default 0.25).
            - ``envelope_conflict_mode`` (str, optional): ``"conservative_min"`` (default)
              or ``"priority"`` for resolving overlapping ``IMPORT_CAPACITY_LIMIT`` /
              ``EXPORT_CAPACITY_LIMIT`` events.
            - ``events`` (list[dict]): OpenADR 3.0 event definitions containing
              ``event_id``, ``program_id``, optional ``priority`` (int >= 0 or None),
              optional ``opt_state`` (``"opt_in"`` | ``"opt_out"``), and ``intervals``
              (list of ``{start_step, end_step, payloads: [{type, values}]}``).

    Returns:
        Dictionary with resolved per-step arrays for all canonical OpenADR 3.0
        payload types, winning event IDs, opt-in/opt-out lists, and overlap counts.
    """
    data = _require_mapping(payload, "payload")
    if "horizon" not in data:
        raise ValueError("horizon is required")
    horizon = _require_int(data["horizon"], "horizon", min_value=1)

    dt_hours = _require_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        strictly_positive=True,
    )

    conflict_mode_raw = data.get(
        "envelope_conflict_mode", _DEFAULT_ENVELOPE_CONFLICT_MODE
    )
    conflict_mode = _require_non_empty_str(conflict_mode_raw, "envelope_conflict_mode")
    if conflict_mode not in _VALID_ENVELOPE_CONFLICT_MODES:
        raise ValueError(
            "envelope_conflict_mode must be one of 'conservative_min', 'priority'"
        )

    if "events" not in data:
        raise ValueError("events is required")
    raw_events = _require_sequence(data["events"], "events")

    seen_event_ids: set[str] = set()
    opted_in_event_ids: list[str] = []
    opted_out_event_ids: list[str] = []
    active_event_id_set: set[str] = set()

    # Per payload type -> per step -> list of (value, priority_key, event_id)
    candidates: dict[str, list[list[tuple[float, tuple[int, int, str], str]]]] = {
        sig: [[] for _ in range(horizon)] for sig in _ALL_PAYLOAD_TYPES
    }

    for ev_idx, raw_event in enumerate(raw_events):
        ev = _require_mapping(raw_event, f"events[{ev_idx}]")
        if "event_id" not in ev:
            raise ValueError(f"events[{ev_idx}].event_id is required")
        event_id = _require_non_empty_str(ev["event_id"], f"events[{ev_idx}].event_id")
        if event_id in seen_event_ids:
            raise ValueError(f"duplicate event_id: {event_id!r}")
        seen_event_ids.add(event_id)

        if "program_id" not in ev:
            raise ValueError(f"events[{ev_idx}].program_id is required")
        _require_non_empty_str(ev["program_id"], f"events[{ev_idx}].program_id")

        raw_priority = ev.get("priority", None)
        priority: int | None
        if raw_priority is None:
            priority = None
        else:
            priority = _require_int(
                raw_priority, f"events[{ev_idx}].priority", min_value=0
            )

        raw_opt_state = ev.get("opt_state", "opt_in")
        opt_state = _require_non_empty_str(raw_opt_state, f"events[{ev_idx}].opt_state")
        if opt_state not in _VALID_OPT_STATES:
            raise ValueError(
                f"events[{ev_idx}].opt_state must be 'opt_in' or 'opt_out'"
            )

        if "intervals" not in ev:
            raise ValueError(f"events[{ev_idx}].intervals is required")
        raw_intervals = _require_sequence(
            ev["intervals"], f"events[{ev_idx}].intervals"
        )

        # Validate every interval & payload even for opt_out events so malformed
        # schedules never pass silently.
        seen_event_steps: dict[str, set[int]] = {
            sig: set() for sig in _ALL_PAYLOAD_TYPES
        }
        p_key = _priority_sort_key(priority, event_id)
        event_has_active_step = False

        for int_idx, raw_interval in enumerate(raw_intervals):
            interval = _require_mapping(
                raw_interval, f"events[{ev_idx}].intervals[{int_idx}]"
            )
            if "start_step" not in interval or "end_step" not in interval:
                raise ValueError(
                    f"events[{ev_idx}].intervals[{int_idx}] requires start_step and end_step"
                )
            start_step = _require_int(
                interval["start_step"],
                f"events[{ev_idx}].intervals[{int_idx}].start_step",
                min_value=0,
                max_value=horizon - 1,
            )
            end_step = _require_int(
                interval["end_step"],
                f"events[{ev_idx}].intervals[{int_idx}].end_step",
                min_value=start_step + 1,
                max_value=horizon,
            )
            span_len = end_step - start_step

            if "payloads" not in interval:
                raise ValueError(
                    f"events[{ev_idx}].intervals[{int_idx}].payloads is required"
                )
            raw_payloads = _require_sequence(
                interval["payloads"],
                f"events[{ev_idx}].intervals[{int_idx}].payloads",
            )

            for pl_idx, raw_pl in enumerate(raw_payloads):
                pl_name = f"events[{ev_idx}].intervals[{int_idx}].payloads[{pl_idx}]"
                pl = _require_mapping(raw_pl, pl_name)
                if "type" not in pl:
                    raise ValueError(f"{pl_name}.type is required")
                sig_type = _require_non_empty_str(pl["type"], f"{pl_name}.type")
                if sig_type not in _VALID_PAYLOAD_TYPES:
                    raise ValueError(
                        f"unsupported OpenADR 3.0 payload type: {sig_type!r}"
                    )

                if "values" not in pl:
                    raise ValueError(f"{pl_name}.values is required")
                min_val = 0.0 if sig_type in _NON_NEGATIVE_PAYLOAD_TYPES else None
                values = _require_float_list(
                    pl["values"],
                    f"{pl_name}.values",
                    non_empty=True,
                    min_value=min_val,
                )
                if len(values) not in (1, span_len):
                    raise ValueError(
                        f"{pl_name}.values length ({len(values)}) must be 1 or "
                        f"match interval length ({span_len})"
                    )

                step_tracker = seen_event_steps[sig_type]
                for offset in range(span_len):
                    step = start_step + offset
                    if step in step_tracker:
                        raise ValueError(
                            f"event {event_id!r} has duplicate {sig_type} payload at step {step}"
                        )
                    step_tracker.add(step)
                    if opt_state == "opt_in":
                        val = values[0] if len(values) == 1 else values[offset]
                        candidates[sig_type][step].append(
                            (_normalize_zero(val), p_key, event_id)
                        )
                        event_has_active_step = True

        if opt_state == "opt_out":
            opted_out_event_ids.append(event_id)
        else:
            opted_in_event_ids.append(event_id)
            if event_has_active_step:
                active_event_id_set.add(event_id)

    resolved_signals: dict[str, list[float | None]] = {}
    winning_event_ids: dict[str, list[str | None]] = {}
    active_steps_by_signal: dict[str, int] = {}
    overlap_steps_by_signal: dict[str, int] = {}

    for sig_type in _ALL_PAYLOAD_TYPES:
        sig_values: list[float | None] = [None] * horizon
        sig_winners: list[str | None] = [None] * horizon
        active_count = 0
        overlap_count = 0
        is_envelope = sig_type in _ENVELOPE_PAYLOAD_TYPES

        for step in range(horizon):
            step_cands = candidates[sig_type][step]
            if not step_cands:
                continue
            active_count += 1
            if len(step_cands) > 1:
                overlap_count += 1

            if is_envelope and conflict_mode == "conservative_min":
                chosen = min(step_cands, key=lambda c: (c[0], c[1]))
            else:
                chosen = min(step_cands, key=lambda c: c[1])

            sig_values[step] = chosen[0]
            sig_winners[step] = chosen[2]

        resolved_signals[sig_type] = sig_values
        winning_event_ids[sig_type] = sig_winners
        active_steps_by_signal[sig_type] = active_count
        overlap_steps_by_signal[sig_type] = overlap_count

    active_event_ids = [
        ev_id for ev_id in opted_in_event_ids if ev_id in active_event_id_set
    ]

    return {
        "horizon": horizon,
        "dt_hours": dt_hours,
        "envelope_conflict_mode": conflict_mode,
        "import_capacity_limit_kw": list(resolved_signals["IMPORT_CAPACITY_LIMIT"]),
        "export_capacity_limit_kw": list(resolved_signals["EXPORT_CAPACITY_LIMIT"]),
        "load_dispatch_kw": list(resolved_signals["LOAD_DISPATCH"]),
        "price_eur_per_kwh": list(resolved_signals["PRICE"]),
        "ghg_kg_per_kwh": list(resolved_signals["GHG"]),
        "resolved_signals": resolved_signals,
        "winning_event_ids": winning_event_ids,
        "opted_in_event_ids": opted_in_event_ids,
        "opted_out_event_ids": opted_out_event_ids,
        "active_event_ids": active_event_ids,
        "active_steps_by_signal": active_steps_by_signal,
        "overlap_steps_by_signal": overlap_steps_by_signal,
        "total_events": len(raw_events),
    }


# ---------------------------------------------------------------------------
# 2. Dynamic Operating Envelope (DOE) Enforcement
# ---------------------------------------------------------------------------
def enforce_dynamic_operating_envelope(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate and enforce DOE import/export capacity limits on a site profile.

    Sign convention:
        ``site_net_import_kw > 0`` represents import from the grid;
        ``site_net_import_kw < 0`` represents export to the grid.
        ``export_capacity_limit_kw`` values are non-negative magnitudes (kW);
        a limit of ``0.0`` enforces zero-export (``site_net_import_kw >= 0``).

    Args:
        payload: Input dictionary with:
            - ``site_net_import_kw`` (list[float]): Net site grid import in kW.
            - ``import_capacity_limit_kw`` (list[float | None], optional): Upper
              import limit per interval in kW (>= 0 or None).
            - ``export_capacity_limit_kw`` (list[float | None], optional): Upper
              export magnitude limit per interval in kW (>= 0 or None).
            - ``dt_hours`` (float, optional): Interval duration in hours (> 0, default 0.25).
            - ``tolerance_kw`` (float, optional): Deadband tolerance in kW (>= 0, default 0.0).

    Returns:
        Dictionary with clipped profile, per-interval violations, curtailed energy
        in kWh, compliance flag, and exact energy reconciliation metrics.
    """
    data = _require_mapping(payload, "payload")
    if "site_net_import_kw" not in data:
        raise ValueError("site_net_import_kw is required")
    site_net_import_kw = _require_float_list(
        data["site_net_import_kw"], "site_net_import_kw", non_empty=True
    )
    horizon = len(site_net_import_kw)

    import_limits = _require_optional_limit_list(
        data.get("import_capacity_limit_kw", None),
        "import_capacity_limit_kw",
        expected_length=horizon,
    )
    export_limits = _require_optional_limit_list(
        data.get("export_capacity_limit_kw", None),
        "export_capacity_limit_kw",
        expected_length=horizon,
    )
    dt_hours = _require_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        strictly_positive=True,
    )
    tolerance_kw = _require_float(
        data.get("tolerance_kw", 0.0),
        "tolerance_kw",
        min_value=0.0,
    )

    clipped_net_import_kw: list[float] = []
    import_excess_kw: list[float] = []
    export_excess_kw: list[float] = []
    violation_intervals: list[int] = []
    import_violation_intervals: list[int] = []
    export_violation_intervals: list[int] = []

    for step in range(horizon):
        raw_kw = site_net_import_kw[step]
        imp_lim = import_limits[step]
        exp_lim = export_limits[step]

        imp_excess = 0.0
        exp_excess = 0.0
        clipped_kw = raw_kw

        if imp_lim is not None and (raw_kw - imp_lim) > tolerance_kw:
            imp_excess = raw_kw - imp_lim
            clipped_kw = imp_lim
            import_violation_intervals.append(step)
            violation_intervals.append(step)
        elif exp_lim is not None and ((-raw_kw) - exp_lim) > tolerance_kw:
            exp_excess = (-raw_kw) - exp_lim
            clipped_kw = _normalize_zero(-exp_lim)
            export_violation_intervals.append(step)
            violation_intervals.append(step)

        clipped_net_import_kw.append(_normalize_zero(clipped_kw))
        import_excess_kw.append(imp_excess)
        export_excess_kw.append(exp_excess)

    raw_import_kwh = math.fsum(max(0.0, p) * dt_hours for p in site_net_import_kw)
    raw_export_kwh = math.fsum(max(0.0, -p) * dt_hours for p in site_net_import_kw)
    raw_net_import_kwh = math.fsum(p * dt_hours for p in site_net_import_kw)

    clipped_import_kwh = math.fsum(
        max(0.0, p) * dt_hours for p in clipped_net_import_kw
    )
    clipped_export_kwh = math.fsum(
        max(0.0, -p) * dt_hours for p in clipped_net_import_kw
    )
    clipped_net_import_kwh = math.fsum(p * dt_hours for p in clipped_net_import_kw)

    import_curtailed_kwh = math.fsum(e * dt_hours for e in import_excess_kw)
    export_curtailed_kwh = math.fsum(e * dt_hours for e in export_excess_kw)
    total_curtailed_kwh = math.fsum((import_curtailed_kwh, export_curtailed_kwh))

    energy_scale = math.fsum((raw_import_kwh, raw_export_kwh))
    net_delta = raw_net_import_kwh - clipped_net_import_kwh
    curtail_delta = import_curtailed_kwh - export_curtailed_kwh
    reconciliation_error_kwh = abs(net_delta - curtail_delta)

    reconciliation_ok = (
        _reconciles(
            raw_import_kwh - clipped_import_kwh,
            import_curtailed_kwh,
            scale=raw_import_kwh,
        )
        and _reconciles(
            raw_export_kwh - clipped_export_kwh,
            export_curtailed_kwh,
            scale=raw_export_kwh,
        )
        and _reconciles(net_delta, curtail_delta, scale=energy_scale)
    )

    peak_import_violation_kw = max(import_excess_kw) if import_excess_kw else 0.0
    peak_export_violation_kw = max(export_excess_kw) if export_excess_kw else 0.0

    return {
        "horizon": horizon,
        "dt_hours": dt_hours,
        "compliant": len(violation_intervals) == 0,
        "violation_intervals": violation_intervals,
        "import_violation_intervals": import_violation_intervals,
        "export_violation_intervals": export_violation_intervals,
        "violation_count": len(violation_intervals),
        "import_violation_count": len(import_violation_intervals),
        "export_violation_count": len(export_violation_intervals),
        "clipped_net_import_kw": clipped_net_import_kw,
        "import_excess_kw": import_excess_kw,
        "export_excess_kw": export_excess_kw,
        "peak_import_violation_kw": peak_import_violation_kw,
        "peak_export_violation_kw": peak_export_violation_kw,
        "raw_import_kwh": raw_import_kwh,
        "raw_export_kwh": raw_export_kwh,
        "raw_net_import_kwh": raw_net_import_kwh,
        "clipped_import_kwh": clipped_import_kwh,
        "clipped_export_kwh": clipped_export_kwh,
        "clipped_net_import_kwh": clipped_net_import_kwh,
        "import_curtailed_kwh": import_curtailed_kwh,
        "export_curtailed_kwh": export_curtailed_kwh,
        "total_curtailed_kwh": total_curtailed_kwh,
        "reconciliation_ok": reconciliation_ok,
        "reconciliation_error_kwh": reconciliation_error_kwh,
    }


# ---------------------------------------------------------------------------
# 3. High-X-of-Y Customer Baseline Load (CBL) & Same-Day Adjustment
# ---------------------------------------------------------------------------
def compute_high_x_of_y_cbl(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute High-X-of-Y Customer Baseline Load with optional same-day adjustment.

    Implements standard PJM/NAESB/IPMVP High-X-of-Y baseline methodology:
    excludes prior event days and excluded days, takes the most recent ``y_days``
    eligible days, ranks them by total energy in ``[event_start_step, event_end_step)``,
    averages the top ``x_days`` interval-by-interval, and optionally applies a
    bounded same-day multiplicative adjustment.

    Args:
        payload: Input dictionary with:
            - ``historical_days`` (list[dict]): Chronological list (oldest to newest)
              of ``{day_id, load_kw, is_event_day?, is_excluded?}`` where ``load_kw``
              are non-negative kW values.
            - ``event_start_step`` (int): Inclusive start step of the DR event window.
            - ``event_end_step`` (int): Exclusive end step of the DR event window.
            - ``x_days`` (int, optional): Top days averaged (default 4).
            - ``y_days`` (int, optional): Recent eligible pool size (default 5).
            - ``dt_hours`` (float, optional): Step duration in hours (default 0.25).
            - ``event_day_load_kw`` (list[float], optional): Metered event-day load (kW).
            - ``adjustment_window_steps`` (list[int], optional): Pre-event step indices
              used for same-day adjustment (must not overlap event window).
            - ``adjustment_cap_pct`` (float, optional): Max percentage adjustment cap
              in ``[0.0, 100.0]`` (default 20.0).
            - ``symmetric_adjustment`` (bool, optional): If True (default), clamp ratio
              to ``[1 - cap, 1 + cap]``; if False, clamp to ``[1.0, 1 + cap]``.

    Returns:
        Dictionary with ``unadjusted_cbl_kw``, ``adjusted_cbl_kw``, ``selected_day_ids``,
        ``adjustment_factor``, ``adjustment_capped``, and reconciliation flags.
    """
    data = _require_mapping(payload, "payload")
    if "historical_days" not in data:
        raise ValueError("historical_days is required")
    raw_days = _require_sequence(data["historical_days"], "historical_days")
    if len(raw_days) == 0:
        raise ValueError("historical_days must not be empty")

    y_days = _require_int(data.get("y_days", _DEFAULT_Y_DAYS), "y_days", min_value=1)
    x_days = _require_int(
        data.get("x_days", _DEFAULT_X_DAYS),
        "x_days",
        min_value=1,
        max_value=y_days,
    )
    dt_hours = _require_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        strictly_positive=True,
    )

    adjustment_cap_pct = _require_float(
        data.get("adjustment_cap_pct", _DEFAULT_ADJUSTMENT_CAP_PCT),
        "adjustment_cap_pct",
        min_value=0.0,
        max_value=100.0,
    )
    symmetric_adjustment = _require_bool(
        data.get("symmetric_adjustment", _DEFAULT_SYMMETRIC_ADJUSTMENT),
        "symmetric_adjustment",
    )

    parsed_days: list[dict[str, Any]] = []
    seen_day_ids: set[str] = set()
    steps_per_day: int | None = None

    for idx, raw_day in enumerate(raw_days):
        day = _require_mapping(raw_day, f"historical_days[{idx}]")
        if "day_id" not in day:
            raise ValueError(f"historical_days[{idx}].day_id is required")
        day_id = _require_non_empty_str(day["day_id"], f"historical_days[{idx}].day_id")
        if day_id in seen_day_ids:
            raise ValueError(f"duplicate day_id: {day_id!r}")
        seen_day_ids.add(day_id)

        if "load_kw" not in day:
            raise ValueError(f"historical_days[{idx}].load_kw is required")
        load_kw = _require_float_list(
            day["load_kw"],
            f"historical_days[{idx}].load_kw",
            non_empty=True,
            expected_length=steps_per_day,
            min_value=0.0,
        )
        if steps_per_day is None:
            steps_per_day = len(load_kw)

        is_event_day = _require_bool(
            day.get("is_event_day", False), f"historical_days[{idx}].is_event_day"
        )
        is_excluded = _require_bool(
            day.get("is_excluded", False), f"historical_days[{idx}].is_excluded"
        )

        parsed_days.append(
            {
                "day_id": day_id,
                "load_kw": load_kw,
                "is_event_day": is_event_day,
                "is_excluded": is_excluded,
            }
        )

    assert steps_per_day is not None

    if "event_start_step" not in data or "event_end_step" not in data:
        raise ValueError("event_start_step and event_end_step are required")
    event_start_step = _require_int(
        data["event_start_step"],
        "event_start_step",
        min_value=0,
        max_value=steps_per_day - 1,
    )
    event_end_step = _require_int(
        data["event_end_step"],
        "event_end_step",
        min_value=event_start_step + 1,
        max_value=steps_per_day,
    )

    eligible_days: list[dict[str, Any]] = []
    excluded_day_ids: list[str] = []
    for day_entry in parsed_days:
        if day_entry["is_event_day"] or day_entry["is_excluded"]:
            excluded_day_ids.append(str(day_entry["day_id"]))
        else:
            eligible_days.append(day_entry)

    if len(eligible_days) < y_days:
        raise ValueError(
            f"insufficient eligible historical days: found {len(eligible_days)}, "
            f"required at least y_days={y_days}"
        )

    candidate_days = eligible_days[-y_days:]
    candidate_event_kwh: dict[str, float] = {}
    scored_candidates: list[tuple[float, str, list[float]]] = []

    for cand in candidate_days:
        day_id = str(cand["day_id"])
        loads: list[float] = cand["load_kw"]
        window_kwh = math.fsum(
            loads[t] * dt_hours for t in range(event_start_step, event_end_step)
        )
        candidate_event_kwh[day_id] = window_kwh
        scored_candidates.append((window_kwh, day_id, loads))

    scored_candidates.sort(key=lambda item: (-item[0], item[1]))
    selected = scored_candidates[:x_days]
    selected_day_ids = [item[1] for item in selected]

    unadjusted_cbl_kw: list[float] = [
        math.fsum(item[2][t] for item in selected) / float(x_days)
        for t in range(steps_per_day)
    ]

    # Optional same-day adjustment
    raw_adj_steps = data.get("adjustment_window_steps", None)
    raw_event_day_load = data.get("event_day_load_kw", None)

    adjustment_window_steps: list[int] = []
    adjustment_applied = False
    raw_adjustment_ratio = 1.0
    adjustment_factor = 1.0
    adjustment_capped = False
    zero_cbl_window_fallback = False

    if raw_adj_steps is not None:
        if raw_event_day_load is None:
            raise ValueError(
                "event_day_load_kw is required when adjustment_window_steps is provided"
            )
        event_day_load_kw = _require_float_list(
            raw_event_day_load,
            "event_day_load_kw",
            non_empty=True,
            expected_length=steps_per_day,
            min_value=0.0,
        )
        adj_seq = _require_sequence(raw_adj_steps, "adjustment_window_steps")
        if len(adj_seq) == 0:
            raise ValueError("adjustment_window_steps must not be empty")

        seen_adj_steps: set[int] = set()
        for idx, raw_step in enumerate(adj_seq):
            step = _require_int(
                raw_step,
                f"adjustment_window_steps[{idx}]",
                min_value=0,
                max_value=steps_per_day - 1,
            )
            if step in seen_adj_steps:
                raise ValueError(f"duplicate step {step} in adjustment_window_steps")
            if event_start_step <= step < event_end_step:
                raise ValueError(
                    f"adjustment_window_steps[{idx}]={step} must not overlap "
                    f"event window [{event_start_step}, {event_end_step})"
                )
            seen_adj_steps.add(step)
            adjustment_window_steps.append(step)

        actual_window_sum = math.fsum(
            event_day_load_kw[s] for s in adjustment_window_steps
        )
        cbl_window_sum = math.fsum(
            unadjusted_cbl_kw[s] for s in adjustment_window_steps
        )

        adjustment_applied = True
        if cbl_window_sum == 0.0:
            zero_cbl_window_fallback = True
            raw_adjustment_ratio = 1.0
            adjustment_factor = 1.0
            adjustment_capped = False
        else:
            raw_adjustment_ratio = actual_window_sum / cbl_window_sum
            cap = adjustment_cap_pct / 100.0
            lower_bound = (1.0 - cap) if symmetric_adjustment else 1.0
            upper_bound = 1.0 + cap
            if raw_adjustment_ratio < lower_bound:
                adjustment_factor = lower_bound
                adjustment_capped = True
            elif raw_adjustment_ratio > upper_bound:
                adjustment_factor = upper_bound
                adjustment_capped = True
            else:
                adjustment_factor = raw_adjustment_ratio
                adjustment_capped = False
    elif raw_event_day_load is not None:
        # Validate event_day_load_kw even when adjustment window is omitted.
        _require_float_list(
            raw_event_day_load,
            "event_day_load_kw",
            non_empty=True,
            expected_length=steps_per_day,
            min_value=0.0,
        )

    adjusted_cbl_kw = [v * adjustment_factor for v in unadjusted_cbl_kw]

    unadjusted_event_cbl_kwh = math.fsum(
        unadjusted_cbl_kw[t] * dt_hours for t in range(event_start_step, event_end_step)
    )
    adjusted_event_cbl_kwh = math.fsum(
        adjusted_cbl_kw[t] * dt_hours for t in range(event_start_step, event_end_step)
    )

    reconciliation_ok = _reconciles(
        adjusted_event_cbl_kwh,
        unadjusted_event_cbl_kwh * adjustment_factor,
        scale=max(unadjusted_event_cbl_kwh, adjusted_event_cbl_kwh),
    )

    return {
        "steps_per_day": steps_per_day,
        "dt_hours": dt_hours,
        "event_start_step": event_start_step,
        "event_end_step": event_end_step,
        "x_days": x_days,
        "y_days": y_days,
        "eligible_day_ids": [str(d["day_id"]) for d in eligible_days],
        "excluded_day_ids": excluded_day_ids,
        "candidate_day_ids": [str(d["day_id"]) for d in candidate_days],
        "selected_day_ids": selected_day_ids,
        "candidate_event_kwh": candidate_event_kwh,
        "unadjusted_cbl_kw": unadjusted_cbl_kw,
        "adjusted_cbl_kw": adjusted_cbl_kw,
        "unadjusted_event_cbl_kwh": unadjusted_event_cbl_kwh,
        "adjusted_event_cbl_kwh": adjusted_event_cbl_kwh,
        "adjustment_applied": adjustment_applied,
        "symmetric_adjustment": symmetric_adjustment,
        "adjustment_cap_pct": adjustment_cap_pct,
        "adjustment_window_steps": adjustment_window_steps,
        "raw_adjustment_ratio": raw_adjustment_ratio,
        "adjustment_factor": adjustment_factor,
        "adjustment_capped": adjustment_capped,
        "zero_cbl_window_fallback": zero_cbl_window_fallback,
        "reconciliation_ok": reconciliation_ok,
    }


# ---------------------------------------------------------------------------
# 4. Demand Response Event M&V Settlement
# ---------------------------------------------------------------------------
def settle_dr_event_mv(payload: dict[str, Any]) -> dict[str, Any]:
    """Compute Demand Response Measurement & Verification (M&V) settlement.

    Compares metered load against Customer Baseline Load (CBL) over the event
    window. Load increases (rebound) are clamped to ``0.0`` verified curtailment
    while exposed explicitly via ``raw_delta_kw`` and ``rebound_kw``.

    Args:
        payload: Input dictionary with:
            - ``metered_load_kw`` (list[float]): Metered load series in kW.
            - ``cbl_kw`` (list[float]): Baseline load series in kW (same length).
            - ``committed_reduction_kw`` (float): Contracted average reduction (> 0, kW).
            - ``energy_payment_eur_per_kwh`` (float): Energy payment rate (>= 0, EUR/kWh).
            - ``dt_hours`` (float, optional): Interval duration in hours (> 0, default 0.25).
            - ``capacity_payment_eur_per_kw`` (float, optional): Capacity payment rate
              per delivered kW capped at commitment (>= 0, default 0.0).
            - ``under_delivery_penalty_eur_per_kwh`` (float, optional): Shortfall penalty
              rate (>= 0, default 0.0, EUR/kWh).
            - ``min_performance_ratio`` (float, optional): Minimum compliance threshold
              in ``(0.0, 1.0]`` (default 0.75).
            - ``event_start_step`` (int, optional): Inclusive start slice index (default 0).
            - ``event_end_step`` (int, optional): Exclusive end slice index (default len).

    Returns:
        Dictionary with per-step curtailment & raw delta, verified reduction (kWh),
        performance ratio, shortfall, gross/penalty/net payouts (EUR), compliance
        status (``"PASS" | "PARTIAL" | "FAIL"``), and reconciliation flags.
    """
    data = _require_mapping(payload, "payload")
    if "metered_load_kw" not in data:
        raise ValueError("metered_load_kw is required")
    if "cbl_kw" not in data:
        raise ValueError("cbl_kw is required")
    if "committed_reduction_kw" not in data:
        raise ValueError("committed_reduction_kw is required")
    if "energy_payment_eur_per_kwh" not in data:
        raise ValueError("energy_payment_eur_per_kwh is required")

    metered_load_kw = _require_float_list(
        data["metered_load_kw"], "metered_load_kw", non_empty=True
    )
    total_steps = len(metered_load_kw)
    cbl_kw = _require_float_list(
        data["cbl_kw"], "cbl_kw", non_empty=True, expected_length=total_steps
    )

    dt_hours = _require_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        strictly_positive=True,
    )
    committed_reduction_kw = _require_float(
        data["committed_reduction_kw"],
        "committed_reduction_kw",
        strictly_positive=True,
    )
    energy_payment_eur_per_kwh = _require_float(
        data["energy_payment_eur_per_kwh"],
        "energy_payment_eur_per_kwh",
        min_value=0.0,
    )
    capacity_payment_eur_per_kw = _require_float(
        data.get("capacity_payment_eur_per_kw", 0.0),
        "capacity_payment_eur_per_kw",
        min_value=0.0,
    )
    under_delivery_penalty_eur_per_kwh = _require_float(
        data.get("under_delivery_penalty_eur_per_kwh", 0.0),
        "under_delivery_penalty_eur_per_kwh",
        min_value=0.0,
    )
    min_performance_ratio = _require_float(
        data.get("min_performance_ratio", _DEFAULT_MIN_PERFORMANCE_RATIO),
        "min_performance_ratio",
        strictly_positive=True,
        max_value=1.0,
    )

    event_start_step = _require_int(
        data.get("event_start_step", 0),
        "event_start_step",
        min_value=0,
        max_value=total_steps - 1,
    )
    event_end_step = _require_int(
        data.get("event_end_step", total_steps),
        "event_end_step",
        min_value=event_start_step + 1,
        max_value=total_steps,
    )

    event_steps = event_end_step - event_start_step
    event_duration_hours = float(event_steps) * dt_hours

    raw_delta_kw: list[float] = []
    curtailment_kw: list[float] = []
    rebound_kw: list[float] = []

    for step in range(event_start_step, event_end_step):
        delta = cbl_kw[step] - metered_load_kw[step]
        raw_delta_kw.append(_normalize_zero(delta))
        curtailment_kw.append(max(0.0, delta))
        rebound_kw.append(max(0.0, -delta))

    cbl_event_kwh = math.fsum(
        cbl_kw[step] * dt_hours for step in range(event_start_step, event_end_step)
    )
    metered_event_kwh = math.fsum(
        metered_load_kw[step] * dt_hours
        for step in range(event_start_step, event_end_step)
    )
    raw_delta_kwh = math.fsum(d * dt_hours for d in raw_delta_kw)
    verified_reduction_kwh = math.fsum(c * dt_hours for c in curtailment_kw)
    rebound_kwh = math.fsum(r * dt_hours for r in rebound_kw)

    average_reduction_kw = verified_reduction_kwh / event_duration_hours
    committed_reduction_kwh = committed_reduction_kw * event_duration_hours
    performance_ratio = average_reduction_kw / committed_reduction_kw

    shortfall_kwh = max(0.0, committed_reduction_kwh - verified_reduction_kwh)
    over_delivery_kwh = max(0.0, verified_reduction_kwh - committed_reduction_kwh)
    delivered_capacity_kw = min(average_reduction_kw, committed_reduction_kw)

    energy_payout_eur = verified_reduction_kwh * energy_payment_eur_per_kwh
    capacity_payout_eur = delivered_capacity_kw * capacity_payment_eur_per_kw
    gross_payout_eur = math.fsum((energy_payout_eur, capacity_payout_eur))
    penalty_eur = shortfall_kwh * under_delivery_penalty_eur_per_kwh
    net_payout_eur = gross_payout_eur - penalty_eur

    if performance_ratio >= 1.0 or _reconciles(performance_ratio, 1.0, scale=1.0):
        compliance_status = "PASS"
    elif performance_ratio >= min_performance_ratio or _reconciles(
        performance_ratio, min_performance_ratio, scale=1.0
    ):
        compliance_status = "PARTIAL"
    else:
        compliance_status = "FAIL"

    energy_scale = math.fsum(
        (abs(cbl_event_kwh), abs(metered_event_kwh), committed_reduction_kwh)
    )
    energy_reconciliation_ok = (
        _reconciles(
            raw_delta_kwh,
            cbl_event_kwh - metered_event_kwh,
            scale=energy_scale,
        )
        and _reconciles(
            raw_delta_kwh,
            verified_reduction_kwh - rebound_kwh,
            scale=energy_scale,
        )
        and _reconciles(
            verified_reduction_kwh + shortfall_kwh - over_delivery_kwh,
            committed_reduction_kwh,
            scale=energy_scale,
        )
    )

    payout_scale = math.fsum((abs(gross_payout_eur), abs(penalty_eur)))
    payout_reconciliation_ok = _reconciles(
        gross_payout_eur - penalty_eur,
        net_payout_eur,
        scale=payout_scale,
    ) and _reconciles(
        energy_payout_eur + capacity_payout_eur,
        gross_payout_eur,
        scale=payout_scale,
    )

    reconciliation_ok = energy_reconciliation_ok and payout_reconciliation_ok

    return {
        "event_start_step": event_start_step,
        "event_end_step": event_end_step,
        "event_steps": event_steps,
        "dt_hours": dt_hours,
        "event_duration_hours": event_duration_hours,
        "committed_reduction_kw": committed_reduction_kw,
        "committed_reduction_kwh": committed_reduction_kwh,
        "raw_delta_kw": raw_delta_kw,
        "curtailment_kw": curtailment_kw,
        "rebound_kw": rebound_kw,
        "cbl_event_kwh": cbl_event_kwh,
        "metered_event_kwh": metered_event_kwh,
        "raw_delta_kwh": raw_delta_kwh,
        "verified_reduction_kwh": verified_reduction_kwh,
        "rebound_kwh": rebound_kwh,
        "average_reduction_kw": average_reduction_kw,
        "delivered_capacity_kw": delivered_capacity_kw,
        "performance_ratio": performance_ratio,
        "shortfall_kwh": shortfall_kwh,
        "over_delivery_kwh": over_delivery_kwh,
        "energy_payout_eur": energy_payout_eur,
        "capacity_payout_eur": capacity_payout_eur,
        "gross_payout_eur": gross_payout_eur,
        "penalty_eur": penalty_eur,
        "net_payout_eur": net_payout_eur,
        "min_performance_ratio": min_performance_ratio,
        "compliance_status": compliance_status,
        "energy_reconciliation_ok": energy_reconciliation_ok,
        "payout_reconciliation_ok": payout_reconciliation_ok,
        "reconciliation_ok": reconciliation_ok,
    }


# ---------------------------------------------------------------------------
# 5. Unified OpenADR 3.0 DR Study Orchestrator
# ---------------------------------------------------------------------------
def evaluate_openadr3_dr_study(payload: dict[str, Any]) -> dict[str, Any]:
    """Run an end-to-end OpenADR 3.0 event, DOE, CBL, and M&V settlement study.

    Chains:
        ``resolve_openadr3_events`` -> ``enforce_dynamic_operating_envelope`` ->
        ``compute_high_x_of_y_cbl`` -> ``settle_dr_event_mv`` -> OpenADR 3.0
        ``REPORT`` summary object.

    Args:
        payload: Input dictionary combining event resolution, DOE site profile,
            historical CBL days, and DR M&V settlement parameters.

    Returns:
        Dictionary with ``event_resolution``, ``doe_enforcement``, ``cbl``,
        ``mv_settlement``, ``openadr3_report``, and ``reconciliation_ok``.
    """
    data = _require_mapping(payload, "payload")

    if "site_net_import_kw" not in data:
        raise ValueError("site_net_import_kw is required")
    if "metered_load_kw" not in data:
        raise ValueError("metered_load_kw is required")
    if "events" not in data:
        raise ValueError("events is required")
    if "historical_days" not in data:
        raise ValueError("historical_days is required")
    if "event_start_step" not in data or "event_end_step" not in data:
        raise ValueError("event_start_step and event_end_step are required")
    if "committed_reduction_kw" not in data:
        raise ValueError("committed_reduction_kw is required")
    if "energy_payment_eur_per_kwh" not in data:
        raise ValueError("energy_payment_eur_per_kwh is required")

    site_net_import_kw = _require_float_list(
        data["site_net_import_kw"], "site_net_import_kw", non_empty=True
    )
    inferred_horizon = len(site_net_import_kw)
    horizon = _require_int(
        data.get("horizon", inferred_horizon), "horizon", min_value=1
    )
    if horizon != inferred_horizon:
        raise ValueError(
            f"horizon ({horizon}) must match len(site_net_import_kw) ({inferred_horizon})"
        )

    metered_load_kw = _require_float_list(
        data["metered_load_kw"],
        "metered_load_kw",
        non_empty=True,
        expected_length=horizon,
    )
    dt_hours = _require_float(
        data.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        strictly_positive=True,
    )
    use_adjusted_cbl = _require_bool(
        data.get("use_adjusted_cbl", True), "use_adjusted_cbl"
    )
    program_id = _require_non_empty_str(
        data.get("program_id", _DEFAULT_PROGRAM_ID), "program_id"
    )
    event_id = _require_non_empty_str(
        data.get("event_id", _DEFAULT_EVENT_ID), "event_id"
    )
    ven_id = _require_non_empty_str(data.get("ven_id", _DEFAULT_VEN_ID), "ven_id")

    event_resolution = resolve_openadr3_events(
        {
            "horizon": horizon,
            "dt_hours": dt_hours,
            "envelope_conflict_mode": data.get(
                "envelope_conflict_mode", _DEFAULT_ENVELOPE_CONFLICT_MODE
            ),
            "events": data["events"],
        }
    )

    doe_enforcement = enforce_dynamic_operating_envelope(
        {
            "site_net_import_kw": site_net_import_kw,
            "import_capacity_limit_kw": event_resolution["import_capacity_limit_kw"],
            "export_capacity_limit_kw": event_resolution["export_capacity_limit_kw"],
            "dt_hours": dt_hours,
            "tolerance_kw": data.get("doe_tolerance_kw", 0.0),
        }
    )

    cbl_payload: dict[str, Any] = {
        "historical_days": data["historical_days"],
        "event_start_step": data["event_start_step"],
        "event_end_step": data["event_end_step"],
        "x_days": data.get("x_days", _DEFAULT_X_DAYS),
        "y_days": data.get("y_days", _DEFAULT_Y_DAYS),
        "dt_hours": dt_hours,
        "adjustment_cap_pct": data.get(
            "adjustment_cap_pct", _DEFAULT_ADJUSTMENT_CAP_PCT
        ),
        "symmetric_adjustment": data.get(
            "symmetric_adjustment", _DEFAULT_SYMMETRIC_ADJUSTMENT
        ),
    }
    if data.get("adjustment_window_steps", None) is not None:
        cbl_payload["adjustment_window_steps"] = data["adjustment_window_steps"]
        cbl_payload["event_day_load_kw"] = data.get(
            "event_day_load_kw", metered_load_kw
        )
    elif data.get("event_day_load_kw", None) is not None:
        cbl_payload["event_day_load_kw"] = data["event_day_load_kw"]

    cbl = compute_high_x_of_y_cbl(cbl_payload)
    if int(cbl["steps_per_day"]) != horizon:
        raise ValueError(
            f"historical_days steps_per_day ({cbl['steps_per_day']}) must match "
            f"horizon ({horizon})"
        )

    cbl_for_settlement: list[float] = (
        cbl["adjusted_cbl_kw"] if use_adjusted_cbl else cbl["unadjusted_cbl_kw"]
    )
    event_start_step = int(cbl["event_start_step"])
    event_end_step = int(cbl["event_end_step"])

    mv_settlement = settle_dr_event_mv(
        {
            "metered_load_kw": metered_load_kw,
            "cbl_kw": cbl_for_settlement,
            "dt_hours": dt_hours,
            "event_start_step": event_start_step,
            "event_end_step": event_end_step,
            "committed_reduction_kw": data["committed_reduction_kw"],
            "energy_payment_eur_per_kwh": data["energy_payment_eur_per_kwh"],
            "capacity_payment_eur_per_kw": data.get("capacity_payment_eur_per_kw", 0.0),
            "under_delivery_penalty_eur_per_kwh": data.get(
                "under_delivery_penalty_eur_per_kwh", 0.0
            ),
            "min_performance_ratio": data.get(
                "min_performance_ratio", _DEFAULT_MIN_PERFORMANCE_RATIO
            ),
        }
    )

    overall_reconciliation_ok = bool(
        doe_enforcement["reconciliation_ok"]
        and cbl["reconciliation_ok"]
        and mv_settlement["reconciliation_ok"]
    )

    curtailment_kw: list[float] = mv_settlement["curtailment_kw"]
    import_excess_kw: list[float] = doe_enforcement["import_excess_kw"]
    export_excess_kw: list[float] = doe_enforcement["export_excess_kw"]

    report_intervals: list[dict[str, Any]] = [
        {
            "id": idx,
            "step": step,
            "payloads": [
                {"type": "BASELINE_LOAD", "values": [cbl_for_settlement[step]]},
                {"type": "METERED_LOAD", "values": [metered_load_kw[step]]},
                {"type": "LOAD_REDUCTION", "values": [curtailment_kw[idx]]},
                {"type": "IMPORT_CURTAILMENT", "values": [import_excess_kw[step]]},
                {"type": "EXPORT_CURTAILMENT", "values": [export_excess_kw[step]]},
            ],
        }
        for idx, step in enumerate(range(event_start_step, event_end_step))
    ]

    openadr3_report: dict[str, Any] = {
        "objectType": "REPORT",
        "programID": program_id,
        "eventID": event_id,
        "clientName": ven_id,
        "reportName": "DR_MV_SETTLEMENT_AND_DOE_COMPLIANCE",
        "payloadDescriptors": [
            {"payloadType": "BASELINE_LOAD", "units": "KW"},
            {"payloadType": "METERED_LOAD", "units": "KW"},
            {"payloadType": "LOAD_REDUCTION", "units": "KW"},
            {"payloadType": "IMPORT_CURTAILMENT", "units": "KW"},
            {"payloadType": "EXPORT_CURTAILMENT", "units": "KW"},
        ],
        "resources": [
            {
                "resourceName": ven_id,
                "intervals": report_intervals,
            }
        ],
        "summary": {
            "doe_compliant": doe_enforcement["compliant"],
            "doe_violation_count": doe_enforcement["violation_count"],
            "doe_total_curtailed_kwh": doe_enforcement["total_curtailed_kwh"],
            "cbl_selected_day_ids": list(cbl["selected_day_ids"]),
            "cbl_adjustment_factor": cbl["adjustment_factor"],
            "verified_reduction_kwh": mv_settlement["verified_reduction_kwh"],
            "average_reduction_kw": mv_settlement["average_reduction_kw"],
            "performance_ratio": mv_settlement["performance_ratio"],
            "compliance_status": mv_settlement["compliance_status"],
            "net_payout_eur": mv_settlement["net_payout_eur"],
            "overall_reconciliation_ok": overall_reconciliation_ok,
        },
    }

    return {
        "horizon": horizon,
        "dt_hours": dt_hours,
        "event_resolution": event_resolution,
        "doe_enforcement": doe_enforcement,
        "cbl": cbl,
        "mv_settlement": mv_settlement,
        "openadr3_report": openadr3_report,
        "reconciliation_ok": overall_reconciliation_ok,
    }
