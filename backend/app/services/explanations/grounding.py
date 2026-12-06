"""Evidence citation, numeric grounding, and causal-wording validation."""

from __future__ import annotations

import copy
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from numbers import Real
from typing import Any

from app.services.explanations.contracts import (
    require_finite_float,
    sanitize_json_value,
)

VALID_EPISTEMIC_LABELS = frozenset({"model_behaviour", "optimisation", "causal"})
CAUSAL_WORDS = frozenset({"caused", "causes", "causing", "because of", "due to"})
COUNTERFACTUAL_WORDS = frozenset({"would", "could", "if", "were"})

_NON_FINITE_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])[+-]?(?:nan|inf|infinity)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")
_CAUSAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (word, re.compile(rf"\b{re.escape(word)}\b")) for word in sorted(CAUSAL_WORDS)
)

_DEFAULT_REL_TOL = 1e-6
_DEFAULT_ABS_TOL = 1e-9


@dataclass(frozen=True)
class EvidenceCitation:
    block_id: str
    feature: str | None = None
    metric: str | None = None
    value: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.block_id, str) or not self.block_id.strip():
            raise ValueError("block_id must be a non-empty string.")
        object.__setattr__(self, "block_id", self.block_id.strip())

        if self.feature is not None:
            if not isinstance(self.feature, str) or not self.feature.strip():
                raise ValueError("feature must be a non-empty string when provided.")
            object.__setattr__(self, "feature", self.feature.strip())

        if self.metric is not None:
            if not isinstance(self.metric, str) or not self.metric.strip():
                raise ValueError("metric must be a non-empty string when provided.")
            object.__setattr__(self, "metric", self.metric.strip())

        if self.value is not None:
            numeric = require_finite_float(self.value, field_name="value")
            object.__setattr__(self, "value", numeric)


@dataclass(frozen=True)
class Claim:
    text: str
    citations: tuple[dict[str, Any] | EvidenceCitation, ...]
    epistemic_label: str  # "model_behaviour" | "optimisation" | "causal"

    def __post_init__(self) -> None:
        if isinstance(self.citations, (tuple, list)):
            copied: list[Any] = []
            for item in self.citations:
                if isinstance(item, dict):
                    try:
                        copied.append(copy.deepcopy(item))
                    except RecursionError:
                        copied.append(item)
                else:
                    copied.append(item)
            object.__setattr__(self, "citations", tuple(copied))


def verify_numeric_claim(
    claimed_value: Any,
    evidence_value: Any,
    *,
    rel_tol: Any = _DEFAULT_REL_TOL,
    abs_tol: Any = _DEFAULT_ABS_TOL,
) -> tuple[bool, str | None]:
    """Verify a claimed number matches an evidence value within finite tolerances.

    Rejects booleans, NaN, ±Inf, overflowing integers, negative tolerances,
    and relative tolerances >= 1.0 (which would allow zero to match any value).
    """
    try:
        claimed = require_finite_float(claimed_value, field_name="claimed_value")
    except (TypeError, ValueError) as exc:
        return False, str(exc)

    try:
        evidence = require_finite_float(evidence_value, field_name="evidence_value")
    except (TypeError, ValueError) as exc:
        return False, str(exc)

    try:
        rt = require_finite_float(rel_tol, field_name="rel_tol")
    except (TypeError, ValueError) as exc:
        return False, str(exc)
    if rt < 0.0 or rt >= 1.0:
        return False, f"rel_tol must be in [0.0, 1.0), got {rt!r}."

    try:
        at = require_finite_float(abs_tol, field_name="abs_tol")
    except (TypeError, ValueError) as exc:
        return False, str(exc)
    if at < 0.0:
        return False, f"abs_tol must be non-negative, got {at!r}."

    if not math.isclose(claimed, evidence, rel_tol=rt, abs_tol=at):
        return (
            False,
            f"Claimed value {claimed} does not match evidence value {evidence} "
            f"(rel_tol={rt}, abs_tol={at}).",
        )
    return True, None


def _extract_block_feature_names(block: Mapping[str, Any]) -> set[str] | None:
    """Return declared feature names if the block carries a features list, else None."""
    payload = block.get("inline_payload")
    if not isinstance(payload, Mapping):
        return None
    raw_features = payload.get("features")
    if not isinstance(raw_features, (list, tuple)):
        return None
    names: set[str] = set()
    for item in raw_features:
        if isinstance(item, str) and item.strip():
            names.add(item.strip())
        elif isinstance(item, Mapping):
            name = item.get("feature")
            if isinstance(name, str) and name.strip():
                names.add(name.strip())
    return names


