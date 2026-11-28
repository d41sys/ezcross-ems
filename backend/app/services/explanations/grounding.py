"""Evidence citation and causal-wording validation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Claim:
    text: str
    citations: tuple[dict[str, Any], ...]
    epistemic_label: str  # "model_behaviour" | "optimisation" | "causal"


@dataclass(frozen=True)
class EvidenceCitation:
    block_id: str
    feature: str | None = None


CAUSAL_WORDS = frozenset({"caused", "causes", "causing", "because of", "due to"})
COUNTERFACTUAL_WORDS = frozenset({"would", "could", "if", "were"})


def validate_claim(
    claim: Claim,
    available_blocks: dict[str, dict[str, Any]],
) -> tuple[bool, str | None]:
    """Validate a claim against evidence blocks.

    Returns (is_valid, error_message).
    """
    # Check citations reference valid blocks
    for cite in claim.citations:
        block_id = cite.get("block_id") if isinstance(cite, dict) else cite.block_id
        if block_id not in available_blocks:
            return False, f"Citation references unknown block: {block_id}"

    # Reject causal language when label is model_behaviour
    if claim.epistemic_label == "model_behaviour":
        text_lower = claim.text.lower()
        for word in CAUSAL_WORDS:
            if word in text_lower:
                return False, (
                    f"Causal language '{word}' not allowed for model_behaviour label. "
                    f"Use 'associated with' or 'contributes to' instead."
                )

    return True, None
