"""Engine registry adapter backed by ezcross-engine.

Validates filter inputs and upstream metadata entries, rejects duplicate or
malformed registrations, and always returns fresh lists of frozen dataclasses
so caller mutation cannot corrupt registry state.
"""

from __future__ import annotations

from typing import Any, Final

from ezcross_engine.registry import (
    AlgorithmInfo,
    EngineInfo,
)
from ezcross_engine.registry import (
    list_algorithms as _upstream_list_algorithms,
)
from ezcross_engine.registry import (
    list_engines as _upstream_list_engines,
)

_MAX_IDENTIFIER_LEN: Final[int] = 128
_MAX_DESCRIPTION_LEN: Final[int] = 2000


def _validate_identifier(value: Any, name: str) -> str:
    """Validate a non-empty registry identifier without control characters or NUL."""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a non-empty string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError(f"{name} must not contain control characters")
    cleaned = value.strip()
    if not cleaned or len(cleaned) > _MAX_IDENTIFIER_LEN:
        raise ValueError(
            f"{name} must be a non-empty string (<= {_MAX_IDENTIFIER_LEN} chars)"
        )
    return cleaned


def _validate_description(value: Any, name: str) -> str:
    """Validate a registry description string without control characters or NUL."""
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError(f"{name} must not contain control characters")
    if len(value) > _MAX_DESCRIPTION_LEN:
        raise ValueError(f"{name} must not exceed {_MAX_DESCRIPTION_LEN} characters")
    return value


def _validate_engine_entry(entry: Any, seen_ids: set[str]) -> EngineInfo:
    if not isinstance(entry, EngineInfo):
        raise ValueError("Registry entry must be an EngineInfo instance")
    engine_id = _validate_identifier(entry.id, "engine.id")
    name = _validate_identifier(entry.name, "engine.name")
    description = _validate_description(entry.description, "engine.description")
    if engine_id in seen_ids:
        raise ValueError(f"Duplicate engine id in registry: {engine_id!r}")
    seen_ids.add(engine_id)
    return EngineInfo(id=engine_id, name=name, description=description)


def _validate_algorithm_entry(
    entry: Any, seen_keys: set[tuple[str, str]]
) -> AlgorithmInfo:
    if not isinstance(entry, AlgorithmInfo):
        raise ValueError("Registry entry must be an AlgorithmInfo instance")
    algorithm_id = _validate_identifier(entry.id, "algorithm.id")
    name = _validate_identifier(entry.name, "algorithm.name")
    description = _validate_description(entry.description, "algorithm.description")
    service = _validate_identifier(entry.service, "algorithm.service")
    engine_id = _validate_identifier(entry.engine_id, "algorithm.engine_id")
    key = (engine_id, algorithm_id)
    if key in seen_keys:
        raise ValueError(
            f"Duplicate algorithm registration in registry: {engine_id!r}/{algorithm_id!r}"
        )
    seen_keys.add(key)
    return AlgorithmInfo(
        id=algorithm_id,
        name=name,
        description=description,
        service=service,
        engine_id=engine_id,
    )


def list_engines() -> list[EngineInfo]:
    """Return a fresh list of validated registered engines."""
    seen_ids: set[str] = set()
    return [
        _validate_engine_entry(entry, seen_ids) for entry in _upstream_list_engines()
    ]


def list_algorithms(
    engine_id: str | None = None,
    service: str | None = None,
) -> list[AlgorithmInfo]:
    """Return a fresh list of validated algorithms, optionally filtered."""
    norm_engine_id = (
        _validate_identifier(engine_id, "engine_id") if engine_id is not None else None
    )
    if isinstance(service, str) and not service.strip():
        return []  # an empty filter matches no service, as upstream does
    norm_service = (
        _validate_identifier(service, "service") if service is not None else None
    )
    seen_keys: set[tuple[str, str]] = set()
    results: list[AlgorithmInfo] = []
    for entry in _upstream_list_algorithms(
        engine_id=norm_engine_id, service=norm_service
    ):
        validated = _validate_algorithm_entry(entry, seen_keys)
        if norm_engine_id is not None and validated.engine_id != norm_engine_id:
            continue
        if norm_service is not None and validated.service != norm_service:
            continue
        results.append(validated)
    return results


def get_engine(engine_id: str) -> EngineInfo | None:
    """Return a single registered engine by validated id, or None."""
    norm_id = _validate_identifier(engine_id, "engine_id")
    for engine in list_engines():
        if engine.id == norm_id:
            return engine
    return None


def get_algorithm(
    algorithm_id: str,
    *,
    engine_id: str | None = None,
) -> AlgorithmInfo | None:
    """Return a single registered algorithm by validated id (and optional engine)."""
    norm_algo_id = _validate_identifier(algorithm_id, "algorithm_id")
    for algorithm in list_algorithms(engine_id=engine_id):
        if algorithm.id == norm_algo_id:
            return algorithm
    return None


__all__ = [
    "AlgorithmInfo",
    "EngineInfo",
    "get_algorithm",
    "get_engine",
    "list_algorithms",
    "list_engines",
]