def _lookup_block_metric(block: Mapping[str, Any], metric: str) -> tuple[bool, Any]:
    """Look up a metric key across standard evidence block containers."""
    payload = block.get("inline_payload")
    if isinstance(payload, Mapping):
        summary = payload.get("summary")
        if isinstance(summary, Mapping) and metric in summary:
            return True, summary[metric]
        baseline = payload.get("baseline")
        if isinstance(baseline, Mapping) and metric in baseline:
            return True, baseline[metric]
        if metric in payload:
            return True, payload[metric]

    quality = block.get("quality")
    if isinstance(quality, Mapping) and metric in quality:
        return True, quality[metric]

    if metric in block:
        return True, block[metric]

    return False, None


def _collect_finite_numbers(
    obj: Any, *, _depth: int = 0, _seen: set[int] | None = None
) -> list[float]:
    """Collect all finite non-boolean numeric values from a validated evidence tree."""
    if _depth > 64 or obj is None or isinstance(obj, (bool, str)):
        return []
    if isinstance(obj, (int, float, Real)):
        try:
            val = require_finite_float(obj)
            return [val]
        except (TypeError, ValueError):
            return []

    seen = _seen if _seen is not None else set()
    if isinstance(obj, Mapping):
        obj_id = id(obj)
        if obj_id in seen:
            return []
        seen.add(obj_id)
        try:
            nums: list[float] = []
            for v in obj.values():
                nums.extend(_collect_finite_numbers(v, _depth=_depth + 1, _seen=seen))
            return nums
        finally:
            seen.remove(obj_id)

    if isinstance(obj, (list, tuple)):
        obj_id = id(obj)
        if obj_id in seen:
            return []
        seen.add(obj_id)
        try:
            nums = []
            for v in obj:
                nums.extend(_collect_finite_numbers(v, _depth=_depth + 1, _seen=seen))
            return nums
        finally:
            seen.remove(obj_id)

    return []


