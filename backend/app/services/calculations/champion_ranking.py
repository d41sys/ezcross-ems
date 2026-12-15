"""Pure calculation helper for Forecast Champion/Challenger ranking and promotion."""

from __future__ import annotations

import math
from typing import Any

SUPPORTED_METRICS: tuple[str, ...] = (
    "smape",
    "mae",
    "rmse",
    "pinball",
    "crps",
    "r2",
)
HIGHER_IS_BETTER_METRICS: frozenset[str] = frozenset({"r2"})

_ZERO_EPS = 1e-12
_THRESHOLD_EPS = 1e-9


def is_higher_better(metric: str) -> bool:
    """Return True when a higher metric value indicates better forecast quality."""
    return metric in HIGHER_IS_BETTER_METRICS


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    val = float(value)
    return val if math.isfinite(val) else None


def compute_improvement_pct(
    candidate_value: float,
    champion_value: float,
    *,
    higher_is_better: bool,
) -> float:
    """Compute signed percentage improvement of ``candidate_value`` over ``champion_value``.

    Positive values always mean the candidate is better than the champion, regardless
    of whether the metric is lower-is-better (e.g., ``smape``, ``mae``, ``rmse``) or
    higher-is-better (``r2``).
    """
    if higher_is_better:
        diff = candidate_value - champion_value
    else:
        diff = champion_value - candidate_value

    denom = abs(champion_value)
    if denom <= _ZERO_EPS:
        if abs(diff) <= _ZERO_EPS:
            return 0.0
        return 100.0 if diff > 0.0 else -100.0
    return (diff / denom) * 100.0


def _is_strictly_better(
    candidate_value: float,
    champion_value: float,
    *,
    higher_is_better: bool,
) -> bool:
    if higher_is_better:
        return candidate_value > champion_value + _ZERO_EPS
    return candidate_value < champion_value - _ZERO_EPS


def _normalize_metrics(raw: Any) -> dict[str, float | None]:
    source = raw if isinstance(raw, dict) else {}
    normalized: dict[str, float | None] = {}
    for metric in SUPPORTED_METRICS:
        normalized[metric] = _finite_float(source.get(metric))
    return normalized


def _matches_champion(
    candidate_exp_id: int,
    candidate_algo: str,
    current_champion: dict[str, Any] | None,
) -> bool:
    if not isinstance(current_champion, dict):
        return False
    champ_algo = current_champion.get("algorithm")
    if not isinstance(champ_algo, str) or not champ_algo.strip():
        return False
    champ_exp_id = current_champion.get("experiment_id")
    if champ_exp_id is not None:
        return candidate_exp_id == int(champ_exp_id) and candidate_algo == champ_algo
    return candidate_algo == champ_algo


