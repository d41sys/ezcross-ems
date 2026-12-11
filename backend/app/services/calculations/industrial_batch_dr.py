"""IEC 62264 / ISA-95 industrial batch & process load-shifting demand response engine.

Pure stdlib-only calculation module (no DB access, no I/O, no third-party imports).
All public functions follow ``dict[str, Any]`` in / ``dict[str, Any]`` out and use
``math.fsum`` for floating-point accumulation and magnitude-scaled ``math.isclose``
for conservation and feasibility tolerances.

Core capabilities:
1. ``validate_industrial_batch_schedule``: Validates non-preemptive industrial batch
   processes, checks precedence DAG acyclicity via Kahn's topological sort, computes
   exact Critical Path Method (CPM) forward/backward passes, and independently
   verifies any proposed schedule against release/deadline windows, precedence
   constraints (including shed-predecessor propagation), non-preemption, and
   per-step site power caps.
2. ``schedule_industrial_batches``: Computes deterministic ``"baseline_asap"`` or
   cost-, carbon-, peak-tariff-, and DR-event-aware ``"optimized"`` batch schedules
   guaranteed to satisfy all constraints and never perform worse than baseline.
3. ``evaluate_industrial_dr``: Compares ``"optimized"`` vs ``"baseline_asap"`` and
   computes reconciled energy, carbon, peak-demand, DR-incentive, and net value KPIs.
"""

from __future__ import annotations

import math
from collections import deque
from typing import Any

# ---------------------------------------------------------------------------
# Module-level defaults & numerical tolerances
# ---------------------------------------------------------------------------
_DEFAULT_DT_HOURS: float = 1.0
_DEFAULT_CARBON_PRICE_EUR_PER_TCO2: float = 0.0
_DEFAULT_PEAK_TARIFF_EUR_PER_KW: float = 0.0
_DEFAULT_SHED_COMP_EUR_PER_MWH: float = 0.0
_REL_TOL: float = 1e-9
_ABS_TOL: float = 1e-12
_IMPROVEMENT_TOL: float = 1e-12
_MAX_LOCAL_SEARCH_ITERS: int = 20
_KWH_PER_MWH: float = 1000.0
_KG_PER_TONNE: float = 1000.0


# ---------------------------------------------------------------------------
# Internal numerical & validation helpers
# ---------------------------------------------------------------------------
def _is_close(a: float, b: float, *, scale: float = 1.0) -> bool:
    """Magnitude-scaled floating-point equality check."""
    abs_tol = max(_ABS_TOL, _REL_TOL * abs(scale))
    return math.isclose(a, b, rel_tol=_REL_TOL, abs_tol=abs_tol)


def _cap_tol(cap_kw: float) -> float:
    """Magnitude-scaled tolerance for power-cap and peak-load comparisons (kW)."""
    return max(_ABS_TOL, _REL_TOL * abs(cap_kw))


def _require_dict(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"'{name}' must be a dict")
    return value


