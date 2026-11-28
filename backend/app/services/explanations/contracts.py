"""Provider capability and evidence-block contracts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class ProviderCapability:
    workload: str  # forecasting, optimisation, learned_control
    required_evidence: frozenset[str]
    optional_evidence: frozenset[str] = frozenset()
    required_diagnostics: frozenset[str] = frozenset()
    adapter_check: str | None = None  # e.g. "maskable_inputs"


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
