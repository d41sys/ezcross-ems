"""Tests for evidence citation and causal-wording validation."""

from app.services.explanations.grounding import Claim, validate_claim


class TestClaimValidation:
    def test_valid_claim_passes(self) -> None:
        claim = Claim(
            text="Temperature contributes +9.1 kW in the selected window.",
            citations=({"block_id": "drivers", "feature": "temperature"},),
            epistemic_label="model_behaviour",
        )
        blocks = {"drivers": {"kind": "driver_ranking"}}
        is_valid, error = validate_claim(claim, blocks)
        assert is_valid is True
        assert error is None

    def test_unknown_block_rejected(self) -> None:
        claim = Claim(
            text="Some claim",
            citations=(
                {
                    "block_id": "unknown_block",
                },
            ),
            epistemic_label="model_behaviour",
        )
        is_valid, error = validate_claim(claim, {"drivers": {}})
        assert is_valid is False
        assert "unknown block" in error

    def test_causal_language_rejected_for_model_behaviour(self) -> None:
        claim = Claim(
            text="Temperature caused the increase in demand.",
            citations=(
                {
                    "block_id": "drivers",
                },
            ),
            epistemic_label="model_behaviour",
        )
        blocks = {"drivers": {"kind": "driver_ranking"}}
        is_valid, error = validate_claim(claim, blocks)
        assert is_valid is False
        assert "caused" in error

    def test_counterfactual_wording_allowed(self) -> None:
        claim = Claim(
            text="If temperature increased, demand would rise.",
            citations=(
                {
                    "block_id": "drivers",
                },
            ),
            epistemic_label="model_behaviour",
        )
        blocks = {"drivers": {"kind": "driver_ranking"}}
        is_valid, error = validate_claim(claim, blocks)
        assert is_valid is True
