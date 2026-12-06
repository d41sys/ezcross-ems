"""Provider capability and evidence-block contracts."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from numbers import Integral, Real
from typing import Any

_MAX_JSON_DEPTH = 64


def normalize_zero(value: float) -> float:
    """Collapse IEEE-754 negative zero ``-0.0`` to canonical ``0.0``."""
    return 0.0 if value == 0.0 else value


def require_finite_float(value: Any, *, field_name: str = "value") -> float:
    """Validate that ``value`` is a real, non-boolean, finite number."""
    if isinstance(value, bool):
        raise TypeError(f"{field_name} must be a finite number, not bool.")
    if not isinstance(value, (int, float, Real)):
        raise TypeError(
            f"{field_name} must be a finite number, got {type(value).__name__}."
        )
    try:
        numeric = float(value)
    except (OverflowError, ValueError, TypeError) as exc:
        raise ValueError(
            f"{field_name} cannot be represented as a finite float."
        ) from exc
    if not math.isfinite(numeric):
        raise ValueError(f"{field_name} must be finite, got {numeric!r}.")
    return normalize_zero(numeric)


def _require_non_empty_str(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{field_name} must be a str, got {type(value).__name__}.")
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must be a non-empty string.")
    return stripped


def _normalize_string_set(value: Any, *, field_name: str) -> frozenset[str]:
    if isinstance(value, (str, bytes, bytearray, Mapping)) or not isinstance(
        value, (frozenset, set)
    ):
        raise TypeError(
            f"{field_name} must be a set or frozenset of strings, "
            f"got {type(value).__name__}."
        )
    normalized: set[str] = set()
    for item in value:
        normalized.add(_require_non_empty_str(item, field_name=f"{field_name} item"))
    return frozenset(normalized)


def sanitize_json_value(
    value: Any,
    *,
    field_name: str = "payload",
    max_depth: int = _MAX_JSON_DEPTH,
    _depth: int = 0,
    _seen: set[int] | None = None,
) -> Any:
    """Deep-copy and validate a strict-JSON-safe value (no NaN, ±Inf, or cycles)."""
    if _depth > max_depth:
        raise ValueError(f"{field_name} exceeds maximum nesting depth ({max_depth}).")

    if value is None or isinstance(value, bool):
        return value

    if isinstance(value, str):
        return value

    if isinstance(value, (int, Integral)):
        as_int = int(value)
        try:
            as_float = float(as_int)
        except OverflowError as exc:
            raise ValueError(
                f"{field_name} contains an integer too large for IEEE-754 float."
            ) from exc
        if not math.isfinite(as_float):
            raise ValueError(f"{field_name} contains a non-finite numeric value.")
        return as_int

    if isinstance(value, (float, Real)):
        return require_finite_float(value, field_name=field_name)

    seen = _seen if _seen is not None else set()

    if isinstance(value, Mapping):
        obj_id = id(value)
        if obj_id in seen:
            raise ValueError(f"{field_name} contains a circular reference.")
        seen.add(obj_id)
        try:
            sanitized_dict: dict[str, Any] = {}
            for key, item in value.items():
                if not isinstance(key, str):
                    raise TypeError(
                        f"{field_name} keys must be str, got {type(key).__name__}."
                    )
                sanitized_dict[key] = sanitize_json_value(
                    item,
                    field_name=f"{field_name}.{key}",
                    max_depth=max_depth,
                    _depth=_depth + 1,
                    _seen=seen,
                )
            return sanitized_dict
        finally:
            seen.remove(obj_id)

    if isinstance(value, (list, tuple)):
        obj_id = id(value)
        if obj_id in seen:
            raise ValueError(f"{field_name} contains a circular reference.")
        seen.add(obj_id)
        try:
            return [
                sanitize_json_value(
                    item,
                    field_name=f"{field_name}[{idx}]",
                    max_depth=max_depth,
                    _depth=_depth + 1,
                    _seen=seen,
                )
                for idx, item in enumerate(value)
            ]
        finally:
            seen.remove(obj_id)

    raise TypeError(
        f"{field_name} contains non-JSON-serializable type {type(value).__name__}."
    )


def _sanitize_optional_mapping(value: Any, *, field_name: str) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise TypeError(
            f"{field_name} must be a dict or None, got {type(value).__name__}."
        )
    sanitized = sanitize_json_value(value, field_name=field_name)
    assert isinstance(sanitized, dict)
    return sanitized


@dataclass(frozen=True)
class ProviderCapability:
    workload: str  # forecasting, optimisation, learned_control
    required_evidence: frozenset[str]
    optional_evidence: frozenset[str] = frozenset()
    required_diagnostics: frozenset[str] = frozenset()
    adapter_check: str | None = None  # e.g. "maskable_inputs"

    def __post_init__(self) -> None:
        workload = _require_non_empty_str(self.workload, field_name="workload")
        required = _normalize_string_set(
            self.required_evidence, field_name="required_evidence"
        )
        optional = _normalize_string_set(
            self.optional_evidence, field_name="optional_evidence"
        )
        diagnostics = _normalize_string_set(
            self.required_diagnostics, field_name="required_diagnostics"
        )
        overlap = required & optional
        if overlap:
            names = ", ".join(sorted(overlap))
            raise ValueError(
                f"Evidence kinds cannot be both required and optional: {names}."
            )
        adapter_check: str | None = None
        if self.adapter_check is not None:
            adapter_check = _require_non_empty_str(
                self.adapter_check, field_name="adapter_check"
            )

        object.__setattr__(self, "workload", workload)
        object.__setattr__(self, "required_evidence", required)
        object.__setattr__(self, "optional_evidence", optional)
        object.__setattr__(self, "required_diagnostics", diagnostics)
        object.__setattr__(self, "adapter_check", adapter_check)


@dataclass(frozen=True)
class EvidenceBlock:
    block_id: str
    kind: str
    method: str
    method_version: str
    target: str
    units: str
    scope: str
    inline_payload: dict[str, Any] | None = None
    payload_ref: dict[str, Any] | None = None
    quality: dict[str, Any] | None = None
    provenance: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        block_id = _require_non_empty_str(self.block_id, field_name="block_id")
        kind = _require_non_empty_str(self.kind, field_name="kind")
        method = _require_non_empty_str(self.method, field_name="method")
        method_version = _require_non_empty_str(
            self.method_version, field_name="method_version"
        )
        target = _require_non_empty_str(self.target, field_name="target")
        if not isinstance(self.units, str):
            raise TypeError(f"units must be a str, got {type(self.units).__name__}.")
        units = self.units.strip()
        scope = _require_non_empty_str(self.scope, field_name="scope")

        inline_payload = _sanitize_optional_mapping(
            self.inline_payload, field_name="inline_payload"
        )
        payload_ref = _sanitize_optional_mapping(
            self.payload_ref, field_name="payload_ref"
        )
        quality = _sanitize_optional_mapping(self.quality, field_name="quality")
        if not isinstance(self.provenance, Mapping):
            raise TypeError(
                f"provenance must be a dict, got {type(self.provenance).__name__}."
            )
        provenance = sanitize_json_value(self.provenance, field_name="provenance")
        assert isinstance(provenance, dict)

        object.__setattr__(self, "block_id", block_id)
        object.__setattr__(self, "kind", kind)
        object.__setattr__(self, "method", method)
        object.__setattr__(self, "method_version", method_version)
        object.__setattr__(self, "target", target)
        object.__setattr__(self, "units", units)
        object.__setattr__(self, "scope", scope)
        object.__setattr__(self, "inline_payload", inline_payload)
        object.__setattr__(self, "payload_ref", payload_ref)
        object.__setattr__(self, "quality", quality)
        object.__setattr__(self, "provenance", provenance)

    def to_dict(self) -> dict[str, Any]:
        """Return a fresh, strict-JSON-safe dictionary copy of this block."""
        return {
            "block_id": self.block_id,
            "kind": self.kind,
            "method": self.method,
            "method_version": self.method_version,
            "target": self.target,
            "units": self.units,
            "scope": self.scope,
            "inline_payload": _sanitize_optional_mapping(
                self.inline_payload, field_name="inline_payload"
            ),
            "payload_ref": _sanitize_optional_mapping(
                self.payload_ref, field_name="payload_ref"
            ),
            "quality": _sanitize_optional_mapping(self.quality, field_name="quality"),
            "provenance": sanitize_json_value(self.provenance, field_name="provenance"),
        }