def _require_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{name}' must be an int (bool is not allowed)")
    if min_value is not None and value < min_value:
        raise ValueError(f"'{name}' must be >= {min_value}, got {value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"'{name}' must be <= {max_value}, got {value}")
    return value


def _require_finite_float(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    strictly_positive: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{name}' must be a finite float (bool is not allowed)")
    fval = float(value)
    if not math.isfinite(fval):
        raise ValueError(f"'{name}' must be finite, got {value!r}")
    if strictly_positive and fval <= 0.0:
        raise ValueError(f"'{name}' must be > 0, got {fval}")
    if min_value is not None and fval < min_value:
        raise ValueError(f"'{name}' must be >= {min_value}, got {fval}")
    return fval


def _parse_series_or_scalar(
    value: Any,
    name: str,
    horizon: int,
    *,
    default: float | None = None,
    min_value: float | None = None,
) -> list[float]:
    """Parse a per-step series of length ``horizon`` or broadcast a scalar float."""
    if value is None:
        if default is None:
            raise ValueError(f"'{name}' is required")
        return [default] * horizon
    if isinstance(value, (list, tuple)):
        if len(value) != horizon:
            raise ValueError(
                f"'{name}' length ({len(value)}) must match horizon_steps ({horizon})"
            )
        return [
            _require_finite_float(item, f"{name}[{idx}]", min_value=min_value)
            for idx, item in enumerate(value)
        ]
    scalar = _require_finite_float(value, name, min_value=min_value)
    return [scalar] * horizon


def _resolve_horizon(params: dict[str, Any]) -> int:
    """Resolve and cross-validate ``horizon_steps`` from explicit field or series."""
    explicit = params.get("horizon_steps")
    inferred_lengths: list[tuple[str, int]] = []
    for key in (
        "electricity_price_eur_per_mwh",
        "grid_ef_kg_per_kwh",
        "base_load_kw",
        "p_site_max_kw",
    ):
        val = params.get(key)
        if isinstance(val, (list, tuple)):
            inferred_lengths.append((key, len(val)))

    if explicit is not None:
        horizon = _require_int(explicit, "horizon_steps", min_value=1)
        for key, length in inferred_lengths:
            if length != horizon:
                raise ValueError(
                    f"'{key}' length ({length}) must match horizon_steps ({horizon})"
                )
        return horizon

    if not inferred_lengths:
        raise ValueError(
            "'horizon_steps' must be provided when no per-step series is given"
        )

    first_key, horizon = inferred_lengths[0]
    if horizon < 1:
        raise ValueError(f"'{first_key}' must have length >= 1")
    for key, length in inferred_lengths[1:]:
        if length != horizon:
            raise ValueError(
                f"'{key}' length ({length}) does not match '{first_key}' length ({horizon})"
            )
    return horizon


# ---------------------------------------------------------------------------
# Parsed internal data representations (plain dicts/tuples, stdlib-only)
# ---------------------------------------------------------------------------
class _ParsedJob:
    """Internal validated representation of a single non-preemptive batch job."""

    __slots__ = (
        "job_id",
        "index",
        "duration_steps",
        "power_profile_kw",
        "is_uniform_power",
        "uniform_power_kw",
        "energy_kwh",
        "release_step",
        "deadline_step",
        "predecessors",
        "interruptible",
        "shed_compensation_eur_per_mwh",
        "shed_cost_eur",
    )

    def __init__(
        self,
        *,
        job_id: str,
        index: int,
        duration_steps: int,
        power_profile_kw: list[float],
        is_uniform_power: bool,
        uniform_power_kw: float,
        energy_kwh: float,
        release_step: int,
        deadline_step: int,
        predecessors: tuple[str, ...],
        interruptible: bool,
        shed_compensation_eur_per_mwh: float,
        shed_cost_eur: float,
    ) -> None:
        self.job_id = job_id
        self.index = index
        self.duration_steps = duration_steps
        self.power_profile_kw = power_profile_kw
        self.is_uniform_power = is_uniform_power
        self.uniform_power_kw = uniform_power_kw
        self.energy_kwh = energy_kwh
        self.release_step = release_step
        self.deadline_step = deadline_step
        self.predecessors = predecessors
        self.interruptible = interruptible
        self.shed_compensation_eur_per_mwh = shed_compensation_eur_per_mwh
        self.shed_cost_eur = shed_cost_eur


class _ParsedDAG:
    """Validated precedence DAG with Kahn topological sort and CPM bounds."""

    __slots__ = (
        "jobs",
        "job_order",
        "topo_order",
        "preds",
        "succs",
        "earliest_start",
        "earliest_finish",
        "latest_start",
        "latest_finish",
        "slack_steps",
        "critical_path_jobs",
        "descendants",
        "can_shed_subgraph",
    )

    def __init__(
        self,
        *,
        jobs: dict[str, _ParsedJob],
        job_order: list[str],
        topo_order: list[str],
        preds: dict[str, tuple[str, ...]],
        succs: dict[str, tuple[str, ...]],
        earliest_start: dict[str, int],
        earliest_finish: dict[str, int],
        latest_start: dict[str, int],
        latest_finish: dict[str, int],
        slack_steps: dict[str, int],
        critical_path_jobs: list[str],
        descendants: dict[str, tuple[str, ...]],
        can_shed_subgraph: dict[str, bool],
    ) -> None:
        self.jobs = jobs
        self.job_order = job_order
        self.topo_order = topo_order
        self.preds = preds
        self.succs = succs
        self.earliest_start = earliest_start
        self.earliest_finish = earliest_finish
        self.latest_start = latest_start
        self.latest_finish = latest_finish
        self.slack_steps = slack_steps
        self.critical_path_jobs = critical_path_jobs
        self.descendants = descendants
        self.can_shed_subgraph = can_shed_subgraph


class _ParsedDREvent:
    """Internal validated representation of a GOPACS/OpenADR DR curtailment window."""

    __slots__ = (
        "event_id",
        "start_step",
        "end_step",
        "incentive_eur_per_mwh",
        "target_shed_kw",
    )

    def __init__(
        self,
        *,
        event_id: str,
        start_step: int,
        end_step: int,
        incentive_eur_per_mwh: float,
        target_shed_kw: float | None,
    ) -> None:
        self.event_id = event_id
        self.start_step = start_step
        self.end_step = end_step
        self.incentive_eur_per_mwh = incentive_eur_per_mwh
        self.target_shed_kw = target_shed_kw


def _parse_jobs_and_dag(
    raw_jobs: Any,
    horizon: int,
    dt_hours: float,
) -> _ParsedDAG:
    """Validate batch job definitions, DAG acyclicity, and CPM windows."""
    if not isinstance(raw_jobs, list):
        raise ValueError("'jobs' must be a list of job dicts")

    jobs: dict[str, _ParsedJob] = {}
    job_order: list[str] = []

    for idx, raw_job in enumerate(raw_jobs):
        job_dict = _require_dict(raw_job, f"jobs[{idx}]")

        raw_id = job_dict.get("job_id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"jobs[{idx}].job_id must be a non-empty string")
        job_id = raw_id
        if job_id in jobs:
            raise ValueError(f"Duplicate job_id '{job_id}' in jobs")

        duration_steps = _require_int(
            job_dict.get("duration_steps"),
            f"jobs['{job_id}'].duration_steps",
            min_value=1,
            max_value=horizon,
        )

        raw_power = job_dict.get("power_kw")
        if isinstance(raw_power, (list, tuple)):
            if len(raw_power) != duration_steps:
                raise ValueError(
                    f"jobs['{job_id}'].power_kw list length ({len(raw_power)}) "
                    f"must equal duration_steps ({duration_steps})"
                )
            power_profile = [
                _require_finite_float(
                    p, f"jobs['{job_id}'].power_kw[{k}]", min_value=0.0
                )
                for k, p in enumerate(raw_power)
            ]
            first_p = power_profile[0]
            is_uniform = all(p == first_p for p in power_profile)
            uniform_p = first_p if is_uniform else 0.0
        else:
            scalar_p = _require_finite_float(
                raw_power, f"jobs['{job_id}'].power_kw", min_value=0.0
            )
            power_profile = [scalar_p] * duration_steps
            is_uniform = True
            uniform_p = scalar_p

        release_raw = job_dict.get("release_step", 0)
        release_step = _require_int(
            release_raw,
            f"jobs['{job_id}'].release_step",
            min_value=0,
            max_value=horizon,
        )

        deadline_raw = job_dict.get("deadline_step", horizon)
        deadline_step = _require_int(
            deadline_raw,
            f"jobs['{job_id}'].deadline_step",
            min_value=0,
            max_value=horizon,
        )

        if release_step + duration_steps > deadline_step:
            raise ValueError(
                f"Impossible window for job '{job_id}': "
                f"release_step ({release_step}) + duration_steps ({duration_steps}) "
                f"> deadline_step ({deadline_step})"
            )

        raw_preds = job_dict.get("predecessors", [])
        if raw_preds is None:
            raw_preds = []
        if not isinstance(raw_preds, (list, tuple)):
            raise ValueError(f"jobs['{job_id}'].predecessors must be a list of job IDs")
        seen_preds: set[str] = set()
        dedup_preds: list[str] = []
        for p_idx, pred_id in enumerate(raw_preds):
            if not isinstance(pred_id, str) or not pred_id.strip():
                raise ValueError(
                    f"jobs['{job_id}'].predecessors[{p_idx}] must be a non-empty string"
                )
            if pred_id == job_id:
                raise ValueError(
                    f"Self-loop detected: job '{job_id}' depends on itself"
                )
            if pred_id not in seen_preds:
                seen_preds.add(pred_id)
                dedup_preds.append(pred_id)

        raw_interruptible = job_dict.get("interruptible", False)
        if not isinstance(raw_interruptible, bool):
            raise ValueError(f"jobs['{job_id}'].interruptible must be a bool")

        shed_comp = _require_finite_float(
            job_dict.get(
                "shed_compensation_eur_per_mwh", _DEFAULT_SHED_COMP_EUR_PER_MWH
            ),
            f"jobs['{job_id}'].shed_compensation_eur_per_mwh",
            min_value=0.0,
        )

        energy_kwh = math.fsum(power_profile) * dt_hours
        shed_cost_eur = energy_kwh * (shed_comp / _KWH_PER_MWH)

        jobs[job_id] = _ParsedJob(
            job_id=job_id,
            index=idx,
            duration_steps=duration_steps,
            power_profile_kw=power_profile,
            is_uniform_power=is_uniform,
            uniform_power_kw=uniform_p,
            energy_kwh=energy_kwh,
            release_step=release_step,
            deadline_step=deadline_step,
            predecessors=tuple(dedup_preds),
            interruptible=raw_interruptible,
            shed_compensation_eur_per_mwh=shed_comp,
            shed_cost_eur=shed_cost_eur,
        )
        job_order.append(job_id)

    # Validate predecessor references and build adjacency lists
    preds: dict[str, tuple[str, ...]] = {}
    succ_lists: dict[str, list[str]] = {jid: [] for jid in job_order}
    in_degree: dict[str, int] = {}

    for jid in job_order:
        job = jobs[jid]
        for pred_id in job.predecessors:
            if pred_id not in jobs:
                raise ValueError(
                    f"Unknown predecessor '{pred_id}' referenced by job '{jid}'"
                )
            succ_lists[pred_id].append(jid)
        preds[jid] = job.predecessors
        in_degree[jid] = len(job.predecessors)

    succs: dict[str, tuple[str, ...]] = {
        jid: tuple(succ_lists[jid]) for jid in job_order
    }

    # Kahn's topological sort (deterministic queue order)
    queue: deque[str] = deque(jid for jid in job_order if in_degree[jid] == 0)
    topo_order: list[str] = []
    while queue:
        curr = queue.popleft()
        topo_order.append(curr)
        for nxt in succs[curr]:
            in_degree[nxt] -= 1
            if in_degree[nxt] == 0:
                queue.append(nxt)

    if len(topo_order) != len(jobs):
        cyclic_nodes = sorted(jid for jid, deg in in_degree.items() if deg > 0)
        raise ValueError(
            f"Cyclic precedence dependency detected involving jobs: {cyclic_nodes}"
        )

    # CPM forward pass
    earliest_start: dict[str, int] = {}
    earliest_finish: dict[str, int] = {}
    for jid in topo_order:
        job = jobs[jid]
        est = job.release_step
        for p_id in preds[jid]:
            p_ef = earliest_finish[p_id]
            if p_ef > est:
                est = p_ef
        earliest_start[jid] = est
        earliest_finish[jid] = est + job.duration_steps

    # CPM backward pass
    latest_start: dict[str, int] = {}
    latest_finish: dict[str, int] = {}
    for jid in reversed(topo_order):
        job = jobs[jid]
        lf = job.deadline_step
        for s_id in succs[jid]:
            s_ls = latest_start[s_id]
            if s_ls < lf:
                lf = s_ls
        latest_finish[jid] = lf
        latest_start[jid] = lf - job.duration_steps

    slack_steps: dict[str, int] = {}
    for jid in topo_order:
        est = earliest_start[jid]
        lst = latest_start[jid]
        if est > lst:
            raise ValueError(
                f"Impossible precedence-constrained window for job '{jid}': "
                f"earliest_start ({est}) > latest_start ({lst})"
            )
        slack_steps[jid] = lst - est

    critical_path_jobs = [jid for jid in topo_order if slack_steps[jid] == 0]

    # Transitive descendants and interruptible-subgraph eligibility (reverse topo)
    desc_sets: dict[str, set[str]] = {}
    can_shed_subgraph: dict[str, bool] = {}
    for jid in reversed(topo_order):
        dset: set[str] = set()
        all_desc_interruptible = jobs[jid].interruptible
        for s_id in succs[jid]:
            dset.add(s_id)
            dset.update(desc_sets[s_id])
            if not can_shed_subgraph[s_id]:
                all_desc_interruptible = False
        desc_sets[jid] = dset
        can_shed_subgraph[jid] = all_desc_interruptible

    topo_rank = {jid: rank for rank, jid in enumerate(topo_order)}
    descendants: dict[str, tuple[str, ...]] = {
        jid: tuple(sorted(desc_sets[jid], key=lambda x: topo_rank[x]))
        for jid in topo_order
    }

    return _ParsedDAG(
        jobs=jobs,
        job_order=job_order,
        topo_order=topo_order,
        preds=preds,
        succs=succs,
        earliest_start=earliest_start,
        earliest_finish=earliest_finish,
        latest_start=latest_start,
        latest_finish=latest_finish,
        slack_steps=slack_steps,
        critical_path_jobs=critical_path_jobs,
        descendants=descendants,
        can_shed_subgraph=can_shed_subgraph,
    )


def _parse_dr_events(raw_events: Any, horizon: int) -> list[_ParsedDREvent]:
    """Validate optional DR curtailment event definitions."""
    if raw_events is None:
        return []
    if not isinstance(raw_events, list):
        raise ValueError("'dr_events' must be a list of event dicts")

    events: list[_ParsedDREvent] = []
    seen_ids: set[str] = set()
    for idx, raw_ev in enumerate(raw_events):
        ev = _require_dict(raw_ev, f"dr_events[{idx}]")
        raw_id = ev.get("event_id", f"dr_event_{idx}")
        if not isinstance(raw_id, str) or not raw_id.strip():
            raise ValueError(f"dr_events[{idx}].event_id must be a non-empty string")
        if raw_id in seen_ids:
            raise ValueError(f"Duplicate dr_events event_id '{raw_id}'")
        seen_ids.add(raw_id)

        start_step = _require_int(
            ev.get("start_step"),
            f"dr_events['{raw_id}'].start_step",
            min_value=0,
            max_value=horizon - 1,
        )
        end_step = _require_int(
            ev.get("end_step"),
            f"dr_events['{raw_id}'].end_step",
            min_value=start_step + 1,
            max_value=horizon,
        )
        incentive = _require_finite_float(
            ev.get("incentive_eur_per_mwh", 0.0),
            f"dr_events['{raw_id}'].incentive_eur_per_mwh",
            min_value=0.0,
        )
        raw_target = ev.get("target_shed_kw")
        target_shed_kw = (
            None
            if raw_target is None
            else _require_finite_float(
                raw_target,
                f"dr_events['{raw_id}'].target_shed_kw",
                min_value=0.0,
            )
        )
        events.append(
            _ParsedDREvent(
                event_id=raw_id,
                start_step=start_step,
                end_step=end_step,
                incentive_eur_per_mwh=incentive,
                target_shed_kw=target_shed_kw,
            )
        )
    return events


def _build_step_dr_map(
    events: list[_ParsedDREvent],
    horizon: int,
) -> tuple[list[int], list[float], list[float | None]]:
    """Map each time step to at most one winning DR event (no double-counting).

    If multiple events overlap at a step, the event with the highest
    ``incentive_eur_per_mwh`` owns that step (tie-broken by first defined).
    """
    step_event_idx: list[int] = [-1] * horizon
    step_rate: list[float] = [0.0] * horizon
    step_cap: list[float | None] = [None] * horizon

    for ev_idx, ev in enumerate(events):
        for t in range(ev.start_step, ev.end_step):
            prev_idx = step_event_idx[t]
            if prev_idx == -1 or ev.incentive_eur_per_mwh > step_rate[t]:
                step_event_idx[t] = ev_idx
                step_rate[t] = ev.incentive_eur_per_mwh
                step_cap[t] = ev.target_shed_kw

    return step_event_idx, step_rate, step_cap


# ---------------------------------------------------------------------------
# Schedule verification & profile reconstruction
# ---------------------------------------------------------------------------
def _reconstruct_profiles(
    dag: _ParsedDAG,
    schedule: dict[str, int | None],
    base_load_kw: list[float],
    horizon: int,
) -> tuple[list[float], list[float]]:
    """Recompute exact batch and site total load profiles (kW) using ``math.fsum``."""
    step_terms: list[list[float]] = [[] for _ in range(horizon)]
    for jid in dag.topo_order:
        start = schedule.get(jid)
        if start is None:
            continue
        job = dag.jobs[jid]
        if start < 0 or start + job.duration_steps > horizon:
            continue
        profile = job.power_profile_kw
        for offset in range(job.duration_steps):
            step_terms[start + offset].append(profile[offset])

    batch_load_kw = [math.fsum(terms) for terms in step_terms]
    total_load_kw = [
        math.fsum((base_load_kw[t], batch_load_kw[t])) for t in range(horizon)
    ]
    return batch_load_kw, total_load_kw


def _verify_schedule_internal(
    dag: _ParsedDAG,
    schedule: dict[str, int | None],
    base_load_kw: list[float],
    p_site_max_kw: list[float] | None,
    horizon: int,
) -> tuple[list[dict[str, Any]], list[float], list[float]]:
    """Check all batch scheduling constraints and return violations + exact profiles."""
    if not isinstance(schedule, dict):
        raise ValueError(
            "'schedule' must be a dict mapping job_id to start_step or None"
        )

    violations: list[dict[str, Any]] = []

    # Validate keys and value types
    for key, val in schedule.items():
        if not isinstance(key, str):
            raise ValueError("All keys in 'schedule' must be strings")
        if val is not None and (isinstance(val, bool) or not isinstance(val, int)):
            raise ValueError(
                f"schedule['{key}'] must be an int or None (bool is not allowed)"
            )
        if key not in dag.jobs:
            violations.append(
                {
                    "type": "unknown_job",
                    "job_id": key,
                    "detail": f"Schedule references unknown job '{key}'",
                }
            )

    for jid in dag.job_order:
        if jid not in schedule:
            violations.append(
                {
                    "type": "missing_job",
                    "job_id": jid,
                    "detail": f"Job '{jid}' is missing from schedule",
                }
            )

    # Validate per-job window and interruptibility rules
    for jid in dag.topo_order:
        if jid not in schedule:
            continue
        job = dag.jobs[jid]
        start = schedule[jid]
        if start is None:
            if not job.interruptible:
                violations.append(
                    {
                        "type": "non_interruptible_shed",
                        "job_id": jid,
                        "detail": f"Non-interruptible job '{jid}' cannot be shed",
                    }
                )
            continue

        if start < 0 or start + job.duration_steps > horizon:
            violations.append(
                {
                    "type": "horizon_violation",
                    "job_id": jid,
                    "start_step": start,
                    "end_step": start + job.duration_steps,
                    "horizon_steps": horizon,
                    "detail": (
                        f"Job '{jid}' interval [{start}, {start + job.duration_steps}) "
                        f"lies outside horizon [0, {horizon})"
                    ),
                }
            )
        if start < job.release_step:
            violations.append(
                {
                    "type": "release_violation",
                    "job_id": jid,
                    "start_step": start,
                    "release_step": job.release_step,
                    "detail": (
                        f"Job '{jid}' starts at {start} before release_step "
                        f"{job.release_step}"
                    ),
                }
            )
        if start + job.duration_steps > job.deadline_step:
            violations.append(
                {
                    "type": "deadline_violation",
                    "job_id": jid,
                    "end_step": start + job.duration_steps,
                    "deadline_step": job.deadline_step,
                    "detail": (
                        f"Job '{jid}' finishes at {start + job.duration_steps} after "
                        f"deadline_step {job.deadline_step}"
                    ),
                }
            )

    # Validate precedence constraints (including shed-predecessor propagation)
    for jid in dag.topo_order:
        if jid not in schedule:
            continue
        start = schedule[jid]
        if start is None:
            continue
        for pred_id in dag.preds[jid]:
            if pred_id not in schedule:
                continue
            pred_start = schedule[pred_id]
            if pred_start is None:
                violations.append(
                    {
                        "type": "shed_predecessor_violation",
                        "job_id": jid,
                        "predecessor_id": pred_id,
                        "detail": (
                            f"Job '{jid}' is scheduled at {start}, but predecessor "
                            f"'{pred_id}' is shed"
                        ),
                    }
                )
            else:
                pred_end = pred_start + dag.jobs[pred_id].duration_steps
                if start < pred_end:
                    violations.append(
                        {
                            "type": "precedence_violation",
                            "job_id": jid,
                            "predecessor_id": pred_id,
                            "start_step": start,
                            "predecessor_end_step": pred_end,
                            "detail": (
                                f"Job '{jid}' starts at {start} before predecessor "
                                f"'{pred_id}' finishes at {pred_end}"
                            ),
                        }
                    )

    batch_load_kw, total_load_kw = _reconstruct_profiles(
        dag, schedule, base_load_kw, horizon
    )

    # Validate per-step site power cap
    if p_site_max_kw is not None:
        for t in range(horizon):
            cap = p_site_max_kw[t]
            total = total_load_kw[t]
            if total > cap + _cap_tol(cap):
                violations.append(
                    {
                        "type": "site_power_cap_violation",
                        "step": t,
                        "total_load_kw": total,
                        "p_site_max_kw": cap,
                        "excess_kw": total - cap,
                        "detail": (
                            f"Step {t}: site load {total:.6f} kW exceeds "
                            f"p_site_max_kw {cap:.6f} kW"
                        ),
                    }
                )

    return violations, batch_load_kw, total_load_kw


# ---------------------------------------------------------------------------
# Baseline ASAP scheduler
# ---------------------------------------------------------------------------
def _fits_site_cap(
    job: _ParsedJob,
    start: int,
    total_load: list[float],
    p_site_max_kw: list[float] | None,
) -> bool:
    """Return True if placing ``job`` at ``start`` respects per-step site cap."""
    if p_site_max_kw is None:
        return True
    profile = job.power_profile_kw
    for k in range(job.duration_steps):
        t = start + k
        cap = p_site_max_kw[t]
        if total_load[t] + profile[k] > cap + _cap_tol(cap):
            return False
    return True


def _try_asap_priority(
    dag: _ParsedDAG,
    base_load_kw: list[float],
    p_site_max_kw: list[float] | None,
    *,
    edf_first: bool,
) -> tuple[dict[str, int | None] | None, str]:
    """Deterministic topological ASAP list scheduler."""
    remaining_preds: dict[str, int] = {
        jid: len(dag.preds[jid]) for jid in dag.topo_order
    }
    ready: list[str] = [jid for jid in dag.topo_order if remaining_preds[jid] == 0]

    def _priority_key(jid: str) -> tuple[int, int, int, int]:
        if edf_first:
            return (
                dag.latest_start[jid],
                dag.latest_finish[jid],
                dag.earliest_start[jid],
                dag.jobs[jid].index,
            )
        return (
            dag.earliest_start[jid],
            dag.latest_start[jid],
            dag.slack_steps[jid],
            dag.jobs[jid].index,
        )

    total_load = list(base_load_kw)
    schedule: dict[str, int | None] = {}

    while ready:
        ready.sort(key=_priority_key)
        jid = ready.pop(0)
        job = dag.jobs[jid]

        est = job.release_step
        for p_id in dag.preds[jid]:
            p_start = schedule[p_id]
            if p_start is not None:
                p_end = p_start + dag.jobs[p_id].duration_steps
                if p_end > est:
                    est = p_end

        lst = dag.latest_start[jid]
        chosen: int | None = None
        for s in range(est, lst + 1):
            if _fits_site_cap(job, s, total_load, p_site_max_kw):
                chosen = s
                break

        if chosen is None:
            return (
                None,
                f"Site power cap infeasible: cannot schedule job '{jid}' "
                f"within feasible window [{est}, {lst}]",
            )

        schedule[jid] = chosen
        profile = job.power_profile_kw
        for k in range(job.duration_steps):
            total_load[chosen + k] += profile[k]

        for s_id in dag.succs[jid]:
            remaining_preds[s_id] -= 1
            if remaining_preds[s_id] == 0:
                ready.append(s_id)

    return schedule, ""


def _compute_baseline_asap(
    dag: _ParsedDAG,
    base_load_kw: list[float],
    p_site_max_kw: list[float] | None,
    horizon: int,
) -> dict[str, int | None]:
    """Compute a deterministic feasible ASAP baseline or raise ValueError."""
    if p_site_max_kw is not None:
        for t in range(horizon):
            if base_load_kw[t] > p_site_max_kw[t] + _cap_tol(p_site_max_kw[t]):
                raise ValueError(
                    f"Site power cap infeasible at step {t}: base_load_kw "
                    f"({base_load_kw[t]}) > p_site_max_kw ({p_site_max_kw[t]})"
                )

    sched, err = _try_asap_priority(dag, base_load_kw, p_site_max_kw, edf_first=False)
    if sched is not None:
        return sched

    sched_edf, err_edf = _try_asap_priority(
        dag, base_load_kw, p_site_max_kw, edf_first=True
    )
    if sched_edf is not None:
        return sched_edf

    raise ValueError(err or err_edf)


# ---------------------------------------------------------------------------
# Cost, DR & peak evaluation helpers
# ---------------------------------------------------------------------------
def _step_dr_incentive_eur(
    baseline_batch_kw: float,
    opt_batch_kw: float,
    rate_eur_per_mwh: float,
    target_cap_kw: float | None,
    dt_hours: float,
) -> float:
    """Exact DR curtailment incentive at a single step (EUR)."""
    if rate_eur_per_mwh <= 0.0:
        return 0.0
    raw_shed = baseline_batch_kw - opt_batch_kw
    if raw_shed <= 0.0:
        return 0.0
    eligible_kw = raw_shed if target_cap_kw is None else min(raw_shed, target_cap_kw)
    return eligible_kw * dt_hours * (rate_eur_per_mwh / _KWH_PER_MWH)


def _evaluate_schedule_kpis(
    *,
    mode: str,
    dag: _ParsedDAG,
    schedule: dict[str, int | None],
    base_load_kw: list[float],
    p_site_max_kw: list[float] | None,
    electricity_price: list[float],
    grid_ef: list[float],
    carbon_price: float,
    peak_tariff: float,
    dr_events: list[_ParsedDREvent],
    step_event_idx: list[int],
    step_dr_rate: list[float],
    step_dr_cap: list[float | None],
    baseline_batch_load_kw: list[float] | None,
    dt_hours: float,
    horizon: int,
) -> dict[str, Any]:
    """Compute exact reconciled KPIs and per-job/per-event breakdowns."""
    violations, batch_load_kw, total_load_kw = _verify_schedule_internal(
        dag, schedule, base_load_kw, p_site_max_kw, horizon
    )

    dt_mwh = dt_hours / _KWH_PER_MWH
    carbon_eur_per_kg = carbon_price / _KG_PER_TONNE

    batch_energy_kwh = math.fsum(p * dt_hours for p in batch_load_kw)
    total_site_energy_kwh = math.fsum(p * dt_hours for p in total_load_kw)

    batch_energy_cost_eur = math.fsum(
        batch_load_kw[t] * dt_mwh * electricity_price[t] for t in range(horizon)
    )
    energy_cost_eur = math.fsum(
        total_load_kw[t] * dt_mwh * electricity_price[t] for t in range(horizon)
    )

    batch_co2_kg = math.fsum(
        batch_load_kw[t] * dt_hours * grid_ef[t] for t in range(horizon)
    )
    co2_kg = math.fsum(total_load_kw[t] * dt_hours * grid_ef[t] for t in range(horizon))

    batch_carbon_cost_eur = batch_co2_kg * carbon_eur_per_kg
    carbon_cost_eur = co2_kg * carbon_eur_per_kg

    peak_demand_kw = max(total_load_kw) if total_load_kw else 0.0
    peak_tariff_cost_eur = peak_demand_kw * peak_tariff

    # Per-job breakdown and shed accounting
    job_results: list[dict[str, Any]] = []
    shed_energy_terms: list[float] = []
    shed_comp_terms: list[float] = []
    scheduled_count = 0
    shed_count = 0

    for jid in dag.job_order:
        job = dag.jobs[jid]
        start = schedule[jid]
        if start is None:
            shed_count += 1
            shed_energy_terms.append(job.energy_kwh)
            shed_comp_terms.append(job.shed_cost_eur)
            job_results.append(
                {
                    "job_id": jid,
                    "start_step": None,
                    "end_step": None,
                    "duration_steps": job.duration_steps,
                    "shed": True,
                    "energy_kwh": 0.0,
                    "shed_energy_kwh": job.energy_kwh,
                    "energy_cost_eur": 0.0,
                    "co2_kg": 0.0,
                    "carbon_cost_eur": 0.0,
                    "shed_compensation_eur": job.shed_cost_eur,
                    "earliest_start": dag.earliest_start[jid],
                    "latest_start": dag.latest_start[jid],
                    "slack_steps": dag.slack_steps[jid],
                }
            )
        else:
            scheduled_count += 1
            profile = job.power_profile_kw
            j_energy_cost = math.fsum(
                profile[k] * dt_mwh * electricity_price[start + k]
                for k in range(job.duration_steps)
            )
            j_co2 = math.fsum(
                profile[k] * dt_hours * grid_ef[start + k]
                for k in range(job.duration_steps)
            )
            j_carbon_cost = j_co2 * carbon_eur_per_kg
            job_results.append(
                {
                    "job_id": jid,
                    "start_step": start,
                    "end_step": start + job.duration_steps,
                    "duration_steps": job.duration_steps,
                    "shed": False,
                    "energy_kwh": job.energy_kwh,
                    "shed_energy_kwh": 0.0,
                    "energy_cost_eur": j_energy_cost,
                    "co2_kg": j_co2,
                    "carbon_cost_eur": j_carbon_cost,
                    "shed_compensation_eur": 0.0,
                    "earliest_start": dag.earliest_start[jid],
                    "latest_start": dag.latest_start[jid],
                    "slack_steps": dag.slack_steps[jid],
                }
            )

    shed_energy_kwh = math.fsum(shed_energy_terms)
    shed_compensation_eur = math.fsum(shed_comp_terms)

    # DR event settlement against baseline_batch_load_kw
    event_raw_kwh: list[list[float]] = [[] for _ in dr_events]
    event_elig_kwh: list[list[float]] = [[] for _ in dr_events]
    event_inc_eur: list[list[float]] = [[] for _ in dr_events]
    event_peak_shed: list[float] = [0.0] * len(dr_events)

    if baseline_batch_load_kw is not None and dr_events:
        for t in range(horizon):
            ev_idx = step_event_idx[t]
            if ev_idx == -1:
                continue
            raw_shed = max(0.0, baseline_batch_load_kw[t] - batch_load_kw[t])
            if raw_shed <= 0.0:
                continue
            cap_kw = step_dr_cap[t]
            elig_kw = raw_shed if cap_kw is None else min(raw_shed, cap_kw)
            event_raw_kwh[ev_idx].append(raw_shed * dt_hours)
            event_elig_kwh[ev_idx].append(elig_kw * dt_hours)
            event_inc_eur[ev_idx].append(elig_kw * dt_mwh * step_dr_rate[t])
            if raw_shed > event_peak_shed[ev_idx]:
                event_peak_shed[ev_idx] = raw_shed

    dr_event_results: list[dict[str, Any]] = []
    dr_incentive_terms: list[float] = []
    for ev_idx, ev in enumerate(dr_events):
        ev_inc = math.fsum(event_inc_eur[ev_idx])
        dr_incentive_terms.append(ev_inc)
        dr_event_results.append(
            {
                "event_id": ev.event_id,
                "start_step": ev.start_step,
                "end_step": ev.end_step,
                "incentive_eur_per_mwh": ev.incentive_eur_per_mwh,
                "target_shed_kw": ev.target_shed_kw,
                "curtailed_energy_kwh": math.fsum(event_raw_kwh[ev_idx]),
                "eligible_curtailed_energy_kwh": math.fsum(event_elig_kwh[ev_idx]),
                "peak_shed_kw": event_peak_shed[ev_idx],
                "incentive_eur": ev_inc,
            }
        )

    dr_incentive_eur = math.fsum(dr_incentive_terms)
    total_cost_eur = math.fsum(
        (
            energy_cost_eur,
            carbon_cost_eur,
            peak_tariff_cost_eur,
            shed_compensation_eur,
        )
    )
    net_cost_eur = math.fsum((total_cost_eur, -dr_incentive_eur))

    return {
        "mode": mode,
        "schedule": dict(schedule),
        "job_results": job_results,
        "schedule_feasible": len(violations) == 0,
        "violations": violations,
        "batch_load_kw": batch_load_kw,
        "total_load_kw": total_load_kw,
        "batch_energy_kwh": batch_energy_kwh,
        "shed_energy_kwh": shed_energy_kwh,
        "total_site_energy_kwh": total_site_energy_kwh,
        "peak_demand_kw": peak_demand_kw,
        "batch_energy_cost_eur": batch_energy_cost_eur,
        "energy_cost_eur": energy_cost_eur,
        "batch_co2_kg": batch_co2_kg,
        "co2_kg": co2_kg,
        "batch_carbon_cost_eur": batch_carbon_cost_eur,
        "carbon_cost_eur": carbon_cost_eur,
        "peak_tariff_cost_eur": peak_tariff_cost_eur,
        "shed_compensation_eur": shed_compensation_eur,
        "dr_incentive_eur": dr_incentive_eur,
        "dr_event_results": dr_event_results,
        "total_cost_eur": total_cost_eur,
        "net_cost_eur": net_cost_eur,
        "scheduled_job_count": scheduled_count,
        "shed_job_count": shed_count,
        "topological_order": list(dag.topo_order),
        "critical_path_jobs": list(dag.critical_path_jobs),
    }


# ---------------------------------------------------------------------------
# Cost, Carbon, Peak & DR-Event Optimal Batch Scheduler
# ---------------------------------------------------------------------------
def _find_weakly_connected_components(dag: _ParsedDAG) -> list[list[str]]:
    """Decompose the DAG into weakly connected components in topological order."""
    visited: set[str] = set()
    topo_rank = {jid: idx for idx, jid in enumerate(dag.topo_order)}
    components: list[list[str]] = []

    for root in dag.topo_order:
        if root in visited:
            continue
        comp: list[str] = []
        queue: deque[str] = deque([root])
        visited.add(root)
        while queue:
            node = queue.popleft()
            comp.append(node)
            for nb in dag.preds[node]:
                if nb not in visited:
                    visited.add(nb)
                    queue.append(nb)
            for nb in dag.succs[node]:
                if nb not in visited:
                    visited.add(nb)
                    queue.append(nb)
        comp.sort(key=lambda x: topo_rank[x])
        components.append(comp)
    return components


def _is_serial_chain(dag: _ParsedDAG, comp: list[str]) -> bool:
    """Return True if ``comp`` (already topologically sorted) is a serial chain."""
    if len(comp) == 0:
        return False
    for idx, jid in enumerate(comp):
        if idx == 0:
            if len(dag.preds[jid]) != 0:
                return False
        else:
            if dag.preds[jid] != (comp[idx - 1],):
                return False
        if idx == len(comp) - 1:
            if len(dag.succs[jid]) != 0:
                return False
        else:
            if dag.succs[jid] != (comp[idx + 1],):
                return False
    return True


def _job_energy_carbon_cost(
    job: _ParsedJob,
    start: int,
    c_eff: list[float],
    ceff_prefix: list[float],
    dt_mwh: float,
) -> float:
    """Exact energy + carbon cost of placing ``job`` at ``start`` (EUR)."""
    if job.is_uniform_power:
        return (
            job.uniform_power_kw
            * dt_mwh
            * (ceff_prefix[start + job.duration_steps] - ceff_prefix[start])
        )
    profile = job.power_profile_kw
    return dt_mwh * math.fsum(
        profile[k] * c_eff[start + k] for k in range(job.duration_steps)
    )


def _job_dr_penalty_eur(
    job: _ParsedJob,
    start: int,
    cur_batch_load: list[float],
    baseline_batch_load: list[float],
    step_dr_rate: list[float],
    step_dr_cap: list[float | None],
    dt_hours: float,
) -> float:
    """Forfeited DR incentive caused by placing ``job`` at ``start`` (EUR, >= 0)."""
    profile = job.power_profile_kw
    terms: list[float] = []
    for k in range(job.duration_steps):
        t = start + k
        rate = step_dr_rate[t]
        if rate <= 0.0:
            continue
        base_b = baseline_batch_load[t]
        if base_b <= 0.0:
            continue
        before = _step_dr_incentive_eur(
            base_b, cur_batch_load[t], rate, step_dr_cap[t], dt_hours
        )
        after = _step_dr_incentive_eur(
            base_b,
            cur_batch_load[t] + profile[k],
            rate,
            step_dr_cap[t],
            dt_hours,
        )
        diff = before - after
        if diff > 0.0:
            terms.append(diff)
    return math.fsum(terms) if terms else 0.0


def _job_slot_marginal_cost(
    job: _ParsedJob,
    start: int,
    *,
    c_eff: list[float],
    ceff_prefix: list[float],
    dt_hours: float,
    dt_mwh: float,
    cur_batch_load: list[float],
    cur_total_load: list[float],
    baseline_batch_load: list[float],
    step_dr_rate: list[float],
    step_dr_cap: list[float | None],
    has_dr_events: bool,
    peak_tariff: float,
    other_peak_kw: float,
) -> float:
    """Exact incremental objective cost (EUR) of placing ``job`` at ``start``."""
    cost = _job_energy_carbon_cost(job, start, c_eff, ceff_prefix, dt_mwh)
    if has_dr_events:
        cost += _job_dr_penalty_eur(
            job,
            start,
            cur_batch_load,
            baseline_batch_load,
            step_dr_rate,
            step_dr_cap,
            dt_hours,
        )
    if peak_tariff > 0.0:
        profile = job.power_profile_kw
        local_peak = other_peak_kw
        for k in range(job.duration_steps):
            val = cur_total_load[start + k] + profile[k]
            if val > local_peak:
                local_peak = val
        if local_peak > other_peak_kw:
            cost += (local_peak - other_peak_kw) * peak_tariff
    return cost


def _solve_serial_chain_dp(
    dag: _ParsedDAG,
    chain: list[str],
    *,
    c_eff: list[float],
    ceff_prefix: list[float],
    dt_hours: float,
    dt_mwh: float,
    cur_batch_load: list[float],
    cur_total_load: list[float],
    baseline_batch_load: list[float],
    p_site_max_kw: list[float] | None,
    step_dr_rate: list[float],
    step_dr_cap: list[float | None],
    has_dr_events: bool,
    peak_tariff: float,
    other_peak_kw: float,
) -> dict[str, int | None] | None:
    """Exact O(k * W) DP for a serial precedence chain, including interruptible suffix shedding."""
    k_len = len(chain)
    # dp[i] maps start_step -> (min_total_cost, next_start_or_None)
    # Also track option where jobs [i..k_len-1] are all shed if all are interruptible.
    inf = math.inf
    dp_costs: list[dict[int, float]] = [{} for _ in range(k_len)]
    dp_next: list[dict[int, int | None]] = [{} for _ in range(k_len)]
    shed_tail_cost: list[float] = [inf] * (k_len + 1)
    shed_tail_cost[k_len] = 0.0

    # Precompute cost of shedding suffix [i..k_len-1]
    for i in range(k_len - 1, -1, -1):
        job = dag.jobs[chain[i]]
        if job.interruptible and math.isfinite(shed_tail_cost[i + 1]):
            shed_tail_cost[i] = job.shed_cost_eur + shed_tail_cost[i + 1]

    # Suffix-minimum lookup for next stage i+1
    next_suf_cost: dict[int, float] = {}
    next_suf_start: dict[int, int | None] = {}

    for i in range(k_len - 1, -1, -1):
        jid = chain[i]
        job = dag.jobs[jid]
        est = dag.earliest_start[jid]
        lst = dag.latest_start[jid]
        dur = job.duration_steps

        curr_costs: dict[int, float] = {}
        curr_next: dict[int, int | None] = {}

        for s in range(est, lst + 1):
            if not _fits_site_cap(job, s, cur_total_load, p_site_max_kw):
                continue

            slot_cost = _job_slot_marginal_cost(
                job,
                s,
                c_eff=c_eff,
                ceff_prefix=ceff_prefix,
                dt_hours=dt_hours,
                dt_mwh=dt_mwh,
                cur_batch_load=cur_batch_load,
                cur_total_load=cur_total_load,
                baseline_batch_load=baseline_batch_load,
                step_dr_rate=step_dr_rate,
                step_dr_cap=step_dr_cap,
                has_dr_events=has_dr_events,
                peak_tariff=peak_tariff,
                other_peak_kw=other_peak_kw,
            )

            if i == k_len - 1:
                curr_costs[s] = slot_cost
                curr_next[s] = None
            else:
                next_min_start = s + dur
                best_tail = inf
                chosen_nxt: int | None = None
                if next_min_start in next_suf_cost:
                    best_tail = next_suf_cost[next_min_start]
                    chosen_nxt = next_suf_start[next_min_start]
                shed_c = shed_tail_cost[i + 1]
                if math.isfinite(shed_c) and (
                    not math.isfinite(best_tail)
                    or shed_c < best_tail - _IMPROVEMENT_TOL
                ):
                    best_tail = shed_c
                    chosen_nxt = None
                if math.isfinite(best_tail):
                    curr_costs[s] = slot_cost + best_tail
                    curr_next[s] = chosen_nxt

        dp_costs[i] = curr_costs
        dp_next[i] = curr_next

        # Build suffix min table for stage i indexed by required minimum start
        if i > 0:
            prev_job = dag.jobs[chain[i - 1]]
            min_query = dag.earliest_start[chain[i - 1]] + prev_job.duration_steps
            max_query = max(
                lst, dag.latest_start[chain[i - 1]] + prev_job.duration_steps
            )
            suf_c: dict[int, float] = {}
            suf_s: dict[int, int | None] = {}
            best_c = inf
            best_s: int | None = None
            for t in range(max_query, min(est, min_query) - 1, -1):
                if t in curr_costs and curr_costs[t] <= best_c:
                    best_c = curr_costs[t]
                    best_s = t
                if math.isfinite(best_c):
                    suf_c[t] = best_c
                    suf_s[t] = best_s
            next_suf_cost = suf_c
            next_suf_start = suf_s

    # Pick globally optimal start for chain[0]; shed entire chain only if strictly cheaper
    best_total = inf
    first_start: int | None = None
    for s in sorted(dp_costs[0]):
        cand = dp_costs[0][s]
        if cand < best_total - _IMPROVEMENT_TOL or (
            not math.isfinite(best_total) and math.isfinite(cand)
        ):
            best_total = cand
            first_start = s
    if math.isfinite(shed_tail_cost[0]) and (
        not math.isfinite(best_total)
        or shed_tail_cost[0] < best_total - _IMPROVEMENT_TOL
    ):
        best_total = shed_tail_cost[0]
        first_start = None

    if not math.isfinite(best_total):
        return None

    result: dict[str, int | None] = {}
    curr_s: int | None = first_start
    for i, jid in enumerate(chain):
        result[jid] = curr_s
        if curr_s is not None:
            curr_s = dp_next[i][curr_s]
    return result


def _construct_cost_guided_schedule(
    dag: _ParsedDAG,
    components: list[list[str]],
    *,
    c_eff: list[float],
    ceff_prefix: list[float],
    base_load_kw: list[float],
    baseline_batch_load: list[float],
    p_site_max_kw: list[float] | None,
    step_dr_rate: list[float],
    step_dr_cap: list[float | None],
    has_dr_events: bool,
    peak_tariff: float,
    dt_hours: float,
    dt_mwh: float,
    prefer_late_tiebreak: bool,
) -> dict[str, int | None] | None:
    """Construct a cost-, carbon-, peak-, and DR-aware feasible schedule."""
    horizon = len(base_load_kw)
    cur_batch_load = [0.0] * horizon
    cur_total_load = list(base_load_kw)
    cur_peak = max(cur_total_load) if cur_total_load else 0.0
    schedule: dict[str, int | None] = {}

    # Order components by tightest minimum slack first so constrained components place first
    ordered_components = sorted(
        components,
        key=lambda comp: (
            min(dag.slack_steps[j] for j in comp),
            min(dag.earliest_start[j] for j in comp),
            dag.jobs[comp[0]].index,
        ),
    )

    for comp in ordered_components:
        if _is_serial_chain(dag, comp):
            chain_sched = _solve_serial_chain_dp(
                dag,
                comp,
                c_eff=c_eff,
                ceff_prefix=ceff_prefix,
                dt_hours=dt_hours,
                dt_mwh=dt_mwh,
                cur_batch_load=cur_batch_load,
                cur_total_load=cur_total_load,
                baseline_batch_load=baseline_batch_load,
                p_site_max_kw=p_site_max_kw,
                step_dr_rate=step_dr_rate,
                step_dr_cap=step_dr_cap,
                has_dr_events=has_dr_events,
                peak_tariff=peak_tariff,
                other_peak_kw=cur_peak,
            )
            if chain_sched is None:
                return None
            for jid in comp:
                s = chain_sched[jid]
                schedule[jid] = s
                if s is not None:
                    job = dag.jobs[jid]
                    profile = job.power_profile_kw
                    for k in range(job.duration_steps):
                        t = s + k
                        cur_batch_load[t] += profile[k]
                        cur_total_load[t] += profile[k]
                        if cur_total_load[t] > cur_peak:
                            cur_peak = cur_total_load[t]
            continue

        # General branching DAG component:
        # 1. Bottom-up independent suffix-min cost estimate per job for lookahead.
        downstream_suf_min: dict[str, dict[int, float]] = {}
        for jid in reversed(comp):
            job = dag.jobs[jid]
            est = dag.earliest_start[jid]
            lst = dag.latest_start[jid]
            dur = job.duration_steps
            node_costs: dict[int, float] = {}
            for s in range(est, lst + 1):
                if not _fits_site_cap(job, s, cur_total_load, p_site_max_kw):
                    continue
                own = _job_slot_marginal_cost(
                    job,
                    s,
                    c_eff=c_eff,
                    ceff_prefix=ceff_prefix,
                    dt_hours=dt_hours,
                    dt_mwh=dt_mwh,
                    cur_batch_load=cur_batch_load,
                    cur_total_load=cur_total_load,
                    baseline_batch_load=baseline_batch_load,
                    step_dr_rate=step_dr_rate,
                    step_dr_cap=step_dr_cap,
                    has_dr_events=has_dr_events,
                    peak_tariff=peak_tariff,
                    other_peak_kw=cur_peak,
                )
                child_est = 0.0
                feasible_children = True
                for c_id in dag.succs[jid]:
                    c_table = downstream_suf_min[c_id]
                    req = s + dur
                    if req in c_table:
                        child_est += c_table[req]
                    elif dag.can_shed_subgraph[c_id]:
                        child_est += dag.jobs[c_id].shed_cost_eur
                    else:
                        feasible_children = False
                        break
                if feasible_children:
                    node_costs[s] = own + child_est

            # Build suffix minimum for parents querying req >= earliest finish
            suf_map: dict[int, float] = {}
            best_v = math.inf
            min_s = est
            for p_id in dag.preds[jid]:
                p_ef = dag.earliest_start[p_id] + dag.jobs[p_id].duration_steps
                if p_ef < min_s:
                    min_s = p_ef
            for t in range(lst, min_s - 1, -1):
                if t in node_costs and node_costs[t] < best_v:
                    best_v = node_costs[t]
                if math.isfinite(best_v):
                    suf_map[t] = best_v
            downstream_suf_min[jid] = suf_map

        # 2. Place jobs in topological order (least-slack priority within ready set)
        rem_preds = {jid: len(dag.preds[jid]) for jid in comp}
        ready = [jid for jid in comp if rem_preds[jid] == 0]
        while ready:
            ready.sort(
                key=lambda x: (
                    dag.slack_steps[x],
                    dag.latest_start[x],
                    dag.jobs[x].index,
                )
            )
            jid = ready.pop(0)
            job = dag.jobs[jid]

            # If any predecessor was shed, this job must also be shed
            if any(schedule[p_id] is None for p_id in dag.preds[jid]):
                if not job.interruptible:
                    return None
                schedule[jid] = None
                for s_id in dag.succs[jid]:
                    rem_preds[s_id] -= 1
                    if rem_preds[s_id] == 0:
                        ready.append(s_id)
                continue

            est = job.release_step
            for p_id in dag.preds[jid]:
                p_start = schedule[p_id]
                if p_start is not None:
                    p_end = p_start + dag.jobs[p_id].duration_steps
                    if p_end > est:
                        est = p_end
            lst = dag.latest_start[jid]

            best_s: int | None = None
            best_score = math.inf
            slot_iter = (
                range(lst, est - 1, -1) if prefer_late_tiebreak else range(est, lst + 1)
            )
            for s in slot_iter:
                if not _fits_site_cap(job, s, cur_total_load, p_site_max_kw):
                    continue
                own = _job_slot_marginal_cost(
                    job,
                    s,
                    c_eff=c_eff,
                    ceff_prefix=ceff_prefix,
                    dt_hours=dt_hours,
                    dt_mwh=dt_mwh,
                    cur_batch_load=cur_batch_load,
                    cur_total_load=cur_total_load,
                    baseline_batch_load=baseline_batch_load,
                    step_dr_rate=step_dr_rate,
                    step_dr_cap=step_dr_cap,
                    has_dr_events=has_dr_events,
                    peak_tariff=peak_tariff,
                    other_peak_kw=cur_peak,
                )
                lookahead = 0.0
                for c_id in dag.succs[jid]:
                    c_table = downstream_suf_min[c_id]
                    req = s + job.duration_steps
                    if req in c_table:
                        lookahead += c_table[req]
                score = own + lookahead
                if score < best_score - _IMPROVEMENT_TOL:
                    best_score = score
                    best_s = s

            # Consider shedding entire interruptible subgraph if strictly cheaper
            if dag.can_shed_subgraph[jid]:
                sub_shed_cost = math.fsum(
                    [job.shed_cost_eur]
                    + [dag.jobs[d_id].shed_cost_eur for d_id in dag.descendants[jid]]
                )
                if sub_shed_cost < best_score - _IMPROVEMENT_TOL:
                    best_s = None
                    best_score = sub_shed_cost

            if not math.isfinite(best_score):
                return None

            schedule[jid] = best_s
            if best_s is not None:
                profile = job.power_profile_kw
                for k in range(job.duration_steps):
                    t = best_s + k
                    cur_batch_load[t] += profile[k]
                    cur_total_load[t] += profile[k]
                    if cur_total_load[t] > cur_peak:
                        cur_peak = cur_total_load[t]

            for s_id in dag.succs[jid]:
                rem_preds[s_id] -= 1
                if rem_preds[s_id] == 0:
                    ready.append(s_id)

    return schedule


def _fast_schedule_net_cost(
    dag: _ParsedDAG,
    schedule: dict[str, int | None],
    *,
    base_load_kw: list[float],
    baseline_batch_load: list[float],
    c_eff: list[float],
    step_dr_rate: list[float],
    step_dr_cap: list[float | None],
    has_dr_events: bool,
    peak_tariff: float,
    dt_hours: float,
    dt_mwh: float,
) -> float:
    """Exact schedule net objective cost (EUR) for candidate comparison."""
    horizon = len(base_load_kw)
    batch_load, total_load = _reconstruct_profiles(dag, schedule, base_load_kw, horizon)
    energy_carbon = math.fsum(total_load[t] * dt_mwh * c_eff[t] for t in range(horizon))
    peak_cost = (
        (max(total_load) * peak_tariff) if (peak_tariff > 0.0 and total_load) else 0.0
    )
    shed_cost = math.fsum(
        dag.jobs[jid].shed_cost_eur for jid in dag.topo_order if schedule[jid] is None
    )
    dr_inc = 0.0
    if has_dr_events:
        dr_inc = math.fsum(
            _step_dr_incentive_eur(
                baseline_batch_load[t],
                batch_load[t],
                step_dr_rate[t],
                step_dr_cap[t],
                dt_hours,
            )
            for t in range(horizon)
            if step_dr_rate[t] > 0.0
        )
    return math.fsum((energy_carbon, peak_cost, shed_cost, -dr_inc))


def _refine_coordinate_descent(
    dag: _ParsedDAG,
    components: list[list[str]],
    initial_schedule: dict[str, int | None],
    *,
    c_eff: list[float],
    ceff_prefix: list[float],
    base_load_kw: list[float],
    baseline_batch_load: list[float],
    p_site_max_kw: list[float] | None,
    step_dr_rate: list[float],
    step_dr_cap: list[float | None],
    has_dr_events: bool,
    peak_tariff: float,
    dt_hours: float,
    dt_mwh: float,
) -> dict[str, int | None]:
    """Iterative exact coordinate-descent + chain-DP + interruptible-subgraph refinement."""
    horizon = len(base_load_kw)
    schedule = dict(initial_schedule)
    cur_batch_load, cur_total_load = _reconstruct_profiles(
        dag, schedule, base_load_kw, horizon
    )

    def _recompute_peak() -> tuple[float, int]:
        if not cur_total_load or peak_tariff <= 0.0:
            return 0.0, 0
        pk = max(cur_total_load)
        cnt = 0
        thresh = pk - _cap_tol(pk)
        for val in cur_total_load:
            if val >= thresh:
                cnt += 1
        return pk, cnt

    cur_peak, peak_step_count = _recompute_peak()

    serial_chains = [
        comp for comp in components if len(comp) >= 2 and _is_serial_chain(dag, comp)
    ]

    def _remove_job(job: _ParsedJob, start: int) -> None:
        """Subtract job from load arrays and update peak-step counter."""
        nonlocal peak_step_count
        profile = job.power_profile_kw
        thresh = cur_peak - _cap_tol(cur_peak)
        for k in range(job.duration_steps):
            t = start + k
            p_k = profile[k]
            if peak_tariff > 0.0 and p_k > 0.0 and cur_total_load[t] >= thresh:
                peak_step_count -= 1
            cur_batch_load[t] -= p_k
            cur_total_load[t] -= p_k

    def _ensure_other_peak() -> float:
        nonlocal cur_peak, peak_step_count
        if peak_tariff <= 0.0:
            return 0.0
        if peak_step_count <= 0:
            cur_peak, peak_step_count = _recompute_peak()
        return cur_peak

    def _add_job(job: _ParsedJob, start: int) -> None:
        nonlocal cur_peak, peak_step_count
        profile = job.power_profile_kw
        for k in range(job.duration_steps):
            t = start + k
            p_k = profile[k]
            tol = _cap_tol(cur_peak)
            was_at_peak = peak_tariff > 0.0 and cur_total_load[t] >= cur_peak - tol
            cur_batch_load[t] += p_k
            cur_total_load[t] += p_k
            if peak_tariff > 0.0 and p_k > 0.0:
                new_val = cur_total_load[t]
                if new_val > cur_peak + tol:
                    cur_peak = new_val
                    peak_step_count = 1
                elif new_val >= cur_peak - tol:
                    if new_val > cur_peak:
                        cur_peak, peak_step_count = _recompute_peak()
                    elif not was_at_peak:
                        peak_step_count += 1

    def _chain_exact_marginal_cost(
        chain: list[str],
        chain_sched: dict[str, int | None],
        other_peak: float,
    ) -> float:
        cost_terms: list[float] = []
        local_peak = other_peak
        for c_jid in chain:
            c_job = dag.jobs[c_jid]
            s_val = chain_sched[c_jid]
            if s_val is None:
                cost_terms.append(c_job.shed_cost_eur)
                continue
            cost_terms.append(
                _job_energy_carbon_cost(c_job, s_val, c_eff, ceff_prefix, dt_mwh)
            )
            if has_dr_events:
                cost_terms.append(
                    _job_dr_penalty_eur(
                        c_job,
                        s_val,
                        cur_batch_load,
                        baseline_batch_load,
                        step_dr_rate,
                        step_dr_cap,
                        dt_hours,
                    )
                )
            if peak_tariff > 0.0:
                c_prof = c_job.power_profile_kw
                for k in range(c_job.duration_steps):
                    val = cur_total_load[s_val + k] + c_prof[k]
                    if val > local_peak:
                        local_peak = val
        if peak_tariff > 0.0 and local_peak > other_peak:
            cost_terms.append((local_peak - other_peak) * peak_tariff)
        return math.fsum(cost_terms)

    for _ in range(_MAX_LOCAL_SEARCH_ITERS):
        improved = False

        # Pass 1: single-job exact re-optimization (forward + reverse topo)
        for sweep in (dag.topo_order, list(reversed(dag.topo_order))):
            for jid in sweep:
                job = dag.jobs[jid]
                old_start = schedule[jid]

                # Check if job can currently be scheduled (all predecessors must be scheduled)
                preds_all_scheduled = all(
                    schedule[p_id] is not None for p_id in dag.preds[jid]
                )
                has_scheduled_succ = any(
                    schedule[s_id] is not None for s_id in dag.succs[jid]
                )

                # Remove job temporarily if currently scheduled
                if old_start is not None:
                    _remove_job(job, old_start)
                    other_peak = _ensure_other_peak()
                    cur_cost = _job_slot_marginal_cost(
                        job,
                        old_start,
                        c_eff=c_eff,
                        ceff_prefix=ceff_prefix,
                        dt_hours=dt_hours,
                        dt_mwh=dt_mwh,
                        cur_batch_load=cur_batch_load,
                        cur_total_load=cur_total_load,
                        baseline_batch_load=baseline_batch_load,
                        step_dr_rate=step_dr_rate,
                        step_dr_cap=step_dr_cap,
                        has_dr_events=has_dr_events,
                        peak_tariff=peak_tariff,
                        other_peak_kw=other_peak,
                    )
                else:
                    other_peak = _ensure_other_peak()
                    cur_cost = job.shed_cost_eur

                best_choice: int | None = old_start
                best_cost = cur_cost

                # Evaluate shedding option if allowed
                if job.interruptible and not has_scheduled_succ:
                    if job.shed_cost_eur < best_cost - _IMPROVEMENT_TOL:
                        best_cost = job.shed_cost_eur
                        best_choice = None

                # Evaluate every feasible start step within current precedence window
                if preds_all_scheduled:
                    lo = job.release_step
                    for p_id in dag.preds[jid]:
                        p_s = schedule[p_id]
                        if p_s is not None:
                            p_end = p_s + dag.jobs[p_id].duration_steps
                            if p_end > lo:
                                lo = p_end
                    hi = job.deadline_step - job.duration_steps
                    for s_id in dag.succs[jid]:
                        s_s = schedule[s_id]
                        if s_s is not None:
                            s_hi = s_s - job.duration_steps
                            if s_hi < hi:
                                hi = s_hi

                    for s in range(lo, hi + 1):
                        if s == old_start:
                            continue
                        if not _fits_site_cap(job, s, cur_total_load, p_site_max_kw):
                            continue
                        cand_cost = _job_slot_marginal_cost(
                            job,
                            s,
                            c_eff=c_eff,
                            ceff_prefix=ceff_prefix,
                            dt_hours=dt_hours,
                            dt_mwh=dt_mwh,
                            cur_batch_load=cur_batch_load,
                            cur_total_load=cur_total_load,
                            baseline_batch_load=baseline_batch_load,
                            step_dr_rate=step_dr_rate,
                            step_dr_cap=step_dr_cap,
                            has_dr_events=has_dr_events,
                            peak_tariff=peak_tariff,
                            other_peak_kw=other_peak,
                        )
                        if cand_cost < best_cost - _IMPROVEMENT_TOL:
                            best_cost = cand_cost
                            best_choice = s

                schedule[jid] = best_choice
                if best_choice is not None:
                    _add_job(job, best_choice)

                if best_choice != old_start:
                    improved = True

        # Pass 2: exact chain-DP re-optimization for multi-job serial chains
        for chain in serial_chains:
            old_chain = {jid: schedule[jid] for jid in chain}
            for jid in chain:
                s_old = old_chain[jid]
                if s_old is not None:
                    _remove_job(dag.jobs[jid], s_old)
            other_peak = _ensure_other_peak()

            cand_chain = _solve_serial_chain_dp(
                dag,
                chain,
                c_eff=c_eff,
                ceff_prefix=ceff_prefix,
                dt_hours=dt_hours,
                dt_mwh=dt_mwh,
                cur_batch_load=cur_batch_load,
                cur_total_load=cur_total_load,
                baseline_batch_load=baseline_batch_load,
                p_site_max_kw=p_site_max_kw,
                step_dr_rate=step_dr_rate,
                step_dr_cap=step_dr_cap,
                has_dr_events=has_dr_events,
                peak_tariff=peak_tariff,
                other_peak_kw=other_peak,
            )
            accepted = False
            if cand_chain is not None and cand_chain != old_chain:
                old_chain_cost = _chain_exact_marginal_cost(
                    chain, old_chain, other_peak
                )
                cand_chain_cost = _chain_exact_marginal_cost(
                    chain, cand_chain, other_peak
                )
                if cand_chain_cost < old_chain_cost - _IMPROVEMENT_TOL:
                    accepted = True
                    improved = True
                    for jid in chain:
                        s_new = cand_chain[jid]
                        schedule[jid] = s_new
                        if s_new is not None:
                            _add_job(dag.jobs[jid], s_new)

            if not accepted:
                for jid in chain:
                    s_old = old_chain[jid]
                    schedule[jid] = s_old
                    if s_old is not None:
                        _add_job(dag.jobs[jid], s_old)

        # Pass 3: atomic shedding of interruptible subgraphs (job + active descendants)
        for jid in dag.topo_order:
            if schedule[jid] is None or not dag.can_shed_subgraph[jid]:
                continue
            active_group = [jid] + [
                d_id for d_id in dag.descendants[jid] if schedule[d_id] is not None
            ]
            if len(active_group) <= 1:
                continue  # already handled in single-job Pass 1
            old_net = _fast_schedule_net_cost(
                dag,
                schedule,
                base_load_kw=base_load_kw,
                baseline_batch_load=baseline_batch_load,
                c_eff=c_eff,
                step_dr_rate=step_dr_rate,
                step_dr_cap=step_dr_cap,
                has_dr_events=has_dr_events,
                peak_tariff=peak_tariff,
                dt_hours=dt_hours,
                dt_mwh=dt_mwh,
            )
            saved_starts = {g_id: schedule[g_id] for g_id in active_group}
            for g_id in active_group:
                schedule[g_id] = None
            cand_net = _fast_schedule_net_cost(
                dag,
                schedule,
                base_load_kw=base_load_kw,
                baseline_batch_load=baseline_batch_load,
                c_eff=c_eff,
                step_dr_rate=step_dr_rate,
                step_dr_cap=step_dr_cap,
                has_dr_events=has_dr_events,
                peak_tariff=peak_tariff,
                dt_hours=dt_hours,
                dt_mwh=dt_mwh,
            )
            if cand_net < old_net - _IMPROVEMENT_TOL:
                improved = True
                cur_batch_load, cur_total_load = _reconstruct_profiles(
                    dag, schedule, base_load_kw, horizon
                )
                cur_peak, peak_step_count = _recompute_peak()
            else:
                for g_id, s_old in saved_starts.items():
                    schedule[g_id] = s_old

        if not improved:
            break

    return schedule


def _compute_optimized_schedule(
    dag: _ParsedDAG,
    baseline_schedule: dict[str, int | None],
    baseline_batch_load: list[float],
    *,
    base_load_kw: list[float],
    p_site_max_kw: list[float] | None,
    electricity_price: list[float],
    grid_ef: list[float],
    carbon_price: float,
    peak_tariff: float,
    step_dr_rate: list[float],
    step_dr_cap: list[float | None],
    has_dr_events: bool,
    dt_hours: float,
    horizon: int,
) -> dict[str, int | None]:
    """Produce a guaranteed-feasible schedule never worse than ``baseline_schedule``."""
    if not dag.topo_order:
        return {}

    dt_mwh = dt_hours / _KWH_PER_MWH
    # Effective marginal cost per step: EUR/MWh (kg/kWh == tCO2/MWh)
    c_eff = [electricity_price[t] + carbon_price * grid_ef[t] for t in range(horizon)]
    ceff_prefix: list[float] = [0.0] * (horizon + 1)
    running = 0.0
    for t in range(horizon):
        running = math.fsum((running, c_eff[t]))
        ceff_prefix[t + 1] = running

    components = _find_weakly_connected_components(dag)

    # Candidate pool always starts with guaranteed-feasible baseline
    candidates: list[dict[str, int | None]] = [dict(baseline_schedule)]
    has_branching = any(not _is_serial_chain(dag, comp) for comp in components)
    tiebreak_modes = (False, True) if has_branching else (False,)
    for prefer_late in tiebreak_modes:
        cand = _construct_cost_guided_schedule(
            dag,
            components,
            c_eff=c_eff,
            ceff_prefix=ceff_prefix,
            base_load_kw=base_load_kw,
            baseline_batch_load=baseline_batch_load,
            p_site_max_kw=p_site_max_kw,
            step_dr_rate=step_dr_rate,
            step_dr_cap=step_dr_cap,
            has_dr_events=has_dr_events,
            peak_tariff=peak_tariff,
            dt_hours=dt_hours,
            dt_mwh=dt_mwh,
            prefer_late_tiebreak=prefer_late,
        )
        if cand is not None:
            violations, _, _ = _verify_schedule_internal(
                dag, cand, base_load_kw, p_site_max_kw, horizon
            )
            if not violations:
                candidates.append(cand)

    best_sched = candidates[0]
    best_cost = _fast_schedule_net_cost(
        dag,
        best_sched,
        base_load_kw=base_load_kw,
        baseline_batch_load=baseline_batch_load,
        c_eff=c_eff,
        step_dr_rate=step_dr_rate,
        step_dr_cap=step_dr_cap,
        has_dr_events=has_dr_events,
        peak_tariff=peak_tariff,
        dt_hours=dt_hours,
        dt_mwh=dt_mwh,
    )
    baseline_cost = best_cost

    for cand in candidates[1:]:
        cand_cost = _fast_schedule_net_cost(
            dag,
            cand,
            base_load_kw=base_load_kw,
            baseline_batch_load=baseline_batch_load,
            c_eff=c_eff,
            step_dr_rate=step_dr_rate,
            step_dr_cap=step_dr_cap,
            has_dr_events=has_dr_events,
            peak_tariff=peak_tariff,
            dt_hours=dt_hours,
            dt_mwh=dt_mwh,
        )
        if cand_cost < best_cost - _IMPROVEMENT_TOL:
            best_cost = cand_cost
            best_sched = cand

    refined = _refine_coordinate_descent(
        dag,
        components,
        best_sched,
        c_eff=c_eff,
        ceff_prefix=ceff_prefix,
        base_load_kw=base_load_kw,
        baseline_batch_load=baseline_batch_load,
        p_site_max_kw=p_site_max_kw,
        step_dr_rate=step_dr_rate,
        step_dr_cap=step_dr_cap,
        has_dr_events=has_dr_events,
        peak_tariff=peak_tariff,
        dt_hours=dt_hours,
        dt_mwh=dt_mwh,
    )

    refined_violations, _, _ = _verify_schedule_internal(
        dag, refined, base_load_kw, p_site_max_kw, horizon
    )
    if not refined_violations:
        refined_cost = _fast_schedule_net_cost(
            dag,
            refined,
            base_load_kw=base_load_kw,
            baseline_batch_load=baseline_batch_load,
            c_eff=c_eff,
            step_dr_rate=step_dr_rate,
            step_dr_cap=step_dr_cap,
            has_dr_events=has_dr_events,
            peak_tariff=peak_tariff,
            dt_hours=dt_hours,
            dt_mwh=dt_mwh,
        )
        if refined_cost <= best_cost + _ABS_TOL:
            best_sched = refined
            best_cost = refined_cost

    # Hard monotonicity & feasibility guard vs baseline
    if best_cost > baseline_cost + _cap_tol(baseline_cost):
        return dict(baseline_schedule)

    return best_sched


# ---------------------------------------------------------------------------
# Shared problem parsing for scheduler / evaluator
# ---------------------------------------------------------------------------
def _parse_scheduling_problem(
    params: dict[str, Any],
) -> tuple[
    int,
    float,
    _ParsedDAG,
    list[float],
    list[float] | None,
    list[float],
    list[float],
    float,
    float,
    list[_ParsedDREvent],
    list[int],
    list[float],
    list[float | None],
]:
    _require_dict(params, "params")
    horizon = _resolve_horizon(params)
    dt_hours = _require_finite_float(
        params.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        strictly_positive=True,
    )
    dag = _parse_jobs_and_dag(params.get("jobs"), horizon, dt_hours)

    base_load_kw = _parse_series_or_scalar(
        params.get("base_load_kw"),
        "base_load_kw",
        horizon,
        default=0.0,
        min_value=0.0,
    )
    raw_cap = params.get("p_site_max_kw")
    p_site_max_kw = (
        None
        if raw_cap is None
        else _parse_series_or_scalar(
            raw_cap,
            "p_site_max_kw",
            horizon,
            min_value=0.0,
        )
    )
    electricity_price = _parse_series_or_scalar(
        params.get("electricity_price_eur_per_mwh"),
        "electricity_price_eur_per_mwh",
        horizon,
    )
    grid_ef = _parse_series_or_scalar(
        params.get("grid_ef_kg_per_kwh"),
        "grid_ef_kg_per_kwh",
        horizon,
        default=0.0,
        min_value=0.0,
    )
    carbon_price = _require_finite_float(
        params.get("carbon_price_eur_per_tco2", _DEFAULT_CARBON_PRICE_EUR_PER_TCO2),
        "carbon_price_eur_per_tco2",
        min_value=0.0,
    )
    peak_tariff = _require_finite_float(
        params.get("peak_tariff_eur_per_kw", _DEFAULT_PEAK_TARIFF_EUR_PER_KW),
        "peak_tariff_eur_per_kw",
        min_value=0.0,
    )
    dr_events = _parse_dr_events(params.get("dr_events"), horizon)
    step_event_idx, step_dr_rate, step_dr_cap = _build_step_dr_map(dr_events, horizon)

    return (
        horizon,
        dt_hours,
        dag,
        base_load_kw,
        p_site_max_kw,
        electricity_price,
        grid_ef,
        carbon_price,
        peak_tariff,
        dr_events,
        step_event_idx,
        step_dr_rate,
        step_dr_cap,
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def validate_industrial_batch_schedule(params: dict[str, Any]) -> dict[str, Any]:
    """Validate industrial batch DAG, CPM bounds, and an optional proposed schedule.

    Args:
        params: Input dict containing:
            - ``jobs`` (list[dict]): Batch job specs with ``job_id`` (str),
              ``duration_steps`` (int >= 1), ``power_kw`` (float >= 0 or
              list[float] of length ``duration_steps``, in kW), ``release_step``
              (int >= 0), ``deadline_step`` (int <= horizon_steps, exclusive end),
              optional ``predecessors`` (list[str]), ``interruptible`` (bool),
              and ``shed_compensation_eur_per_mwh`` (float >= 0, EUR/MWh).
            - ``horizon_steps`` (int >= 1): Scheduling horizon length in steps
              (optional if inferable from ``base_load_kw`` or ``p_site_max_kw``).
            - ``dt_hours`` (float > 0, default 1.0): Step duration in hours (h).
            - ``base_load_kw`` (float | list[float], default 0.0): Non-shiftable
              site base load (kW).
            - ``p_site_max_kw`` (float | list[float] | None): Optional site power
              import cap (kW).
            - ``schedule`` (dict[str, int | None] | None): Optional proposed
              schedule mapping ``job_id`` to start step or ``None`` (shed).

    Returns:
        Dict with ``dag_valid``, ``topological_order``, ``critical_path_jobs``,
        ``cpm`` bounds per job, ``schedule_checked``, ``schedule_feasible``,
        ``violations``, and (when ``schedule`` is given) reconstructed
        ``batch_load_kw``, ``total_load_kw``, ``peak_demand_kw``,
        ``scheduled_job_count``, and ``shed_job_count``.

    Raises:
        ValueError: On malformed inputs, duplicate job IDs, self-loops, unknown
            predecessors, cyclic precedence graphs, or structurally impossible
            CPM windows (``earliest_start > latest_start``).
    """
    _require_dict(params, "params")
    horizon = _resolve_horizon(params)
    dt_hours = _require_finite_float(
        params.get("dt_hours", _DEFAULT_DT_HOURS),
        "dt_hours",
        strictly_positive=True,
    )
    dag = _parse_jobs_and_dag(params.get("jobs"), horizon, dt_hours)

    base_load_kw = _parse_series_or_scalar(
        params.get("base_load_kw"),
        "base_load_kw",
        horizon,
        default=0.0,
        min_value=0.0,
    )
    raw_cap = params.get("p_site_max_kw")
    p_site_max_kw = (
        None
        if raw_cap is None
        else _parse_series_or_scalar(
            raw_cap,
            "p_site_max_kw",
            horizon,
            min_value=0.0,
        )
    )

    cpm = {
        jid: {
            "earliest_start": dag.earliest_start[jid],
            "earliest_finish": dag.earliest_finish[jid],
            "latest_start": dag.latest_start[jid],
            "latest_finish": dag.latest_finish[jid],
            "slack_steps": dag.slack_steps[jid],
        }
        for jid in dag.job_order
    }

    result: dict[str, Any] = {
        "dag_valid": True,
        "horizon_steps": horizon,
        "dt_hours": dt_hours,
        "topological_order": list(dag.topo_order),
        "critical_path_jobs": list(dag.critical_path_jobs),
        "cpm": cpm,
        "schedule_checked": False,
        "schedule_feasible": None,
        "violations": [],
    }

    raw_schedule = params.get("schedule")
    if raw_schedule is not None:
        violations, batch_load_kw, total_load_kw = _verify_schedule_internal(
            dag, raw_schedule, base_load_kw, p_site_max_kw, horizon
        )
        scheduled_count = 0
        shed_count = 0
        for jid in dag.job_order:
            if jid in raw_schedule:
                if raw_schedule[jid] is None:
                    shed_count += 1
                else:
                    scheduled_count += 1
        result.update(
            {
                "schedule_checked": True,
                "schedule_feasible": len(violations) == 0,
                "violations": violations,
                "batch_load_kw": batch_load_kw,
                "total_load_kw": total_load_kw,
                "peak_demand_kw": max(total_load_kw) if total_load_kw else 0.0,
                "scheduled_job_count": scheduled_count,
                "shed_job_count": shed_count,
            }
        )

    return result


def schedule_industrial_batches(params: dict[str, Any]) -> dict[str, Any]:
    """Schedule industrial batch processes under ``baseline_asap`` or ``optimized`` mode.

    Args:
        params: Input dict containing:
            - ``jobs`` (list[dict]): Batch job specs (power in kW, steps, precedence).
            - ``electricity_price_eur_per_mwh`` (float | list[float]): Wholesale/tariff
              electricity price per step (EUR/MWh; negative prices allowed).
            - ``horizon_steps`` (int >= 1): Optional if inferable from series lengths.
            - ``dt_hours`` (float > 0, default 1.0): Time-step duration (h).
            - ``base_load_kw`` (float | list[float], default 0.0): Site base load (kW).
            - ``p_site_max_kw`` (float | list[float] | None): Site import cap (kW).
            - ``grid_ef_kg_per_kwh`` (float | list[float], default 0.0): Grid carbon
              emission intensity per step (kgCO2/kWh == tCO2/MWh).
            - ``carbon_price_eur_per_tco2`` (float >= 0, default 0.0): Carbon price
              (EUR/tCO2).
            - ``peak_tariff_eur_per_kw`` (float >= 0, default 0.0): Peak demand
              capacity tariff applied to max site load (EUR/kW).
            - ``dr_events`` (list[dict], default []): Optional GOPACS/OpenADR DR
              windows with ``start_step``, ``end_step``, ``incentive_eur_per_mwh``
              (EUR/MWh), and optional ``target_shed_kw`` (kW).
            - ``mode`` (str, default ``"optimized"``): Either ``"baseline_asap"``
              or ``"optimized"``.

    Returns:
        Dict with ``mode``, ``schedule``, ``job_results``, ``schedule_feasible``,
        ``violations``, load profiles (kW), energies (kWh), costs (EUR), CO2 (kg),
        DR event settlements, ``total_cost_eur``, and ``net_cost_eur``.

    Raises:
        ValueError: On invalid inputs, invalid ``mode``, cyclic/impossible DAG,
            or site power-cap infeasibility.
    """
    (
        horizon,
        dt_hours,
        dag,
        base_load_kw,
        p_site_max_kw,
        electricity_price,
        grid_ef,
        carbon_price,
        peak_tariff,
        dr_events,
        step_event_idx,
        step_dr_rate,
        step_dr_cap,
    ) = _parse_scheduling_problem(params)

    mode = params.get("mode", "optimized")
    if mode not in ("baseline_asap", "optimized"):
        raise ValueError(f"'mode' must be 'baseline_asap' or 'optimized', got {mode!r}")

    baseline_schedule = _compute_baseline_asap(
        dag, base_load_kw, p_site_max_kw, horizon
    )
    if mode == "baseline_asap":
        return _evaluate_schedule_kpis(
            mode="baseline_asap",
            dag=dag,
            schedule=baseline_schedule,
            base_load_kw=base_load_kw,
            p_site_max_kw=p_site_max_kw,
            electricity_price=electricity_price,
            grid_ef=grid_ef,
            carbon_price=carbon_price,
            peak_tariff=peak_tariff,
            dr_events=dr_events,
            step_event_idx=step_event_idx,
            step_dr_rate=step_dr_rate,
            step_dr_cap=step_dr_cap,
            baseline_batch_load_kw=None,
            dt_hours=dt_hours,
            horizon=horizon,
        )

    baseline_batch_load, _ = _reconstruct_profiles(
        dag, baseline_schedule, base_load_kw, horizon
    )
    opt_schedule = _compute_optimized_schedule(
        dag,
        baseline_schedule,
        baseline_batch_load,
        base_load_kw=base_load_kw,
        p_site_max_kw=p_site_max_kw,
        electricity_price=electricity_price,
        grid_ef=grid_ef,
        carbon_price=carbon_price,
        peak_tariff=peak_tariff,
        step_dr_rate=step_dr_rate,
        step_dr_cap=step_dr_cap,
        has_dr_events=bool(dr_events),
        dt_hours=dt_hours,
        horizon=horizon,
    )
    return _evaluate_schedule_kpis(
        mode="optimized",
        dag=dag,
        schedule=opt_schedule,
        base_load_kw=base_load_kw,
        p_site_max_kw=p_site_max_kw,
        electricity_price=electricity_price,
        grid_ef=grid_ef,
        carbon_price=carbon_price,
        peak_tariff=peak_tariff,
        dr_events=dr_events,
        step_event_idx=step_event_idx,
        step_dr_rate=step_dr_rate,
        step_dr_cap=step_dr_cap,
        baseline_batch_load_kw=baseline_batch_load,
        dt_hours=dt_hours,
        horizon=horizon,
    )


def evaluate_industrial_dr(params: dict[str, Any]) -> dict[str, Any]:
    """Evaluate industrial batch load-shifting & DR value vs ``baseline_asap``.

    Runs both ``baseline_asap`` and ``optimized`` schedulers on the same validated
    problem and returns exact baseline-delta KPIs with energy and cost
    reconciliation flags.

    Args:
        params: Same input dict accepted by ``schedule_industrial_batches``
            (``mode`` is ignored if passed).

    Returns:
        Dict containing ``baseline``, ``optimized``, ``schedule_feasible``,
        ``energy_cost_savings_eur``, ``carbon_cost_savings_eur``,
        ``co2_reduction_kg``, ``peak_demand_reduction_kw``,
        ``peak_tariff_savings_eur``, ``dr_incentive_eur``,
        ``shed_compensation_eur``, ``net_dr_value_eur``, ``total_value_eur``,
        ``baseline_total_cost_eur``, ``optimized_total_cost_eur``,
        ``optimized_gross_cost_eur``, ``baseline_batch_energy_kwh``,
        ``optimized_batch_energy_kwh``, ``shed_batch_energy_kwh``,
        ``energy_reconciled``, ``cost_reconciled``, ``shifted_job_count``,
        ``shed_job_count``, and ``dr_event_results``.
    """
    (
        horizon,
        dt_hours,
        dag,
        base_load_kw,
        p_site_max_kw,
        electricity_price,
        grid_ef,
        carbon_price,
        peak_tariff,
        dr_events,
        step_event_idx,
        step_dr_rate,
        step_dr_cap,
    ) = _parse_scheduling_problem(params)

    baseline_schedule = _compute_baseline_asap(
        dag, base_load_kw, p_site_max_kw, horizon
    )
    baseline = _evaluate_schedule_kpis(
        mode="baseline_asap",
        dag=dag,
        schedule=baseline_schedule,
        base_load_kw=base_load_kw,
        p_site_max_kw=p_site_max_kw,
        electricity_price=electricity_price,
        grid_ef=grid_ef,
        carbon_price=carbon_price,
        peak_tariff=peak_tariff,
        dr_events=dr_events,
        step_event_idx=step_event_idx,
        step_dr_rate=step_dr_rate,
        step_dr_cap=step_dr_cap,
        baseline_batch_load_kw=None,
        dt_hours=dt_hours,
        horizon=horizon,
    )

    baseline_batch_load: list[float] = baseline["batch_load_kw"]
    opt_schedule = _compute_optimized_schedule(
        dag,
        baseline_schedule,
        baseline_batch_load,
        base_load_kw=base_load_kw,
        p_site_max_kw=p_site_max_kw,
        electricity_price=electricity_price,
        grid_ef=grid_ef,
        carbon_price=carbon_price,
        peak_tariff=peak_tariff,
        step_dr_rate=step_dr_rate,
        step_dr_cap=step_dr_cap,
        has_dr_events=bool(dr_events),
        dt_hours=dt_hours,
        horizon=horizon,
    )
    optimized = _evaluate_schedule_kpis(
        mode="optimized",
        dag=dag,
        schedule=opt_schedule,
        base_load_kw=base_load_kw,
        p_site_max_kw=p_site_max_kw,
        electricity_price=electricity_price,
        grid_ef=grid_ef,
        carbon_price=carbon_price,
        peak_tariff=peak_tariff,
        dr_events=dr_events,
        step_event_idx=step_event_idx,
        step_dr_rate=step_dr_rate,
        step_dr_cap=step_dr_cap,
        baseline_batch_load_kw=baseline_batch_load,
        dt_hours=dt_hours,
        horizon=horizon,
    )

    energy_cost_savings_eur = baseline["energy_cost_eur"] - optimized["energy_cost_eur"]
    carbon_cost_savings_eur = baseline["carbon_cost_eur"] - optimized["carbon_cost_eur"]
    co2_reduction_kg = baseline["co2_kg"] - optimized["co2_kg"]
    peak_demand_reduction_kw = baseline["peak_demand_kw"] - optimized["peak_demand_kw"]
    peak_tariff_savings_eur = (
        baseline["peak_tariff_cost_eur"] - optimized["peak_tariff_cost_eur"]
    )
    dr_incentive_eur: float = optimized["dr_incentive_eur"]
    shed_compensation_eur: float = optimized["shed_compensation_eur"]

    baseline_total_cost_eur: float = baseline["net_cost_eur"]
    optimized_total_cost_eur: float = optimized["net_cost_eur"]
    optimized_gross_cost_eur: float = optimized["total_cost_eur"]
    net_dr_value_eur = baseline_total_cost_eur - optimized_total_cost_eur

    # Exact energy reconciliation
    baseline_batch_kwh: float = baseline["batch_energy_kwh"]
    optimized_batch_kwh: float = optimized["batch_energy_kwh"]
    shed_batch_kwh: float = optimized["shed_energy_kwh"]
    energy_scale = max(1.0, abs(baseline_batch_kwh), abs(optimized_batch_kwh))
    energy_reconciled = _is_close(
        baseline_batch_kwh,
        math.fsum((optimized_batch_kwh, shed_batch_kwh)),
        scale=energy_scale,
    )

    # Exact cost reconciliation
    recomposed_net_value = math.fsum(
        (
            energy_cost_savings_eur,
            carbon_cost_savings_eur,
            peak_tariff_savings_eur,
            dr_incentive_eur,
            -shed_compensation_eur,
        )
    )
    cost_scale = max(
        1.0,
        abs(baseline_total_cost_eur),
        abs(optimized_total_cost_eur),
        abs(net_dr_value_eur),
    )
    cost_reconciled = _is_close(
        net_dr_value_eur, recomposed_net_value, scale=cost_scale
    )

    shifted_job_count = 0
    for jid in dag.job_order:
        opt_s = optimized["schedule"][jid]
        base_s = baseline["schedule"][jid]
        if opt_s is not None and opt_s != base_s:
            shifted_job_count += 1

    return {
        "baseline": baseline,
        "optimized": optimized,
        "schedule_feasible": bool(
            baseline["schedule_feasible"] and optimized["schedule_feasible"]
        ),
        "energy_cost_savings_eur": energy_cost_savings_eur,
        "carbon_cost_savings_eur": carbon_cost_savings_eur,
        "co2_reduction_kg": co2_reduction_kg,
        "peak_demand_reduction_kw": peak_demand_reduction_kw,
        "peak_tariff_savings_eur": peak_tariff_savings_eur,
        "dr_incentive_eur": dr_incentive_eur,
        "shed_compensation_eur": shed_compensation_eur,
        "net_dr_value_eur": net_dr_value_eur,
        "total_value_eur": net_dr_value_eur,
        "baseline_total_cost_eur": baseline_total_cost_eur,
        "optimized_total_cost_eur": optimized_total_cost_eur,
        "optimized_gross_cost_eur": optimized_gross_cost_eur,
        "baseline_batch_energy_kwh": baseline_batch_kwh,
        "optimized_batch_energy_kwh": optimized_batch_kwh,
        "shed_batch_energy_kwh": shed_batch_kwh,
        "energy_reconciled": energy_reconciled,
        "cost_reconciled": cost_reconciled,
        "shifted_job_count": shifted_job_count,
        "shed_job_count": optimized["shed_job_count"],
        "dr_event_results": optimized["dr_event_results"],
    }