def validate_claim(
    claim: Claim,
    available_blocks: Mapping[str, Mapping[str, Any]],
) -> tuple[bool, str | None]:
    """Validate a claim against evidence blocks.

    Returns (is_valid, error_message). Never mutates ``claim`` or ``available_blocks``.
    """
    if not isinstance(claim, Claim):
        return False, "Claim must be a Claim instance."

    if not isinstance(available_blocks, Mapping):
        return False, "available_blocks must be a mapping."

    if not isinstance(claim.text, str) or not claim.text.strip():
        return False, "Claim text must be a non-empty string."

    if _NON_FINITE_TOKEN_RE.search(claim.text):
        return False, "Claim text contains non-finite numeric token (NaN/Inf)."

    if (
        not isinstance(claim.epistemic_label, str)
        or claim.epistemic_label not in VALID_EPISTEMIC_LABELS
    ):
        allowed = ", ".join(sorted(VALID_EPISTEMIC_LABELS))
        return (
            False,
            f"Invalid epistemic_label {claim.epistemic_label!r}; expected one of: {allowed}.",
        )

    if not isinstance(claim.citations, (tuple, list)) or len(claim.citations) == 0:
        return False, "Claim must include at least one evidence citation."

    # Validate each citation against available evidence blocks
    for idx, cite in enumerate(claim.citations):
        if isinstance(cite, Mapping):
            try:
                sanitize_json_value(cite, field_name=f"citation[{idx}]")
            except (TypeError, ValueError) as exc:
                return False, f"Citation[{idx}] is invalid: {exc}"
            raw_block_id = cite.get("block_id")
            feature = cite.get("feature")
            metric = cite.get("metric")
            has_value = "value" in cite and cite.get("value") is not None
            claimed_value = cite.get("value")
            rel_tol = cite.get("rel_tol", _DEFAULT_REL_TOL)
            abs_tol = cite.get("abs_tol", _DEFAULT_ABS_TOL)
            if "value" in cite and cite.get("value") is None:
                return False, f"Citation[{idx}] has null numeric value."
        elif isinstance(cite, EvidenceCitation):
            raw_block_id = cite.block_id
            feature = cite.feature
            metric = cite.metric
            has_value = cite.value is not None
            claimed_value = cite.value
            rel_tol = _DEFAULT_REL_TOL
            abs_tol = _DEFAULT_ABS_TOL
        else:
            return (
                False,
                f"Citation[{idx}] must be a dict or EvidenceCitation, "
                f"got {type(cite).__name__}.",
            )

        if (
            not isinstance(raw_block_id, str)
            or not raw_block_id.strip()
            or raw_block_id != raw_block_id.strip()
        ):
            return False, f"Citation[{idx}] has invalid block_id: {raw_block_id!r}."

        if raw_block_id not in available_blocks:
            return False, f"Citation references unknown block: {raw_block_id}"

        block = available_blocks[raw_block_id]
        if not isinstance(block, Mapping):
            return (
                False,
                f"Evidence block '{raw_block_id}' is malformed (expected mapping).",
            )

        try:
            sanitize_json_value(block, field_name=f"block[{raw_block_id}]")
        except (TypeError, ValueError) as exc:
            return False, f"Evidence block '{raw_block_id}' is invalid: {exc}"

        # Causal claims cannot cite blocks explicitly marked non-causal
        if claim.epistemic_label == "causal":
            quality = block.get("quality")
            if isinstance(quality, Mapping) and quality.get("causal") is False:
                return (
                    False,
                    f"Causal claim cannot cite non-causal evidence block: {raw_block_id}",
                )

        # Validate cited feature when provided
        if feature is not None:
            if not isinstance(feature, str) or not feature.strip():
                return False, f"Citation[{idx}] has invalid feature: {feature!r}."
            declared_features = _extract_block_feature_names(block)
            if (
                declared_features is not None
                and feature.strip() not in declared_features
            ):
                return (
                    False,
                    f"Citation references unknown feature '{feature.strip()}' "
                    f"in block '{raw_block_id}'.",
                )

        # Validate cited metric / numeric grounding when provided
        if metric is not None:
            if not isinstance(metric, str) or not metric.strip():
                return False, f"Citation[{idx}] has invalid metric: {metric!r}."
            found, evidence_val = _lookup_block_metric(block, metric.strip())
            if not found:
                return (
                    False,
                    f"Citation references unknown metric '{metric.strip()}' "
                    f"in block '{raw_block_id}'.",
                )
            if has_value:
                ok, num_err = verify_numeric_claim(
                    claimed_value,
                    evidence_val,
                    rel_tol=rel_tol,
                    abs_tol=abs_tol,
                )
                if not ok:
                    return (
                        False,
                        f"Numeric grounding failed for '{metric.strip()}': {num_err}",
                    )
        elif has_value:
            # Verify tolerance and claimed value first
            try:
                require_finite_float(claimed_value, field_name="claimed_value")
                rt = require_finite_float(rel_tol, field_name="rel_tol")
                at = require_finite_float(abs_tol, field_name="abs_tol")
            except (TypeError, ValueError) as exc:
                return False, f"Numeric grounding failed: {exc}"
            if rt < 0.0 or rt >= 1.0:
                return (
                    False,
                    f"Numeric grounding failed: rel_tol must be in [0.0, 1.0), got {rt!r}.",
                )
            if at < 0.0:
                return (
                    False,
                    f"Numeric grounding failed: abs_tol must be non-negative, got {at!r}.",
                )

            evidence_numbers = _collect_finite_numbers(block)
            if not evidence_numbers:
                return (
                    False,
                    f"Block '{raw_block_id}' has no numeric evidence to ground "
                    f"value {claimed_value}.",
                )
            if not any(
                verify_numeric_claim(claimed_value, ev_num, rel_tol=rt, abs_tol=at)[0]
                for ev_num in evidence_numbers
            ):
                return (
                    False,
                    f"Claimed value {claimed_value} not grounded in block '{raw_block_id}'.",
                )

    # Reject causal language when label is model_behaviour (deterministic & whitespace-safe)
    if claim.epistemic_label == "model_behaviour":
        normalized_text = _WHITESPACE_RE.sub(" ", claim.text.lower()).strip()
        for word, pattern in _CAUSAL_PATTERNS:
            if pattern.search(normalized_text):
                return False, (
                    f"Causal language '{word}' not allowed for model_behaviour label. "
                    f"Use 'associated with' or 'contributes to' instead."
                )

    return True, None
