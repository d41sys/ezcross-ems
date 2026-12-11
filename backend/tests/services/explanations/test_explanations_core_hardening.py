"""Comprehensive hardening tests for explanation core modules.

Covers contracts, grounding, registry, and forecasting_evidence against:
- NaN, ±Inf, Python bool in numeric fields, overflowing ints (10**400), and -0.0
- Ungrounded claims, epistemic label / tolerance / causal-wording bypasses
- Registry immutability, duplicate/blank key rejection, invalid lookup edge cases
- Extreme float magnitudes (1e300 / 1e-300 / 1e308), corrupt payloads, caller mutation
- Strict JSON serialization safety (allow_nan=False) and seeded fuzzing
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import math
import random
from typing import Any

import numpy as np
import pytest

from app.services.explanations.contracts import (
    EvidenceBlock,
    ProviderCapability,
    normalize_zero,
    require_finite_float,
    sanitize_json_value,
)
from app.services.explanations.forecasting_evidence import (
    _baseline_comparison,
    _covariate_sensitivity,
    _parse_hour,
    _pearson_correlation,
    _row_timestamp,
    _safe_float,
    _safe_mean,
    _safe_rmse,
    _sanitize_scalar,
    compute_forecasting_blocks,
    target_units,
)
from app.services.explanations.grounding import (
    CAUSAL_WORDS,
    VALID_EPISTEMIC_LABELS,
    Claim,
    EvidenceCitation,
    validate_claim,
    verify_numeric_claim,
)
from app.services.explanations.registry import (
    EXPLANATION_CAPABILITIES,
    ProviderRegistry,
    get_capabilities,
    get_provider_capability,
    list_providers,
    select_provider,
)


def _assert_no_negative_zero(obj: Any, path: str = "$") -> None:
    """Recursively assert that no float anywhere in ``obj`` is IEEE-754 ``-0.0``."""
    if isinstance(obj, float):
        assert math.isfinite(obj), f"Non-finite float at {path}: {obj!r}"
        if obj == 0.0:
            assert math.copysign(1.0, obj) > 0.0, f"Negative zero at {path}"
    elif isinstance(obj, dict):
        for k, v in obj.items():
            assert isinstance(k, str), f"Non-str key at {path}: {k!r}"
            _assert_no_negative_zero(v, f"{path}.{k}")
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            _assert_no_negative_zero(v, f"{path}[{i}]")


# =============================================================================
# 1. contracts.py
# =============================================================================


class TestContractsHelpers:
    def test_normalize_zero(self) -> None:
        pos = normalize_zero(-0.0)
        assert pos == 0.0
        assert math.copysign(1.0, pos) == 1.0
        assert normalize_zero(0.0) == 0.0
        assert normalize_zero(-3.5) == -3.5
        assert normalize_zero(4.25) == 4.25

    @pytest.mark.parametrize(
        "valid,expected",
        [
            (0, 0.0),
            (-0.0, 0.0),
            (42, 42.0),
            (-1.25, -1.25),
            (1e300, 1e300),
            (np.float64(2.5), 2.5),
            (np.int64(7), 7.0),
        ],
    )
    def test_require_finite_float_accepts_valid(
        self, valid: Any, expected: float
    ) -> None:
        result = require_finite_float(valid, field_name="metric")
        assert result == expected
        assert type(result) is float
        if result == 0.0:
            assert math.copysign(1.0, result) == 1.0

    @pytest.mark.parametrize(
        "bad,exc_type",
        [
            (True, TypeError),
            (False, TypeError),
            (np.bool_(True), TypeError),
            (None, TypeError),
            ("1.0", TypeError),
            (1 + 2j, TypeError),
            (float("nan"), ValueError),
            (float("inf"), ValueError),
            (float("-inf"), ValueError),
            (np.float64("nan"), ValueError),
            (np.float64("inf"), ValueError),
            (10**400, ValueError),
            (-(10**400), ValueError),
        ],
    )
    def test_require_finite_float_rejects_invalid(
        self, bad: Any, exc_type: type[Exception]
    ) -> None:
        with pytest.raises(exc_type):
            require_finite_float(bad, field_name="metric")

    def test_sanitize_json_value_deep_copies_and_normalizes(self) -> None:
        source: dict[str, Any] = {
            "neg_zero": -0.0,
            "flag": False,
            "none_val": None,
            "text": "ok",
            "int_val": 5,
            "np_int": np.int64(9),
            "np_float": np.float64(-0.0),
            "nested": (1, {"k": [2.0, -0.0]}),
        }
        sanitized = sanitize_json_value(source)
        assert sanitized["neg_zero"] == 0.0
        assert math.copysign(1.0, sanitized["neg_zero"]) == 1.0
        assert sanitized["flag"] is False
        assert sanitized["np_int"] == 9 and type(sanitized["np_int"]) is int
        assert sanitized["np_float"] == 0.0
        assert math.copysign(1.0, sanitized["np_float"]) == 1.0
        assert sanitized["nested"] == [1, {"k": [2.0, 0.0]}]

        # Mutating source does not affect sanitized copy
        source["nested"][1]["k"].append(999.0)
        assert sanitized["nested"][1]["k"] == [2.0, 0.0]

        # Strictly JSON serializable
        json.dumps(sanitized, allow_nan=False)

    @pytest.mark.parametrize(
        "bad_payload,exc_type",
        [
            ({"a": float("nan")}, ValueError),
            ({"a": float("inf")}, ValueError),
            ({"a": float("-inf")}, ValueError),
            ({"a": [1.0, float("nan")]}, ValueError),
            ({"a": 10**400}, ValueError),
            ({1: "non_str_key"}, TypeError),
            ({"bad_set": {1, 2}}, TypeError),
            ({"bad_complex": 1 + 1j}, TypeError),
            ({"bad_obj": object()}, TypeError),
        ],
    )
    def test_sanitize_json_value_rejects_malformed(
        self, bad_payload: Any, exc_type: type[Exception]
    ) -> None:
        with pytest.raises(exc_type):
            sanitize_json_value(bad_payload)

    def test_sanitize_json_value_rejects_cycles_and_deep_nesting(self) -> None:
        cyclic_dict: dict[str, Any] = {}
        cyclic_dict["self"] = cyclic_dict
        with pytest.raises(ValueError, match="circular"):
            sanitize_json_value(cyclic_dict)

        cyclic_list: list[Any] = []
        cyclic_list.append(cyclic_list)
        with pytest.raises(ValueError, match="circular"):
            sanitize_json_value(cyclic_list)

        deep: dict[str, Any] = {}
        curr = deep
        for _ in range(70):
            nxt: dict[str, Any] = {}
            curr["n"] = nxt
            curr = nxt
        with pytest.raises(ValueError, match="maximum nesting depth"):
            sanitize_json_value(deep)


class TestProviderCapabilityContract:
    def test_valid_and_freezes_mutable_sets(self) -> None:
        req = {"residuals", " uncertainty "}
        opt = {"driver_ranking"}
        diag = {"faithfulness"}
        cap = ProviderCapability(
            workload=" forecasting ",
            required_evidence=req,  # type: ignore[arg-type]
            optional_evidence=opt,  # type: ignore[arg-type]
            required_diagnostics=diag,  # type: ignore[arg-type]
            adapter_check=" maskable_inputs ",
        )
        req.add("mutated")
        opt.add("mutated")
        assert cap.workload == "forecasting"
        assert cap.required_evidence == frozenset({"residuals", "uncertainty"})
        assert cap.optional_evidence == frozenset({"driver_ranking"})
        assert cap.required_diagnostics == frozenset({"faithfulness"})
        assert cap.adapter_check == "maskable_inputs"

    @pytest.mark.parametrize(
        "kwargs,exc_type",
        [
            ({"workload": "", "required_evidence": frozenset({"a"})}, ValueError),
            ({"workload": "   ", "required_evidence": frozenset({"a"})}, ValueError),
            ({"workload": 123, "required_evidence": frozenset({"a"})}, TypeError),
            ({"workload": "forecasting", "required_evidence": "residuals"}, TypeError),
            (
                {"workload": "forecasting", "required_evidence": ["residuals"]},
                TypeError,
            ),
            (
                {"workload": "forecasting", "required_evidence": frozenset({""})},
                ValueError,
            ),
            (
                {"workload": "forecasting", "required_evidence": frozenset({123})},
                TypeError,
            ),
            (
                {
                    "workload": "forecasting",
                    "required_evidence": frozenset({"residuals"}),
                    "optional_evidence": frozenset({"residuals"}),
                },
                ValueError,
            ),
            (
                {
                    "workload": "forecasting",
                    "required_evidence": frozenset({"residuals"}),
                    "adapter_check": "   ",
                },
                ValueError,
            ),
            (
                {
                    "workload": "forecasting",
                    "required_evidence": frozenset({"residuals"}),
                    "adapter_check": True,
                },
                TypeError,
            ),
        ],
    )
    def test_invalid_capability_rejected(
        self, kwargs: dict[str, Any], exc_type: type[Exception]
    ) -> None:
        with pytest.raises(exc_type):
            ProviderCapability(**kwargs)


class TestEvidenceBlockContract:
    def test_valid_block_isolates_caller_and_to_dict_mutations(self) -> None:
        payload: dict[str, Any] = {"values": [-0.0, 1.5], "nested": {"k": 2}}
        ref: dict[str, Any] = {"uri": "s3://bucket/key"}
        quality: dict[str, Any] = {"causal": False, "mae": -0.0}
        provenance: dict[str, Any] = {"tags": ["v1"]}

        block = EvidenceBlock(
            block_id=" residuals ",
            kind="residuals",
            method="direct_residual",
            method_version="1.0",
            target="load",
            units="",
            scope="global",
            inline_payload=payload,
            payload_ref=ref,
            quality=quality,
            provenance=provenance,
        )

        # Mutate caller dicts after construction
        payload["values"].append(999.0)
        payload["nested"]["k"] = -1
        ref["uri"] = "tampered"
        quality["causal"] = True
        provenance["tags"].append("tampered")

        assert block.block_id == "residuals"
        assert block.units == ""
        assert block.inline_payload == {"values": [0.0, 1.5], "nested": {"k": 2}}
        assert block.payload_ref == {"uri": "s3://bucket/key"}
        assert block.quality == {"causal": False, "mae": 0.0}
        assert block.provenance == {"tags": ["v1"]}
        _assert_no_negative_zero(block.to_dict())

        # Mutate returned to_dict() copy -> block stays untouched
        exported = block.to_dict()
        exported["inline_payload"]["values"].append(123.0)
        exported["provenance"]["tags"].append("mutated")
        assert block.inline_payload["values"] == [0.0, 1.5]
        assert block.provenance["tags"] == ["v1"]
        json.dumps(exported, allow_nan=False)

    @pytest.mark.parametrize(
        "field_name,bad_val,exc_type",
        [
            ("block_id", "", ValueError),
            ("block_id", "   ", ValueError),
            ("block_id", 123, TypeError),
            ("kind", "", ValueError),
            ("method", "  ", ValueError),
            ("method_version", "", ValueError),
            ("target", "", ValueError),
            ("units", 42, TypeError),
            ("scope", "", ValueError),
            ("inline_payload", "not-a-dict", TypeError),
            ("inline_payload", [1, 2], TypeError),
            ("inline_payload", {"bad": float("nan")}, ValueError),
            ("inline_payload", {"bad": float("inf")}, ValueError),
            ("inline_payload", {"bad": 10**400}, ValueError),
            ("payload_ref", ["bad"], TypeError),
            ("quality", 123, TypeError),
            ("quality", {"mae": float("-inf")}, ValueError),
            ("provenance", None, TypeError),
            ("provenance", {1: "bad_key"}, TypeError),
        ],
    )
    def test_invalid_evidence_block_rejected(
        self, field_name: str, bad_val: Any, exc_type: type[Exception]
    ) -> None:
        base: dict[str, Any] = {
            "block_id": "b1",
            "kind": "residuals",
            "method": "direct",
            "method_version": "1.0",
            "target": "load",
            "units": "kWh",
            "scope": "global",
        }
        base[field_name] = bad_val
        with pytest.raises(exc_type):
            EvidenceBlock(**base)


# =============================================================================
# 2. grounding.py
# =============================================================================


class TestGroundingHardening:
    def test_evidence_citation_validation(self) -> None:
        cite = EvidenceCitation(
            block_id=" residuals ",
            feature=" temperature ",
            metric=" mae ",
            value=-0.0,
        )
        assert cite.block_id == "residuals"
        assert cite.feature == "temperature"
        assert cite.metric == "mae"
        assert cite.value == 0.0
        assert math.copysign(1.0, cite.value) == 1.0

        bad_citation_cases: list[tuple[dict[str, Any], type[Exception]]] = [
            ({"block_id": ""}, ValueError),
            ({"block_id": "   "}, ValueError),
            ({"block_id": 123}, ValueError),
            ({"block_id": "b", "feature": ""}, ValueError),
            ({"block_id": "b", "feature": 123}, ValueError),
            ({"block_id": "b", "metric": "  "}, ValueError),
            ({"block_id": "b", "value": True}, TypeError),
            ({"block_id": "b", "value": float("nan")}, ValueError),
            ({"block_id": "b", "value": float("inf")}, ValueError),
            ({"block_id": "b", "value": 10**400}, ValueError),
        ]
        for bad_kwargs, exc in bad_citation_cases:
            with pytest.raises(exc):
                EvidenceCitation(**bad_kwargs)

    def test_verify_numeric_claim_edge_cases(self) -> None:
        assert verify_numeric_claim(1.0, 1.0) == (True, None)
        assert verify_numeric_claim(-0.0, 0.0) == (True, None)
        assert verify_numeric_claim(1.0000001, 1.0, rel_tol=1e-5) == (True, None)
        assert verify_numeric_claim(10.0, 10.05, abs_tol=0.1) == (True, None)

        # Mismatches & extreme values
        ok, err = verify_numeric_claim(1.0, 2.0)
        assert ok is False and err is not None
        ok, err = verify_numeric_claim(1e308, -1e308)
        assert ok is False and err is not None

        # Reject bools (must not coerce True -> 1.0 or False -> 0.0)
        bad_numeric_cases: list[tuple[Any, Any, dict[str, Any]]] = [
            (True, 1.0, {}),
            (False, 0.0, {}),
            (1.0, True, {}),
            (0.0, False, {}),
            (1.0, 1.0, {"rel_tol": True}),
            (1.0, 1.0, {"abs_tol": False}),
            # Non-finite values & overflow ints
            (float("nan"), float("nan"), {}),
            (float("inf"), float("inf"), {}),
            (float("-inf"), 0.0, {}),
            (1.0, float("nan"), {}),
            (10**400, 10**400, {}),
            (1.0, 10**400, {}),
            # Tolerance bypasses
            (0.0, 99999.0, {"rel_tol": 1.0}),
            (0.0, 99999.0, {"rel_tol": 100.0}),
            (1.0, 1.0, {"rel_tol": -1e-6}),
            (1.0, 1.0, {"rel_tol": float("inf")}),
            (1.0, 1.0, {"rel_tol": float("nan")}),
            (1.0, 1.0, {"abs_tol": -0.01}),
            (1.0, 1.0, {"abs_tol": float("inf")}),
            (1.0, 1.0, {"abs_tol": float("nan")}),
        ]
        for bad_args in bad_numeric_cases:
            claimed, evidence, kw = bad_args
            ok, err = verify_numeric_claim(claimed, evidence, **kw)
            assert ok is False, f"Expected failure for {bad_args}"
            assert err is not None

    def test_claim_isolates_caller_citation_dict_mutation(self) -> None:
        raw_cite: dict[str, Any] = {"block_id": "drivers", "feature": "temp"}
        claim = Claim(
            text="Temperature contributes to load.",
            citations=[raw_cite],  # type: ignore[arg-type]
            epistemic_label="model_behaviour",
        )
        raw_cite["block_id"] = "tampered"
        assert isinstance(claim.citations, tuple)
        assert isinstance(claim.citations[0], dict)
        assert claim.citations[0]["block_id"] == "drivers"

    def test_validate_claim_rejects_structural_and_epistemic_bypasses(self) -> None:
        blocks: dict[str, Any] = {"drivers": {"kind": "driver_ranking"}}

        # Invalid claim / blocks container types
        assert validate_claim("not-a-claim", blocks)[0] is False  # type: ignore[arg-type]
        valid_claim = Claim(
            text="Temperature is associated with demand.",
            citations=({"block_id": "drivers"},),
            epistemic_label="model_behaviour",
        )
        assert validate_claim(valid_claim, ["not-a-mapping"])[0] is False  # type: ignore[arg-type]

        # Empty / blank / non-str text
        for bad_text in ("", "   ", 123, None):
            c = Claim(
                text=bad_text,  # type: ignore[arg-type]
                citations=({"block_id": "drivers"},),
                epistemic_label="model_behaviour",
            )
            assert validate_claim(c, blocks)[0] is False

        # Non-finite numeric tokens in text rejected, normal English words allowed
        for bad_token_text in (
            "MAE was NaN kWh.",
            "RMSE equaled +Inf.",
            "Slope is -infinity in window.",
            "Value = inf",
        ):
            c = Claim(
                text=bad_token_text,
                citations=({"block_id": "drivers"},),
                epistemic_label="model_behaviour",
            )
            ok, err = validate_claim(c, blocks)
            assert ok is False and err is not None

        normal_text_claim = Claim(
            text="Financial information and nanosecond inference are associated with load.",
            citations=({"block_id": "drivers"},),
            epistemic_label="model_behaviour",
        )
        assert validate_claim(normal_text_claim, blocks) == (True, None)

        # Invalid / uppercase epistemic_label bypasses rejected
        for bad_label in ("MODEL_BEHAVIOUR", "model_behavior", "unknown", "", None, 1):
            c = Claim(
                text="Temperature caused the spike.",
                citations=({"block_id": "drivers"},),
                epistemic_label=bad_label,  # type: ignore[arg-type]
            )
            assert validate_claim(c, blocks)[0] is False
        assert VALID_EPISTEMIC_LABELS == frozenset(
            {"model_behaviour", "optimisation", "causal"}
        )

        # Empty / non-sequence citations rejected (no ungrounded claim bypass)
        bad_cite_containers: tuple[Any, ...] = ((), [], "drivers", None)
        for bad_cites in bad_cite_containers:
            c = Claim(
                text="Temperature is associated with demand.",
                citations=bad_cites,
                epistemic_label="model_behaviour",
            )
            assert validate_claim(c, blocks)[0] is False

    def test_validate_claim_rejects_corrupt_citations_and_blocks(self) -> None:
        blocks: dict[str, Any] = {
            "ok": {"kind": "residuals", "inline_payload": {"summary": {"mae": 1.0}}},
            "corrupt_nan": {
                "kind": "residuals",
                "inline_payload": {"mae": float("nan")},
            },
            "corrupt_inf": {
                "kind": "residuals",
                "inline_payload": {"mae": float("inf")},
            },
            "corrupt_big": {"kind": "residuals", "inline_payload": {"mae": 10**400}},
            "malformed": "not-a-dict",
            "": {"kind": "empty_key"},
        }
        cyclic: dict[str, Any] = {}
        cyclic["self"] = cyclic
        blocks["cyclic"] = cyclic

        for bad_cite in (
            None,
            123,
            "ok",
            {"block_id": ""},
            {"block_id": "  "},
            {"block_id": " ok "},
            {"block_id": 123},
            {"block_id": True},
            {"block_id": "ok", "extra": float("nan")},
            {"block_id": "ok", "value": None},
            {"block_id": "corrupt_nan"},
            {"block_id": "corrupt_inf"},
            {"block_id": "corrupt_big"},
            {"block_id": "malformed"},
            {"block_id": "cyclic"},
        ):
            claim = Claim(
                text="Load is associated with feature.",
                citations=(bad_cite,),  # type: ignore[arg-type]
                epistemic_label="model_behaviour",
            )
            ok, err = validate_claim(claim, blocks)
            assert ok is False, f"Expected failure for cite={bad_cite!r}"
            assert err is not None

    def test_validate_claim_feature_metric_and_numeric_grounding(self) -> None:
        blocks: dict[str, Any] = {
            "residuals": {
                "kind": "residuals",
                "inline_payload": {
                    "summary": {"mae": 1.25, "rmse": 2.0},
                    "baseline": {"mae_skill": 0.75},
                    "count": 48,
                },
                "quality": {"sample_count": 48, "causal": False},
                "top_metric": 9.5,
            },
            "drivers": {
                "kind": "driver_ranking",
                "inline_payload": {
                    "features": [
                        {"feature": "temperature_2m", "importance": 0.91},
                        {"feature": "cloud_cover", "importance": 0.42},
                    ]
                },
                "quality": {"causal": False},
            },
            "ft": {
                "kind": "feature_time_attribution",
                "inline_payload": {"features": ["temperature_2m", "wind"]},
            },
            "text_only": {
                "kind": "note",
                "inline_payload": {"note": "no numbers", "flag": False},
            },
        }
        snapshot = copy.deepcopy(blocks)

        # Valid EvidenceCitation and dict citations across metric containers
        for cite in (
            EvidenceCitation(block_id="residuals", metric="mae", value=1.25),
            {"block_id": "residuals", "metric": "mae_skill", "value": 0.75},
            {"block_id": "residuals", "metric": "count", "value": 48},
            {"block_id": "residuals", "metric": "sample_count", "value": 48},
            {"block_id": "residuals", "metric": "top_metric", "value": 9.5},
            {"block_id": "residuals", "value": 1.25},
            {"block_id": "drivers", "feature": "temperature_2m"},
            {"block_id": "ft", "feature": "wind"},
            {"block_id": "drivers", "value": 0.91, "abs_tol": 1e-4},
        ):
            claim = Claim(
                text="Observed association matches reported metric.",
                citations=(cite,),
                epistemic_label="model_behaviour",
            )
            assert validate_claim(claim, blocks) == (True, None)

        # Invalid feature / metric / numeric grounding rejected
        for bad_cite in (
            {"block_id": "drivers", "feature": "missing_feature"},
            {"block_id": "drivers", "feature": ""},
            {"block_id": "drivers", "feature": 123},
            {"block_id": "residuals", "metric": "nonexistent"},
            {"block_id": "residuals", "metric": "  "},
            {"block_id": "residuals", "metric": 123},
            {"block_id": "residuals", "metric": "mae", "value": 9.99},
            {"block_id": "residuals", "metric": "mae", "value": True},
            {"block_id": "residuals", "metric": "mae", "value": 0.0, "rel_tol": 1.0},
            {"block_id": "residuals", "metric": "mae", "value": 1.25, "abs_tol": -0.1},
            # Value-only grounding: bool False in block must NOT ground 0.0
            {"block_id": "text_only", "value": 0.0},
            {"block_id": "residuals", "value": 0.0},
            {"block_id": "residuals", "value": False},
            {"block_id": "residuals", "value": 999.0},
            {"block_id": "residuals", "value": 0.0, "rel_tol": 1.0},
            {"block_id": "residuals", "value": 1.25, "abs_tol": -1.0},
        ):
            claim = Claim(
                text="Observed association matches reported metric.",
                citations=(bad_cite,),
                epistemic_label="model_behaviour",
            )
            ok, err = validate_claim(claim, blocks)
            assert ok is False, f"Expected failure for {bad_cite!r}"
            assert err is not None

        # Causal claim citing non-causal block rejected
        causal_claim = Claim(
            text="Temperature caused higher demand.",
            citations=({"block_id": "drivers"},),
            epistemic_label="causal",
        )
        ok, err = validate_claim(causal_claim, blocks)
        assert ok is False and "non-causal" in (err or "")

        # Causal claim citing block without causal=False passes
        causal_ok = Claim(
            text="Temperature caused higher demand.",
            citations=({"block_id": "ft"},),
            epistemic_label="causal",
        )
        assert validate_claim(causal_ok, blocks) == (True, None)

        # Optimisation claim passes
        opt_ok = Claim(
            text="Battery dispatch shifted load because of tariff spread.",
            citations=({"block_id": "ft"},),
            epistemic_label="optimisation",
        )
        assert validate_claim(opt_ok, blocks) == (True, None)

        # Verify blocks were never mutated
        assert blocks == snapshot

    def test_causal_wording_whitespace_evasion_and_determinism(self) -> None:
        blocks = {"drivers": {"kind": "driver_ranking"}}
        for text in (
            "Load rose because\n  of heatwave.",
            "Spike due\tto cold snap.",
            "Peak\xa0because\xa0of\xa0charging.",
            "Heat is causing load increase.",
            "Wind causes variability.",
        ):
            claim = Claim(
                text=text,
                citations=({"block_id": "drivers"},),
                epistemic_label="model_behaviour",
            )
            ok, err = validate_claim(claim, blocks)
            assert ok is False and err is not None

        # Deterministic error ordering when multiple causal phrases appear
        multi = Claim(
            text="Due to heat, temperature caused load because of AC.",
            citations=({"block_id": "drivers"},),
            epistemic_label="model_behaviour",
        )
        first_word = sorted(CAUSAL_WORDS)[0]
        _, err1 = validate_claim(multi, blocks)
        _, err2 = validate_claim(multi, blocks)
        assert err1 == err2
        assert err1 is not None and f"'{first_word}'" in err1


# =============================================================================
# 3. registry.py
# =============================================================================


class TestRegistryHardening:
    def test_module_capabilities_immutable_and_copies_isolated(self) -> None:
        with pytest.raises(TypeError):
            EXPLANATION_CAPABILITIES["evil"] = ProviderCapability(  # type: ignore[index]
                workload="custom",
                required_evidence=frozenset({"a"}),
            )
        with pytest.raises(TypeError):
            del EXPLANATION_CAPABILITIES["time_shap"]  # type: ignore[attr-defined]

        names = list_providers()
        names.append("tampered")
        assert "tampered" not in list_providers()

        caps = get_capabilities()
        caps.clear()
        assert len(get_capabilities()) == 4
        assert get_provider_capability("temporal_perturbation") is not None

    @pytest.mark.parametrize(
        "bad_key",
        ["", "   ", "nonexistent", None, 123, True, ["unhashable"], {"k": "v"}],
    )
    def test_invalid_provider_lookup_returns_none(self, bad_key: Any) -> None:
        assert get_provider_capability(bad_key) is None

    def test_registry_registration_validation_and_custom_routing(self) -> None:
        reg = ProviderRegistry.default()
        custom_cap = ProviderCapability(
            workload="anomaly_detection",
            required_evidence=frozenset({"anomaly_scores"}),
            adapter_check="gradients",
        )
        fallback_cap = ProviderCapability(
            workload="anomaly_detection",
            required_evidence=frozenset({"anomaly_scores"}),
        )

        reg.register("grad_anomaly", custom_cap)
        reg.register("basic_anomaly", fallback_cap)

        assert reg.select_provider("anomaly_detection") == "basic_anomaly"
        assert reg.select_provider("anomaly_detection", ["gradients"]) == "grad_anomaly"
        assert reg.select_provider("forecasting_sequence") is None
        assert (
            reg.select_provider("forecasting_sequence", ("maskable_inputs",))
            == "time_shap"
        )

        # Duplicate key rejected
        with pytest.raises(ValueError, match="already registered"):
            reg.register("grad_anomaly", custom_cap)

        # Invalid keys and capabilities rejected
        for bad_key, exc in [
            ("", ValueError),
            ("   ", ValueError),
            (" padded ", ValueError),
            (123, TypeError),
            (None, TypeError),
        ]:
            with pytest.raises(exc):
                reg.register(bad_key, custom_cap)  # type: ignore[arg-type]

        with pytest.raises(TypeError):
            reg.register("bad_cap", {"not": "a capability"})  # type: ignore[arg-type]

        with pytest.raises(TypeError):
            ProviderRegistry(initial=["not-a-mapping"])  # type: ignore[arg-type]

    def test_select_provider_edge_cases_and_caller_immutability(self) -> None:
        # Invalid workloads return None
        for bad_wl in (None, "", "   ", "Forecasting", 123, True, ["forecasting"]):
            assert select_provider(bad_wl) is None  # type: ignore[arg-type]

        # Caller adapter set is never mutated
        adapters = {"maskable_inputs", "other"}
        snapshot = set(adapters)
        assert select_provider("forecasting", adapters) == "time_shap"
        assert adapters == snapshot
        assert select_provider("forecasting", frozenset({"other"})) == (
            "temporal_perturbation"
        )

        # Reject bare str, bytes, dict (would falsely match dict keys!), non-iterables, bad items
        for bad_adapters, exc in [
            ("maskable_inputs", TypeError),
            (b"maskable_inputs", TypeError),
            ({"maskable_inputs": False}, TypeError),
            (123, TypeError),
            (True, TypeError),
            ({""}, ValueError),
            ({"   "}, ValueError),
            ({True}, TypeError),
            ({None}, TypeError),
        ]:
            with pytest.raises(exc):
                select_provider("forecasting", bad_adapters)  # type: ignore[arg-type]

    def test_forecasting_custom_adapter_provider_and_workload_respect(self) -> None:
        # 1. Custom forecasting provider with adapter_check="gradients" is reachable
        reg = ProviderRegistry.default()
        reg.register(
            "grad_forecast",
            ProviderCapability(
                workload="forecasting",
                required_evidence=frozenset({"feature_time_attribution"}),
                adapter_check="gradients",
            ),
        )
        assert reg.select_provider("forecasting", {"gradients"}) == "grad_forecast"

        # 2. Default forecasting selection still selects time_shap for maskable_inputs
        # and temporal_perturbation for None or unmatched capabilities.
        assert reg.select_provider("forecasting", {"maskable_inputs"}) == "time_shap"
        assert reg.select_provider("forecasting", None) == "temporal_perturbation"
        assert (
            reg.select_provider("forecasting", {"unmatched_cap"})
            == "temporal_perturbation"
        )
        assert select_provider("forecasting", {"maskable_inputs"}) == "time_shap"
        assert select_provider("forecasting", None) == "temporal_perturbation"
        assert (
            select_provider("forecasting", {"unmatched_cap"}) == "temporal_perturbation"
        )

        # 3. Overriding time_shap / temporal_perturbation with a different workload
        # must not mistakenly match "forecasting".
        overridden = ProviderRegistry(
            {
                "time_shap": ProviderCapability(
                    workload="optimisation",
                    required_evidence=frozenset({"objective_decomposition"}),
                    adapter_check="maskable_inputs",
                ),
                "temporal_perturbation": ProviderCapability(
                    workload="learned_control",
                    required_evidence=frozenset({"reward_decomposition"}),
                ),
            }
        )
        assert overridden.select_provider("forecasting", {"maskable_inputs"}) is None
        assert overridden.select_provider("forecasting", None) is None
        assert (
            overridden.select_provider("optimisation", {"maskable_inputs"})
            == "time_shap"
        )
        assert overridden.select_provider("learned_control") == "temporal_perturbation"


# =============================================================================
# 4. forecasting_evidence.py
# =============================================================================


class TestForecastingEvidenceHelpers:
    def test_target_units_edge_cases(self) -> None:
        assert target_units("Realisatie [kWh]") == "kWh"
        assert target_units("Load [  MWh  ]") == "MWh"
        assert target_units("load") == ""
        assert target_units("") == ""
        assert target_units(None) == ""  # type: ignore[arg-type]
        assert target_units(123) == ""  # type: ignore[arg-type]

    def test_safe_float_rejects_bool_nonfinite_and_overflow(self) -> None:
        assert _safe_float(None) is None
        assert _safe_float(True) is None
        assert _safe_float(False) is None
        assert _safe_float(float("nan")) is None
        assert _safe_float(float("inf")) is None
        assert _safe_float(float("-inf")) is None
        assert _safe_float(10**400) is None
        assert _safe_float("not-a-number") is None
        assert _safe_float("inf") is None
        assert _safe_float("nan") is None
        assert _safe_float("12.5") == 12.5
        neg_zero = _safe_float(-0.0)
        assert neg_zero == 0.0 and math.copysign(1.0, neg_zero) == 1.0

    def test_parse_hour_and_sanitize_scalar_and_timestamp(self) -> None:
        assert _parse_hour(0) == 0
        assert _parse_hour(25) == 1
        assert _parse_hour(-1) == 23
        assert _parse_hour(5.0) == 5
        assert _parse_hour(" 14 ") == 14
        bad_hours: tuple[Any, ...] = (
            None,
            True,
            False,
            5.5,
            float("nan"),
            float("inf"),
            10**400,
            "",
            "abc",
            [],
        )
        for bad_h in bad_hours:
            assert _parse_hour(bad_h) is None

        assert _sanitize_scalar("D1") == "D1"
        assert _sanitize_scalar(10) == 10
        assert _sanitize_scalar(-0.0) == 0.0
        bad_scalars: tuple[Any, ...] = (
            None,
            True,
            False,
            float("nan"),
            float("inf"),
            10**400,
            {},
            [],
        )
        for bad_s in bad_scalars:
            assert _sanitize_scalar(bad_s) is None

        assert _row_timestamp(
            {"timestamp": "  ", "validTime": "2026-01-01T00:00Z"}
        ) == ("2026-01-01T00:00Z")
        assert _row_timestamp({"timestamp": True, "validTime": float("nan")}) is None
        assert _row_timestamp({"timestamp": 10**400}) is None
        ts = dt.datetime(2026, 1, 1, 0, 0, tzinfo=dt.UTC)
        assert _row_timestamp({"timestamp": ts}) == str(ts)

    def test_fsum_mean_and_rmse_extreme_and_cancellation(self) -> None:
        assert _safe_mean([]) == 0.0
        assert _safe_rmse([]) == 0.0
        assert _safe_rmse([0.0, -0.0]) == 0.0

        # Catastrophic cancellation handled accurately by math.fsum
        assert _safe_mean([1e16, 1.0, -1e16]) == pytest.approx(1.0 / 3.0)

        # Extreme magnitudes never overflow
        assert _safe_mean([1e308, 1e308]) == pytest.approx(1e308)
        assert _safe_rmse([1e300, 1e300]) == pytest.approx(1e300)
        assert _safe_rmse([1e-300, 1e-300]) == pytest.approx(1e-300)

    def test_pearson_correlation_scale_invariance_and_sanitization(self) -> None:
        assert _pearson_correlation("bad", [1.0, 2.0]) == 0.0  # type: ignore[arg-type]
        assert _pearson_correlation([1.0, 2.0], [1.0]) == 0.0
        assert _pearson_correlation([0.0, 0.0], [1.0, 2.0]) == 0.0
        assert _pearson_correlation([True, False, True], [1.0, 2.0, 3.0]) == 0.0
        assert _pearson_correlation([1.0, float("nan")], [1.0, 2.0]) == 0.0
        assert _pearson_correlation(
            [10**400, 1.0, 2.0], [1.0, 2.0, 4.0]
        ) == pytest.approx(1.0)

        # Extreme magnitudes (would overflow naive (x - mean)**2)
        assert _pearson_correlation(
            [1e300, 2e300, 3e300], [2e300, 4e300, 6e300]
        ) == pytest.approx(1.0)
        assert _pearson_correlation(
            [1e-300, 2e-300, 3e-300], [6e-300, 4e-300, 2e-300]
        ) == pytest.approx(-1.0)

        # No -0.0
        c = _pearson_correlation([1.0, 2.0, 3.0], [1.0, 1.0, 1.0])
        assert c == 0.0 and math.copysign(1.0, c) == 1.0

    def test_baseline_comparison_and_covariate_sensitivity_edge_cases(self) -> None:
        assert _baseline_comparison([], []) is None
        assert _baseline_comparison([1.0], [1.0, 2.0]) is None
        assert _baseline_comparison("bad", [1.0]) is None  # type: ignore[arg-type]
        assert _baseline_comparison([float("nan"), True], [1.0, 2.0]) is None

        # Zero baseline MAE -> mae_skill is None (no division by zero)
        zero_base = _baseline_comparison([1.0, 2.0], [0.0, 0.0])
        assert zero_base is not None
        assert zero_base["mae_skill"] is None

        # Overflowing skill ratio -> mae_skill is None (strict JSON safe)
        huge_ratio = _baseline_comparison([1e300, 1e300], [1e-100, 1e-100])
        assert huge_ratio is not None
        assert huge_ratio["mae_skill"] is None
        json.dumps(huge_ratio, allow_nan=False)

        # Sensitivity: <3 rows, constant x, constant y, extreme 1e300, overflowing slope
        assert _covariate_sensitivity([{"x": 1.0, "actual": 2.0}], "x") is None
        assert (
            _covariate_sensitivity(
                [
                    {"x": 0.0, "actual": 1.0},
                    {"x": 0.0, "actual": 2.0},
                    {"x": 0.0, "actual": 3.0},
                ],
                "x",
            )
            is None
        )
        const_y = _covariate_sensitivity(
            [
                {"x": 1.0, "actual": 5.0},
                {"x": 2.0, "actual": 5.0},
                {"x": 3.0, "actual": 5.0},
            ],
            "x",
        )
        assert const_y is not None and const_y["slope"] == 0.0
        zero_y = _covariate_sensitivity(
            [
                {"x": 1.0, "actual": 0.0},
                {"x": 2.0, "actual": 0.0},
                {"x": 3.0, "actual": 0.0},
            ],
            "x",
        )
        assert zero_y is not None and zero_y["slope"] == 0.0

        extreme = _covariate_sensitivity(
            [
                {"x": 1e300, "actual": 2e300},
                {"x": 2e300, "actual": 4e300},
                {"x": 3e300, "actual": 6e300},
            ],
            "x",
        )
        assert extreme is not None
        assert extreme["slope"] == pytest.approx(2.0, rel=1e-6)
        json.dumps(extreme, allow_nan=False)

        # Slope overflows IEEE-754 (dy ~ 1e200, dx ~ 1e-200 -> slope ~ 1e400) -> returns None
        overflow_slope = _covariate_sensitivity(
            [
                {"x": 1e-200, "actual": 1e200},
                {"x": 2e-200, "actual": 2e200},
                {"x": 3e-200, "actual": 3e200},
            ],
            "x",
        )
        assert overflow_slope is None


class TestComputeForecastingBlocksHardening:
    def test_corrupt_and_non_dict_payloads_handled_safely(self) -> None:
        for bad_results, bad_target in (
            (None, "load"),
            ("corrupt", "load"),
            ([], 123),
            (
                {
                    "forecastRows": "not-a-list",
                    "forecastConfig": "not-a-dict",
                    "covariateColumns": "temp_not_a_list",
                },
                "load [kW]",
            ),
            (
                {
                    "forecastRows": [None, 42, "bad"],
                    "forecastConfig": {
                        "covariateColumns": ["", "  ", 123, None, "temp", "temp"]
                    },
                },
                "load",
            ),
        ):
            blocks = compute_forecasting_blocks(bad_results, bad_target)  # type: ignore[arg-type]
            assert len(blocks) == 5
            json.dumps(blocks, allow_nan=False)
            _assert_no_negative_zero(blocks)

    def test_nan_inf_bool_overflow_negzero_and_inverted_quantiles(self) -> None:
        results: dict[str, Any] = {
            "forecastRows": [
                {
                    "t": "r0",
                    "timestamp": "2026-05-01T00:00:00Z",
                    "hour": 0,
                    "day": 0,
                    "actual": -0.0,
                    "forecasted": -0.0,
                    "baseline": -0.0,
                    "error": -1e-9,
                    "p10": 5.0,
                    "p50": 3.0,
                    "p90": 1.0,  # inverted bounds: width 0, coverage 0
                    "temp": 10.0,
                },
                {
                    "t": float("nan"),
                    "timestamp": True,
                    "hour": True,
                    "day": float("inf"),
                    "actual": float("nan"),
                    "forecasted": float("inf"),
                    "baseline": True,
                    "error": float("-inf"),
                    "p10": float("nan"),
                    "p50": 10**400,
                    "p90": False,
                    "temp": float("nan"),
                },
                {
                    "t": "r2",
                    "hour": 1,
                    "day": 10**400,
                    "actual": -1e308,
                    "forecasted": 1e308,  # fc - act overflows to inf
                    "baseline": 1e308,  # base - act overflows to inf
                    "p10": -1e308,
                    "p90": 1e308,  # p90 - p10 overflows to inf
                    "temp": 10**400,
                },
                {
                    "t": "r3",
                    "hour": 2,
                    "actual": 10.0,
                    "forecasted": 10.0,
                    "temp": 20.0,
                },
                {
                    "t": "r4",
                    "hour": 3,
                    "actual": 20.0,
                    "forecasted": 20.0,
                    "temp": 30.0,
                },
            ],
            "forecastConfig": {
                "dataset": "ds",
                "modelId": "m1",
                "artifactSha256": float("nan"),
                "covariateColumns": ["temp"],
            },
        }
        snapshot = copy.deepcopy(results)
        blocks = compute_forecasting_blocks(results, "Load [kWh]")

        # Caller payload was never mutated
        assert results["forecastConfig"]["covariateColumns"] == ["temp"]
        assert len(results["forecastRows"]) == len(snapshot["forecastRows"])

        # Strict JSON serialization and zero -0.0 artifacts across entire output
        serialized = json.dumps(blocks, allow_nan=False)
        assert "NaN" not in serialized and "Infinity" not in serialized
        _assert_no_negative_zero(blocks)

        # Verify missing/NaN rows did NOT fabricate fake 0.0 data points for driver_ranking
        dr = next(b for b in blocks if b["block_id"] == "driver_ranking")
        # Valid (temp, actual) pairs: (10, 0), (20, 10), (30, 20) -> perfect linear r = 1.0
        assert dr["inline_payload"]["features"][0]["importance"] == pytest.approx(1.0)

        # Verify inverted quantile bounds gave width 0.0 and coverage 0.0 (not negative!)
        unc = next(b for b in blocks if b["block_id"] == "uncertainty")
        assert unc["inline_payload"]["summary"]["mean_interval_width"] == 0.0
        assert (
            unc["inline_payload"]["summary"]["coverage_p10_p90"] == 0.5
        )  # r2 in [-1e308, 1e308]

    def test_extreme_1e300_dataset_and_caller_cross_block_isolation(self) -> None:
        cov_list = ["temp", "wind"]
        results: dict[str, Any] = {
            "forecastRows": [
                {
                    "t": f"t{i}",
                    "hour": i % 24,
                    "day": i // 24,
                    "actual": (i + 1) * 1e300,
                    "forecasted": (i + 1) * 1e300,
                    "baseline": (i + 2) * 1e300,
                    "error": 1e300,
                    "p10": i * 1e300,
                    "p50": (i + 1) * 1e300,
                    "p90": (i + 2) * 1e300,
                    "temp": (i + 1) * 2e300,
                    "wind": 5e300,
                }
                for i in range(6)
            ],
            "forecastConfig": {"covariateColumns": cov_list},
        }
        blocks = compute_forecasting_blocks(results, "Power [W]")
        json.dumps(blocks, allow_nan=False)
        _assert_no_negative_zero(blocks)

        res = next(b for b in blocks if b["block_id"] == "residuals")
        assert res["inline_payload"]["summary"]["rmse"] == pytest.approx(1e300)

        dr = next(b for b in blocks if b["block_id"] == "driver_ranking")
        assert dr["inline_payload"]["features"][0] == {
            "feature": "temp",
            "importance": 1.0,
        }

        # Mutate caller list and block[0] provenance -> other blocks unaffected
        cov_list.append("mutated_caller")
        blocks[0]["provenance"]["covariateColumns"].append("mutated_block0")
        assert blocks[1]["provenance"]["covariateColumns"] == ["temp", "wind"]

    def test_seeded_fuzz_probe_guarantees_strict_json_and_immutability(self) -> None:
        rng = random.Random(272)
        poison_values: list[Any] = [
            None,
            True,
            False,
            -0.0,
            0.0,
            1.0,
            -1.5,
            1e-300,
            1e300,
            -1e308,
            1e308,
            float("nan"),
            float("inf"),
            float("-inf"),
            10**400,
            "",
            "abc",
            "12.5",
            {"nested": 1},
            [1, 2],
        ]

        for trial in range(50):
            n_rows = rng.randint(0, 12)
            rows: list[Any] = []
            for _ in range(n_rows):
                if rng.random() < 0.15:
                    rows.append(rng.choice([None, "bad", 123, []]))
                    continue
                row: dict[str, Any] = {
                    "t": rng.choice(poison_values),
                    "timestamp": rng.choice(poison_values),
                    "hour": rng.choice(poison_values + list(range(24))),
                    "day": rng.choice(poison_values),
                    "actual": rng.choice(poison_values),
                    "forecasted": rng.choice(poison_values),
                    "baseline": rng.choice(poison_values),
                    "error": rng.choice(poison_values),
                    "p10": rng.choice(poison_values),
                    "p50": rng.choice(poison_values),
                    "p90": rng.choice(poison_values),
                    "c1": rng.choice(poison_values),
                    "c2": rng.choice(poison_values),
                }
                rows.append(row)

            payload: dict[str, Any] = {
                "forecastRows": rows,
                "forecastConfig": {
                    "dataset": rng.choice(poison_values),
                    "modelId": rng.choice(poison_values),
                    "covariateColumns": ["c1", "c2"],
                },
            }
            cov_before = list(payload["forecastConfig"]["covariateColumns"])
            blocks = compute_forecasting_blocks(payload, f"Target_{trial} [kWh]")

            assert len(blocks) == 5
            assert payload["forecastConfig"]["covariateColumns"] == cov_before
            json.dumps(blocks, allow_nan=False)
            _assert_no_negative_zero(blocks)