def rank_forecast_candidates(payload: dict[str, Any]) -> dict[str, Any]:
    """Rank completed forecast candidates and recommend champion promotion.

    Pure dict-in / dict-out calculation with no database or framework dependencies.

    Expected ``payload`` keys:
    - ``candidates``: list of ``{experiment_id, algorithm, metrics, completed_at}``
    - ``primary_metric``: one of ``smape | mae | rmse | pinball | crps | r2`` (default ``smape``)
    - ``current_champion``: optional ``{experiment_id, algorithm, metric_value}``
    - ``min_improvement_pct``: float >= 0.0 (default ``2.0``)
    """
    primary_metric = str(payload.get("primary_metric") or "smape").strip().lower()
    if primary_metric not in SUPPORTED_METRICS:
        raise ValueError(
            f"Unsupported primary_metric {primary_metric!r}; "
            f"allowed: {', '.join(SUPPORTED_METRICS)}"
        )

    raw_threshold = payload.get("min_improvement_pct", 2.0)
    min_improvement_pct = _finite_float(raw_threshold)
    if min_improvement_pct is None or min_improvement_pct < 0.0:
        raise ValueError("min_improvement_pct must be a finite number >= 0")

    higher_is_better = is_higher_better(primary_metric)
    current_champion = payload.get("current_champion")
    if not isinstance(current_champion, dict):
        current_champion = None

    champ_metric_value = (
        _finite_float(current_champion.get("metric_value"))
        if current_champion is not None
        else None
    )
    champ_algorithm = (
        str(current_champion.get("algorithm")).strip()
        if current_champion is not None and current_champion.get("algorithm")
        else None
    )
    has_active_champion = champ_algorithm is not None and champ_metric_value is not None

    raw_candidates = payload.get("candidates")
    candidates_list = raw_candidates if isinstance(raw_candidates, list) else []

    eligible: list[dict[str, Any]] = []
    skipped_count = 0

    for item in candidates_list:
        if not isinstance(item, dict):
            skipped_count += 1
            continue
        raw_exp_id = item.get("experiment_id")
        raw_algo = item.get("algorithm")
        if (
            isinstance(raw_exp_id, bool)
            or not isinstance(raw_exp_id, int)
            or not isinstance(raw_algo, str)
            or not raw_algo.strip()
        ):
            skipped_count += 1
            continue

        metrics = _normalize_metrics(item.get("metrics"))
        primary_val = metrics.get(primary_metric)
        if primary_val is None:
            skipped_count += 1
            continue

        algo = raw_algo.strip()
        is_champ = _matches_champion(raw_exp_id, algo, current_champion)
        completed_at = item.get("completed_at")
        experiment_name = item.get("experiment_name")

        eligible.append(
            {
                "experiment_id": raw_exp_id,
                "experiment_name": str(experiment_name)
                if isinstance(experiment_name, str)
                else None,
                "algorithm": algo,
                "primary_metric": primary_metric,
                "primary_metric_value": primary_val,
                "metrics": metrics,
                "completed_at": completed_at,
                "is_champion": is_champ,
            }
        )

    # Deterministic ordering: best primary metric first; on exact ties keep the
    # incumbent champion ahead to avoid churn, then sort by algorithm name and experiment_id.
    eligible.sort(
        key=lambda row: (
            -row["primary_metric_value"]
            if higher_is_better
            else row["primary_metric_value"],
            0 if row["is_champion"] else 1,
            row["algorithm"].lower(),
            row["experiment_id"],
        )
    )

    ranked: list[dict[str, Any]] = []
    for idx, row in enumerate(eligible, start=1):
        val = float(row["primary_metric_value"])
        is_champ = bool(row["is_champion"])

        if has_active_champion and champ_metric_value is not None:
            delta = round(val - champ_metric_value, 6)
            imp_pct_raw = compute_improvement_pct(
                val, champ_metric_value, higher_is_better=higher_is_better
            )
            imp_pct: float | None = round(imp_pct_raw, 4)
            strictly_better = _is_strictly_better(
                val, champ_metric_value, higher_is_better=higher_is_better
            )
            beats = (
                (not is_champ)
                and strictly_better
                and (imp_pct_raw >= min_improvement_pct - _THRESHOLD_EPS)
            )
        else:
            delta = None
            imp_pct = None
            beats = idx == 1

        ranked.append(
            {
                "rank": idx,
                "experiment_id": row["experiment_id"],
                "experiment_name": row["experiment_name"],
                "algorithm": row["algorithm"],
                "primary_metric": primary_metric,
                "primary_metric_value": round(val, 6),
                "metrics": row["metrics"],
                "delta_vs_champion": delta,
                "improvement_pct_vs_champion": imp_pct,
                "beats_threshold": beats,
                "is_champion": is_champ,
                "role": "champion" if is_champ else "challenger",
                "completed_at": row["completed_at"],
            }
        )

    if not ranked:
        return {
            "primary_metric": primary_metric,
            "higher_is_better": higher_is_better,
            "min_improvement_pct": min_improvement_pct,
            "ranked": [],
            "should_promote": False,
            "winner": None,
            "reason": (
                f"No completed candidate runs with metric '{primary_metric}' available."
            ),
            "skipped_count": skipped_count,
        }

    top = ranked[0]
    if not has_active_champion:
        should_promote = True
        winner = top
        reason = (
            f"Bootstrapped initial champion '{top['algorithm']}' with "
            f"{primary_metric}={top['primary_metric_value']:.4f}."
        )
    elif top["is_champion"]:
        should_promote = False
        winner = top
        reason = (
            f"Current champion '{top['algorithm']}' remains rank #1 "
            f"({primary_metric}={top['primary_metric_value']:.4f})."
        )
    elif top["beats_threshold"]:
        should_promote = True
        winner = top
        reason = (
            f"Challenger '{top['algorithm']}' beat champion '{champ_algorithm}' by "
            f"{top['improvement_pct_vs_champion']:.2f}% on {primary_metric} "
            f"(threshold {min_improvement_pct:.2f}%)."
        )
    else:
        should_promote = False
        winner = top
        imp_display = (
            f"{top['improvement_pct_vs_champion']:.2f}%"
            if top["improvement_pct_vs_champion"] is not None
            else "0.00%"
        )
        reason = (
            f"Top challenger '{top['algorithm']}' achieved {imp_display} improvement "
            f"on {primary_metric}, below required {min_improvement_pct:.2f}% threshold."
        )

    return {
        "primary_metric": primary_metric,
        "higher_is_better": higher_is_better,
        "min_improvement_pct": min_improvement_pct,
        "ranked": ranked,
        "should_promote": should_promote,
        "winner": winner,
        "reason": reason,
        "skipped_count": skipped_count,
    }
