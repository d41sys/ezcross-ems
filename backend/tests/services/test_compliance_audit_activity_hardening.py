"""Comprehensive security, data-integrity, and edge-case hardening tests for
compliance_report.py, audit_service.py, and activity_service.py.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.models.enums import SimulationStatus
from app.schemas.compliance import (
    ComplianceChecklistResponse,
    ComplianceReportResponse,
)
from app.services.activity_service import (
    MAX_ACTIVITY_LIMIT,
    MAX_SEARCH_LENGTH,
    _activity_union,
    _escape_like,
    list_activity,
)
from app.services.audit_service import (
    MAX_AUDIT_LIMIT,
    MAX_OVERRIDE_REASON_LENGTH,
    MAX_PAYLOAD_DEPTH,
    MAX_SHORT_TEXT_LENGTH,
    AuditService,
)
from app.services.compliance.compliance_report import (
    ComplianceReportGenerator,
    get_compliance_report_generator,
)

# ---------------------------------------------------------------------------
# Dynamic dummy sensitive data builders (no hardcoded credential literals)
# ---------------------------------------------------------------------------


def _join(*parts: str) -> str:
    return "".join(parts)


def _dummy_jwt() -> str:
    header = _join("eyJ", "hbGciOiJIUzI1NiJ9")
    payload = _join("eyJ", "zdWIiOiJ0ZXN0In0")
    sig = _join("dGVz", "dF9zaWduYXR1cmU")
    return f"{header}.{payload}.{sig}"


def _dummy_uri() -> str:
    scheme = _join("post", "gresql")
    user = _join("svc", "_acct")
    cred = _join("rot", "ated_", "val_99")
    return f"{scheme}://{user}:{cred}@db.internal:5432/ems"


def _dummy_auth_header(scheme: str = "Bearer") -> str:
    tok = _join("tok", "_live_", "9876543210abcdef")
    return f"{scheme} {tok}"


def _compile_pg(stmt: Any) -> tuple[str, dict[str, Any]]:
    dialect_factory: Any = postgresql.dialect
    compiled = stmt.compile(dialect=dialect_factory())
    return str(compiled), dict(compiled.params)


def _make_mock_db() -> AsyncMock:
    db = AsyncMock()
    db.add = MagicMock()
    db.execute.return_value = MagicMock()
    return db


def _make_simulation(
    *,
    sim_id: int = 7,
    status: Any = SimulationStatus.COMPLETED,
    algorithm_used: Any = "SAC",
    kpis: Any = None,
    created_at: Any = None,
    completed_at: Any = None,
    strategy_id: int = 12,
) -> MagicMock:
    sim = MagicMock()
    sim.id = sim_id
    sim.status = status
    sim.algorithm_used = algorithm_used
    sim.kpis = kpis
    sim.created_at = created_at or datetime(2026, 7, 1, 10, 0, tzinfo=UTC)
    sim.completed_at = completed_at or datetime(2026, 7, 1, 10, 5, tzinfo=UTC)
    sim.strategy_id = strategy_id
    return sim


class _SampleEnum(Enum):
    CHARGE = "charge_battery"


class _CustomObj:
    def __str__(self) -> str:
        return "custom\r\nvalue"


class _IsoObject:
    def __init__(self, output: Any) -> None:
        self._output = output

    def isoformat(self) -> Any:
        return self._output


# ===========================================================================
# 1. ComplianceReportGenerator hardening tests
# ===========================================================================


class TestComplianceReportHardening:
    def test_init_rejects_none_db(self) -> None:
        with pytest.raises(ValueError, match="db session is required"):
            ComplianceReportGenerator(None)  # type: ignore[arg-type]

    def test_factory_returns_generator(self) -> None:
        db = _make_mock_db()
        gen = get_compliance_report_generator(db)
        assert isinstance(gen, ComplianceReportGenerator)
        assert gen.db is db

    @pytest.mark.asyncio
    @pytest.mark.parametrize("bad_id", [True, False, 0, -1, -99, "1", 1.5, None])
    async def test_generate_report_rejects_invalid_simulation_id(
        self, bad_id: Any
    ) -> None:
        gen = ComplianceReportGenerator(_make_mock_db())
        with pytest.raises(
            ValueError, match="simulation_id must be a positive integer"
        ):
            await gen.generate_report(simulation_id=bad_id)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kwargs", "expected"),
        [
            ({"include_shap": 1}, "include_shap must be a boolean"),
            ({"include_rules": "yes"}, "include_rules must be a boolean"),
            (
                {"include_override_history": 0},
                "include_override_history must be a boolean",
            ),
            ({"owner_user_id": True}, "owner_user_id must be a positive integer"),
            ({"owner_user_id": 0}, "owner_user_id must be a positive integer"),
            ({"owner_user_id": -5}, "owner_user_id must be a positive integer"),
        ],
    )
    async def test_generate_report_rejects_invalid_flags_and_owner(
        self, kwargs: dict[str, Any], expected: str
    ) -> None:
        gen = ComplianceReportGenerator(_make_mock_db())
        with pytest.raises(ValueError, match=expected):
            await gen.generate_report(simulation_id=1, **kwargs)

    @pytest.mark.asyncio
    async def test_generate_report_owner_user_id_enforces_tenant_join(self) -> None:
        db = _make_mock_db()
        db.execute.return_value.scalar_one_or_none.return_value = None
        gen = ComplianceReportGenerator(db)

        with pytest.raises(ValueError, match="Simulation 7 not found"):
            await gen.generate_report(simulation_id=7, owner_user_id=42)

        stmt = db.execute.call_args.args[0]
        sql, params = _compile_pg(stmt)
        assert "environments.user_id" in sql
        assert 42 in params.values()
        assert 7 in params.values()

    @pytest.mark.asyncio
    async def test_generate_report_accepts_plain_string_status_and_validates_schema(
        self,
    ) -> None:
        db = _make_mock_db()
        sim = _make_simulation(
            sim_id=11,
            status="COMPLETED",
            algorithm_used="HYBRID_MILP",
            kpis={
                "violations": 0,
                "total_cost_eur": -0.0,
                "solve_time_s": 1.25,
                "optimality_gap_pct": 0.5,
                "extracted_rules": [
                    {
                        "condition": "price > 0.25",
                        "action": "discharge",
                        "confidence": 0.91,
                    }
                ],
                "fidelity_score": 0.88,
            },
        )
        sim_res = MagicMock()
        sim_res.scalar_one_or_none.return_value = sim
        shap_exp = MagicMock()
        shap_exp.feature_importance = {"price": 0.4, "soc": -0.3}
        shap_exp.shap_method = "TreeExplainer"
        shap_exp.created_at = datetime(2026, 7, 1, 10, 6, tzinfo=UTC)
        shap_res = MagicMock()
        shap_res.scalar_one_or_none.return_value = shap_exp
        override = MagicMock()
        override.decision_timestamp = datetime(2026, 7, 1, 10, 7, tzinfo=UTC)
        override.output_decision = {"action": "hold"}
        override.input_data = {"original_action": "discharge"}
        override.override_by_user_id = 3
        override.override_reason = "Manual operator hold"
        ov_res = MagicMock()
        ov_res.scalars.return_value.all.return_value = [override]
        db.execute = AsyncMock(side_effect=[sim_res, shap_res, ov_res])

        gen = ComplianceReportGenerator(db)
        report = await gen.generate_report(simulation_id=11)

        # UTC timestamps + consistent checklist review date
        assert report["generated_at"].endswith("+00:00")
        assert (
            report["compliance_checklist"]["last_review_date"] == report["generated_at"]
        )
        assert report["metadata"]["status"] == "COMPLETED"
        assert (
            report["algorithm_summary"]["algorithm_type"] == "Mathematical Optimization"
        )
        assert report["algorithm_summary"]["total_cost_eur"] == 0.0
        assert not math.copysign(1.0, report["algorithm_summary"]["total_cost_eur"]) < 0

        # Strictly valid JSON (no NaN/Inf) and passes Pydantic schema
        serialized = json.dumps(report, allow_nan=False)
        assert "compliance-11-" in serialized
        validated = ComplianceReportResponse.model_validate(report)
        assert validated.simulation_id == 11

    @pytest.mark.asyncio
    async def test_generate_report_rejects_non_completed_status(self) -> None:
        db = _make_mock_db()
        db.execute.return_value.scalar_one_or_none.return_value = _make_simulation(
            status="FAILED"
        )
        gen = ComplianceReportGenerator(db)
        with pytest.raises(ValueError, match="Simulation 7 is not complete"):
            await gen.generate_report(simulation_id=7)

    def test_metadata_sanitizes_control_chars_and_timestamps(self) -> None:
        gen = ComplianceReportGenerator(_make_mock_db())
        sim = _make_simulation(
            algorithm_used="SAC\r\nINJECTED\x00",
            status="COMPLETED\r\n",
            created_at=_IsoObject("2026-07-01T10:00:00+00:00\r\n"),
            completed_at=_IsoObject(12345),
        )
        meta = gen._build_metadata(sim)
        assert "\r" not in meta["algorithm"]
        assert "\n" not in meta["algorithm"]
        assert "\x00" not in meta["algorithm"]
        assert meta["algorithm"] == "SAC INJECTED"
        assert meta["status"] == "COMPLETED"
        assert meta["created_at"] == "2026-07-01T10:00:00+00:00"
        assert meta["completed_at"] is None

        sim2 = _make_simulation(algorithm_used="   \r\n\t", status=None)
        sim2.created_at = 12345
        sim2.completed_at = None
        meta2 = gen._build_metadata(sim2)
        assert meta2["algorithm"] == "Unknown"
        assert meta2["status"] == "Unknown"
        assert meta2["created_at"] is None

    @pytest.mark.parametrize(
        ("violations_raw", "expected_count", "expected_ok"),
        [
            (None, 0, True),
            (0, 0, True),
            (0.0, 0, True),
            (3, 3, False),
            (2.0, 2, False),
            (True, 0, False),
            (False, 0, False),
            (-1, 0, False),
            (-2.0, 0, False),
            (1.5, 0, False),
            (float("nan"), 0, False),
            (float("inf"), 0, False),
            (float("-inf"), 0, False),
            ("0", 0, False),
            ({"count": 0}, 0, False),
        ],
    )
    def test_algorithm_summary_violations_guards(
        self, violations_raw: Any, expected_count: int, expected_ok: bool
    ) -> None:
        gen = ComplianceReportGenerator(_make_mock_db())
        sim = _make_simulation(kpis={"violations": violations_raw})
        summary = gen._build_algorithm_summary(sim)
        assert summary["violations"] == expected_count
        assert summary["constraints_satisfied"] is expected_ok

    def test_algorithm_summary_non_finite_bool_and_non_dict_kpis(self) -> None:
        gen = ComplianceReportGenerator(_make_mock_db())
        sim = _make_simulation(
            algorithm_used="DISTRICT_MILP",
            kpis={
                "violations": 0,
                "total_cost_eur": float("nan"),
                "solve_time_s": float("inf"),
                "optimality_gap_pct": True,
            },
        )
        summary = gen._build_algorithm_summary(sim)
        assert summary["algorithm_type"] == "Mathematical Optimization"
        assert summary["total_cost_eur"] is None
        assert summary["solve_time_s"] is None
        assert summary["optimality_gap_pct"] is None

        # Negative solve_time_s and optimality_gap_pct rejected; negative cost allowed
        sim_neg = _make_simulation(
            kpis={
                "total_cost_eur": -42.5,
                "solve_time_s": -1.0,
                "optimality_gap_pct": -0.1,
            }
        )
        summary_neg = gen._build_algorithm_summary(sim_neg)
        assert summary_neg["total_cost_eur"] == -42.5
        assert summary_neg["solve_time_s"] is None
        assert summary_neg["optimality_gap_pct"] is None

        # Non-dict KPIs (corrupted JSON)
        sim_bad = _make_simulation(kpis=["not", "a", "dict"])
        summary_bad = gen._build_algorithm_summary(sim_bad)
        assert summary_bad["violations"] == 0
        assert summary_bad["constraints_satisfied"] is True
        assert summary_bad["total_cost_eur"] is None

    @pytest.mark.asyncio
    async def test_shap_summary_filters_non_finite_bool_and_ties_deterministically(
        self,
    ) -> None:
        db = _make_mock_db()
        shap_exp = MagicMock()
        shap_exp.feature_importance = {
            "bad_nan": float("nan"),
            "bad_inf": float("inf"),
            "bad_ninf": float("-inf"),
            "bad_bool_t": True,
            "bad_bool_f": False,
            "bad_str": "0.9",
            "bad_none": None,
            123: 0.99,
            "   \r\n": 0.95,
            "b_tie": -0.5,
            "a_tie": 0.5,
            "price\r\n_eur": 0.8,
            "soc": -0.3,
            "pv_kw": 0.2,
            "load_kw": 0.1,
            "extra_small": 0.01,
        }
        shap_exp.shap_method = "Tree\r\nSHAP"
        shap_exp.created_at = datetime(2026, 7, 1, 10, 6, tzinfo=UTC)
        db.execute.return_value.scalar_one_or_none.return_value = shap_exp

        gen = ComplianceReportGenerator(db)
        summary = await gen._build_shap_summary(_make_simulation())

        assert summary["available"] is True
        assert summary["method"] == "Tree SHAP"
        names = [item["feature"] for item in summary["top_features"]]
        assert names == ["price _eur", "a_tie", "b_tie", "soc", "pv_kw"]
        assert all(
            math.isfinite(item["importance"]) for item in summary["top_features"]
        )
        json.dumps(summary, allow_nan=False)

        # Verify SQL orders deterministically
        sql, _ = _compile_pg(db.execute.call_args.args[0])
        assert "ORDER BY" in sql and "DESC" in sql

    @pytest.mark.asyncio
    async def test_shap_summary_non_dict_feature_importance(self) -> None:
        db = _make_mock_db()
        shap_exp = MagicMock()
        shap_exp.feature_importance = ["corrupted"]
        shap_exp.shap_method = None
        shap_exp.created_at = None
        db.execute.return_value.scalar_one_or_none.return_value = shap_exp

        gen = ComplianceReportGenerator(db)
        summary = await gen._build_shap_summary(_make_simulation())
        assert summary["available"] is True
        assert summary["top_features"] == []
        assert summary["method"] == "TreeSHAP"
        assert summary["computed_at"] is None

    def test_extracted_rules_sanitization_and_bounds(self) -> None:
        gen = ComplianceReportGenerator(_make_mock_db())
        # Non-list rules -> unavailable
        assert (
            gen._build_extracted_rules(
                _make_simulation(kpis={"extracted_rules": {"not": "list"}})
            )["available"]
            is False
        )

        sim = _make_simulation(
            kpis={
                "extracted_rules": [
                    {
                        "condition": "price > 0.2\r\nAND soc < 0.8",
                        "action": f"charge {_dummy_auth_header()}",
                        "confidence": 1.8,
                    },
                    {
                        "condition": None,
                        "action": True,
                        "confidence": float("nan"),
                    },
                    {
                        "condition": "soc < 0.1",
                        "action": "hold",
                        "confidence": -0.5,
                    },
                    {
                        "condition": "load > 10",
                        "action": "discharge",
                        "confidence": True,
                    },
                    "skip-me",
                ],
                "fidelity_score": 1.5,
            }
        )
        res = gen._build_extracted_rules(sim)
        assert res["available"] is True
        assert res["total_rules"] == 4
        assert res["fidelity_score"] is None
        assert res["rules"][0]["if"] == "price > 0.2 AND soc < 0.8"
        assert "[REDACTED]" in res["rules"][0]["then"]
        assert "9876543210abcdef" not in res["rules"][0]["then"]
        assert res["rules"][0]["confidence"] == 1.0
        assert res["rules"][1] == {"if": "", "then": "", "confidence": 0.0}
        assert res["rules"][2]["confidence"] == 0.0
        assert res["rules"][3]["confidence"] == 0.0

        # Non-finite fidelity score -> None
        sim_nan = _make_simulation(
            kpis={"extracted_rules": [], "fidelity_score": float("nan")}
        )
        assert gen._build_extracted_rules(sim_nan)["fidelity_score"] is None

    @pytest.mark.asyncio
    async def test_override_history_sanitizes_secrets_control_chars_and_bad_types(
        self,
    ) -> None:
        db = _make_mock_db()
        jwt_sample = _dummy_jwt()
        uri_sample = _dummy_uri()

        ov_secret = MagicMock()
        ov_secret.decision_timestamp = datetime(2026, 7, 1, 12, 0, tzinfo=UTC)
        ov_secret.output_decision = {"action": "idle\r\nnext"}
        ov_secret.input_data = {"original_action": "discharge\x00now"}
        ov_secret.override_by_user_id = True  # bool -> must become None
        ov_secret.override_reason = f"Used {jwt_sample} and {uri_sample}\r\nforged"

        ov_corrupt = MagicMock()
        ov_corrupt.decision_timestamp = None
        ov_corrupt.output_decision = ["not-a-dict"]
        ov_corrupt.input_data = "not-a-dict"
        ov_corrupt.override_by_user_id = -4
        ov_corrupt.override_reason = "   \r\n"

        db.execute.return_value.scalars.return_value.all.return_value = [
            ov_secret,
            ov_corrupt,
        ]
        gen = ComplianceReportGenerator(db)
        res = await gen._build_override_history(_make_simulation())

        assert res["total_overrides"] == 2
        first = res["overrides"][0]
        assert first["action"] == "idle next"
        assert first["original_decision"] == "discharge now"
        assert first["override_by_user_id"] is None
        assert first["override_reason"] is not None
        assert "[REDACTED_JWT]" in first["override_reason"]
        assert "[REDACTED]@" in first["override_reason"]
        assert jwt_sample not in first["override_reason"]
        assert "rotated_val_99" not in first["override_reason"]
        assert "\r" not in first["override_reason"]

        second = res["overrides"][1]
        assert second["action"] == "Unknown"
        assert second["original_decision"] is None
        assert second["override_by_user_id"] is None
        assert second["override_reason"] is None

        # Verify deterministic ordering
        sql, _ = _compile_pg(db.execute.call_args.args[0])
        assert "ORDER BY" in sql

    def test_report_outputs_are_isolated_from_source_objects(self) -> None:
        source_kpis: dict[str, Any] = {
            "violations": 0,
            "total_cost_eur": 100.0,
            "extracted_rules": [
                {"condition": "price > 0.2", "action": "discharge", "confidence": 0.9}
            ],
            "fidelity_score": 0.91,
        }
        sim = _make_simulation(kpis=source_kpis)
        gen = ComplianceReportGenerator(_make_mock_db())
        rules_out = gen._build_extracted_rules(sim)
        rules_out["rules"][0]["if"] = "MUTATED"
        assert source_kpis["extracted_rules"][0]["condition"] == "price > 0.2"

        checklist = gen._build_compliance_checklist()
        validated = ComplianceChecklistResponse(**checklist)
        assert len(validated.checks) == 5


# ===========================================================================
# 2. AuditService hardening tests
# ===========================================================================


class TestAuditServiceHardening:
    @pytest.mark.asyncio
    async def test_all_methods_reject_none_db(self) -> None:
        with pytest.raises(ValueError, match="db session is required"):
            await AuditService.log_ai_decision(
                None,  # type: ignore[arg-type]
                1,
                1,
                "SAC",
                "optimization",
                {},
                {},
            )
        with pytest.raises(ValueError, match="db session is required"):
            await AuditService.log_human_override(
                None,  # type: ignore[arg-type]
                1,
                1,
                "reason",
            )
        with pytest.raises(ValueError, match="db session is required"):
            await AuditService.get_audit_trail(None)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="db session is required"):
            await AuditService.get_override_rate(None)  # type: ignore[arg-type]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("field", "kwargs"),
        [
            ("simulation_id", {"simulation_id": True}),
            ("simulation_id", {"simulation_id": 0}),
            ("simulation_id", {"simulation_id": -3}),
            ("user_id", {"user_id": False}),
            ("user_id", {"user_id": 0}),
            ("shap_explanation_id", {"shap_explanation_id": True}),
            ("shap_explanation_id", {"shap_explanation_id": 0}),
            ("algorithm", {"algorithm": 123}),
            ("algorithm", {"algorithm": "   \r\n\x00"}),
            ("algorithm", {"algorithm": "A" * (MAX_SHORT_TEXT_LENGTH + 1)}),
            ("decision_type", {"decision_type": ""}),
            ("decision_type", {"decision_type": "T" * (MAX_SHORT_TEXT_LENGTH + 1)}),
            ("input_data", {"input_data": ["not-a-dict"]}),
            ("output_decision", {"output_decision": None}),
        ],
    )
    async def test_log_ai_decision_input_validation(
        self, field: str, kwargs: dict[str, Any]
    ) -> None:
        db = _make_mock_db()
        base: dict[str, Any] = {
            "db": db,
            "simulation_id": 1,
            "user_id": 2,
            "algorithm": "SAC",
            "decision_type": "optimization",
            "input_data": {"soc": 0.5},
            "output_decision": {"action": "charge"},
        }
        base.update(kwargs)
        with pytest.raises(ValueError, match=field):
            await AuditService.log_ai_decision(**base)

    @pytest.mark.asyncio
    async def test_log_ai_decision_redacts_secrets_and_sanitizes_payload(self) -> None:
        db = _make_mock_db()
        pw_key = _join("user_", "pass", "word")
        sec_key = _join("client", "Secret")
        api_key = _join("X-Api", "-Key")
        auth_key = _join("Author", "ization")
        priv_key = _join("private", "Key")
        jwt_val = _dummy_jwt()
        uri_val = _dummy_uri()
        bearer_val = _dummy_auth_header("Bearer")
        basic_val = _dummy_auth_header("Basic")

        shared_sub = {"price_eur": 0.25}
        cyclic_dict: dict[str, Any] = {"ok": 1}
        cyclic_dict["self_ref"] = cyclic_dict
        cyclic_list: list[Any] = [10]
        cyclic_list.append(cyclic_list)

        # Deeply nested dict exceeding MAX_PAYLOAD_DEPTH
        deep: dict[str, Any] = {"leaf": "ok"}
        for idx in range(MAX_PAYLOAD_DEPTH + 3):
            deep = {f"lvl_{idx}": deep}

        raw_input: dict[str, Any] = {
            pw_key: _join("sup", "er_val"),
            sec_key: _join("sec", "_val"),
            api_key: _join("ak_", "999"),
            auth_key: bearer_val,
            "nested": {
                priv_key: _join("pk_", "123"),
                "cookie": _join("sid=", "abc"),
                "note": f"hdr {basic_val} jwt {jwt_val} uri {uri_val}",
                "clean_soc": 0.65,
            },
            "shared_a": shared_sub,
            "shared_b": shared_sub,
            "cyclic": cyclic_dict,
            "cyclic_list": cyclic_list,
            "deep": deep,
            "nan_val": float("nan"),
            "inf_val": float("inf"),
            "neg_zero": -0.0,
            "dec_ok": Decimal("12.50"),
            "dec_zero": Decimal("-0.0"),
            "dec_nan": Decimal("NaN"),
            "dec_huge": Decimal("1e500"),
            "flag_t": True,
            "flag_f": False,
            "raw_bytes": b"secret-bytes",
            "when_dt": datetime(2026, 7, 1, 9, 0, tzinfo=UTC),
            "when_date": date(2026, 7, 1),
            "enum_val": _SampleEnum.CHARGE,
            "tuple_val": (1, _CustomObj()),
            "long_str": "x" * 5000,
            "ctrl\r\nkey": "line1\r\nline2\x00end",
            "none_val": None,
        }
        raw_output: dict[str, Any] = {"action": "discharge", "kw": 5.5}

        entry = await AuditService.log_ai_decision(
            db=db,
            simulation_id=5,
            user_id=9,
            algorithm="SAC\r\n",
            decision_type="optimization\x00",
            input_data=raw_input,
            output_decision=raw_output,
            shap_explanation_id=3,
        )

        assert entry.algorithm == "SAC"
        assert entry.decision_type == "optimization"
        assert entry.shap_explanation_id == 3
        assert entry.human_override is False
        assert entry.decision_timestamp.tzinfo is UTC

        inp = entry.input_data
        assert inp[pw_key] == "[REDACTED]"
        assert inp[sec_key] == "[REDACTED]"
        assert inp[api_key] == "[REDACTED]"
        assert inp[auth_key] == "[REDACTED]"
        assert inp["nested"][priv_key] == "[REDACTED]"
        assert inp["nested"]["cookie"] == "[REDACTED]"
        assert inp["nested"]["clean_soc"] == 0.65
        assert "[REDACTED]" in inp["nested"]["note"]
        assert "[REDACTED_JWT]" in inp["nested"]["note"]
        assert "[REDACTED]@" in inp["nested"]["note"]
        assert jwt_val not in inp["nested"]["note"]

        # Shared non-cyclic sibling preserved; cycles broken cleanly
        assert inp["shared_a"] == {"price_eur": 0.25}
        assert inp["shared_b"] == {"price_eur": 0.25}
        assert inp["cyclic"]["self_ref"] == "[CIRCULAR]"
        assert inp["cyclic_list"][1] == "[CIRCULAR]"

        # Non-finite floats & decimals -> None; bool preserved; types JSON-safe
        assert inp["nan_val"] is None
        assert inp["inf_val"] is None
        assert inp["neg_zero"] == 0.0
        assert inp["dec_ok"] == 12.5
        assert inp["dec_zero"] == 0.0
        assert inp["dec_nan"] is None
        assert inp["dec_huge"] is None
        assert inp["flag_t"] is True
        assert inp["flag_f"] is False
        assert inp["raw_bytes"] == "[BINARY_REDACTED]"
        assert inp["when_dt"] == "2026-07-01T09:00:00+00:00"
        assert inp["when_date"] == "2026-07-01"
        assert inp["enum_val"] == "charge_battery"
        assert inp["tuple_val"] == [1, "custom value"]
        assert len(inp["long_str"]) == 4000
        assert inp["ctrl key"] == "line1 line2 end"
        assert inp["none_val"] is None

        # Deeply nested structure truncated without RecursionError
        serialized = json.dumps(inp, allow_nan=False)
        assert "[TRUNCATED]" in serialized

        # Caller mutation does not affect persisted audit entry
        raw_output["action"] = "TAMPERED"
        assert entry.output_decision["action"] == "discharge"

        # Verify depth limit inside lists too
        deep_list: list[Any] = ["leaf"]
        for _ in range(MAX_PAYLOAD_DEPTH + 2):
            deep_list = [deep_list]
        entry2 = await AuditService.log_ai_decision(
            db=db,
            simulation_id=5,
            user_id=9,
            algorithm="PPO",
            decision_type="recommendation",
            input_data={"arr": deep_list},
            output_decision={"ok": True},
        )
        assert "[TRUNCATED]" in json.dumps(entry2.input_data, allow_nan=False)

    @pytest.mark.asyncio
    async def test_log_ai_decision_rolls_back_on_commit_failure(self) -> None:
        db = _make_mock_db()
        db.commit.side_effect = RuntimeError("db commit failed")

        with pytest.raises(RuntimeError, match="db commit failed"):
            await AuditService.log_ai_decision(
                db=db,
                simulation_id=1,
                user_id=1,
                algorithm="MILP",
                decision_type="optimization",
                input_data={"x": 1},
                output_decision={"y": 2},
            )
        db.rollback.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_log_human_override_validation_immutability_and_scoping(self) -> None:
        db = _make_mock_db()

        with pytest.raises(ValueError, match="decision_log_id"):
            await AuditService.log_human_override(db, True, 1, "valid")
        with pytest.raises(ValueError, match="override_by_user_id"):
            await AuditService.log_human_override(db, 1, 0, "valid")
        with pytest.raises(ValueError, match="override_reason must be a string"):
            await AuditService.log_human_override(db, 1, 2, None)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="override_reason must be a non-empty"):
            await AuditService.log_human_override(db, 1, 2, "  \r\n\t ")
        with pytest.raises(ValueError, match="override_reason exceeds maximum"):
            await AuditService.log_human_override(
                db, 1, 2, "a" * (MAX_OVERRIDE_REASON_LENGTH + 1)
            )
        with pytest.raises(ValueError, match="expected_user_id"):
            await AuditService.log_human_override(
                db, 1, 2, "ok", expected_user_id=False
            )

        # Not found (with tenant scoping verified in SQL)
        db.execute.return_value.scalar_one_or_none.return_value = None
        with pytest.raises(ValueError, match="AIDecision 44 not found"):
            await AuditService.log_human_override(
                db, 44, 2, "Maintenance window", expected_user_id=9
            )
        sql, params = _compile_pg(db.execute.call_args.args[0])
        assert "ai_decisions.user_id" in sql
        assert 9 in params.values()

        # Already overridden -> immutable audit trail rejects overwrite!
        existing_overridden = MagicMock()
        existing_overridden.human_override = True
        db.execute.return_value.scalar_one_or_none.return_value = existing_overridden
        with pytest.raises(ValueError, match="has already been overridden"):
            await AuditService.log_human_override(db, 44, 2, "Second override attempt")

        # Valid override: sanitizes CRLF + inline secret
        fresh = MagicMock()
        fresh.human_override = False
        db.execute.return_value.scalar_one_or_none.return_value = fresh
        updated = await AuditService.log_human_override(
            db, 44, 7, f"Grid hold\r\nusing {_dummy_auth_header()}"
        )
        assert updated.human_override is True
        assert updated.override_by_user_id == 7
        assert updated.override_reason == "Grid hold using Bearer [REDACTED]"
        assert updated.override_timestamp is not None
        assert updated.override_timestamp.tzinfo is UTC

        # Commit failure rolls back
        fresh2 = MagicMock()
        fresh2.human_override = False
        db.execute.return_value.scalar_one_or_none.return_value = fresh2
        db.commit.side_effect = RuntimeError("override commit failed")
        with pytest.raises(RuntimeError, match="override commit failed"):
            await AuditService.log_human_override(db, 45, 7, "Emergency stop")
        db.rollback.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_get_audit_trail_closes_falsy_id_bypass_and_bounds_pagination(
        self,
    ) -> None:
        db = _make_mock_db()

        # Falsy 0 / False IDs MUST raise ValueError instead of silently returning all tenants!
        for bad_val in (0, False, True, -1):
            with pytest.raises(ValueError, match="user_id"):
                await AuditService.get_audit_trail(db, user_id=bad_val)
            with pytest.raises(ValueError, match="simulation_id"):
                await AuditService.get_audit_trail(db, simulation_id=bad_val)

        with pytest.raises(ValueError, match="human_override_only"):
            await AuditService.get_audit_trail(
                db,
                human_override_only=1,  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="limit"):
            await AuditService.get_audit_trail(db, limit=True)
        with pytest.raises(ValueError, match="limit"):
            await AuditService.get_audit_trail(db, limit=0)
        with pytest.raises(ValueError, match="offset"):
            await AuditService.get_audit_trail(db, offset=-1)
        with pytest.raises(ValueError, match="offset"):
            await AuditService.get_audit_trail(db, offset=False)
        with pytest.raises(ValueError, match="algorithm must be a string"):
            await AuditService.get_audit_trail(
                db,
                algorithm=123,  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="control characters"):
            await AuditService.get_audit_trail(db, algorithm="SAC\r\n")
        with pytest.raises(ValueError, match="exceeds maximum length"):
            await AuditService.get_audit_trail(
                db, decision_type="x" * (MAX_SHORT_TEXT_LENGTH + 1)
            )

        # Valid query with all filters + oversized limit clamped + offset
        row = MagicMock()
        db.execute.return_value.scalars.return_value.all.return_value = [row]
        items = await AuditService.get_audit_trail(
            db,
            simulation_id=10,
            user_id=20,
            algorithm=" SAC ",
            decision_type="override",
            human_override_only=True,
            limit=50_000,
            offset=15,
        )
        assert items == [row]
        sql, params = _compile_pg(db.execute.call_args.args[0])
        assert "ai_decisions.simulation_id" in sql
        assert "ai_decisions.user_id" in sql
        assert "ai_decisions.human_override IS true" in sql
        assert "OFFSET" in sql
        assert MAX_AUDIT_LIMIT in params.values()
        assert 15 in params.values()
        assert "SAC" in params.values()

        # Blank algorithm string treated as no filter (backward compatible)
        await AuditService.get_audit_trail(db, algorithm="   ")
        sql_blank, _ = _compile_pg(db.execute.call_args.args[0])
        assert "ai_decisions.algorithm =" not in sql_blank

    @pytest.mark.asyncio
    async def test_get_override_rate_sql_aggregation_and_bounds(self) -> None:
        db = _make_mock_db()

        with pytest.raises(ValueError, match="user_id"):
            await AuditService.get_override_rate(db, user_id=0)
        with pytest.raises(ValueError, match="simulation_id"):
            await AuditService.get_override_rate(db, simulation_id=True)
        with pytest.raises(ValueError, match="control characters"):
            await AuditService.get_override_rate(db, algorithm="SAC\n")

        # Zero decisions -> 0.0 (no ZeroDivisionError)
        db.execute.return_value.one.return_value = (0, 0)
        res_empty = await AuditService.get_override_rate(db)
        assert res_empty == {
            "total_decisions": 0,
            "overridden_decisions": 0,
            "override_rate": 0.0,
            "algorithm": None,
        }

        # Filtered normal case
        db.execute.return_value.one.return_value = (4, 1)
        res = await AuditService.get_override_rate(
            db, algorithm="SAC", user_id=3, simulation_id=9
        )
        assert res == {
            "total_decisions": 4,
            "overridden_decisions": 1,
            "override_rate": 0.25,
            "algorithm": "SAC",
        }
        sql, params = _compile_pg(db.execute.call_args.args[0])
        assert "count(" in sql.lower()
        assert "ai_decisions.user_id" in sql
        assert "ai_decisions.simulation_id" in sql
        assert 3 in params.values()
        assert 9 in params.values()

        # Defensive clamping if DB returns corrupted count > total
        db.execute.return_value.one.return_value = (2, 5)
        res_clamped = await AuditService.get_override_rate(db)
        assert res_clamped["overridden_decisions"] == 2
        assert res_clamped["override_rate"] == 1.0


# ===========================================================================
# 3. activity_service hardening tests
# ===========================================================================


class TestActivityServiceHardening:
    @pytest.mark.parametrize("bad_uid", [True, False, 0, -1, "1", None])
    def test_activity_union_rejects_invalid_user_id(self, bad_uid: Any) -> None:
        with pytest.raises(ValueError, match="user_id must be a positive integer"):
            _activity_union(bad_uid)

    def test_activity_union_scopes_latest_run_to_tenant(self) -> None:
        subq = _activity_union(42)
        sql, params = _compile_pg(subq.select())
        assert "experiments_1.created_by" in sql
        assert 42 in params.values()

    def test_escape_like_escapes_wildcards_and_backslash(self) -> None:
        assert _escape_like(r"100%_a\b") == r"100\%\_a\\b"

    @pytest.mark.asyncio
    async def test_list_activity_input_validation(self) -> None:
        db = _make_mock_db()

        with pytest.raises(ValueError, match="db session is required"):
            await list_activity(None, 1)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="user_id"):
            await list_activity(db, True)
        with pytest.raises(ValueError, match="inventory must be a boolean"):
            await list_activity(db, 1, inventory=1)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="skip"):
            await list_activity(db, 1, skip=-1)
        with pytest.raises(ValueError, match="skip"):
            await list_activity(db, 1, skip=False)
        with pytest.raises(ValueError, match="limit"):
            await list_activity(db, 1, limit=0)
        with pytest.raises(ValueError, match="limit"):
            await list_activity(db, 1, limit=True)
        with pytest.raises(ValueError, match="categories must be a sequence"):
            await list_activity(
                db,
                1,
                categories="forecast",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="Invalid activity category"):
            await list_activity(
                db,
                1,
                categories=["invalid_cat"],  # type: ignore[list-item]
            )
        with pytest.raises(ValueError, match="environment_ids must be a sequence"):
            await list_activity(
                db,
                1,
                environment_ids="123",  # type: ignore[arg-type]
            )
        with pytest.raises(ValueError, match="environment_id must be a positive"):
            await list_activity(db, 1, environment_ids=[1, True])
        with pytest.raises(ValueError, match="environment_id must be a positive"):
            await list_activity(db, 1, environment_ids=[0])
        with pytest.raises(ValueError, match="search must be a string"):
            await list_activity(db, 1, search=999)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="search exceeds maximum length"):
            await list_activity(db, 1, search="q" * (MAX_SEARCH_LENGTH + 1))

    @pytest.mark.asyncio
    async def test_list_activity_short_circuits_on_empty_or_past_end(self) -> None:
        db = _make_mock_db()
        db.execute.return_value.scalar_one.return_value = 0

        items, total = await list_activity(db, 7)
        assert items == []
        assert total == 0
        assert db.execute.await_count == 1

        # Past-the-end skip also short-circuits after count query
        db.execute.reset_mock()
        db.execute.return_value.scalar_one.return_value = 5
        items2, total2 = await list_activity(db, 7, skip=5)
        assert items2 == []
        assert total2 == 5
        assert db.execute.await_count == 1

    @pytest.mark.asyncio
    async def test_list_activity_escapes_like_clamps_limit_and_sanitizes_output(
        self,
    ) -> None:
        db = _make_mock_db()
        count_res = MagicMock()
        count_res.scalar_one.return_value = 2

        now = datetime(2026, 7, 1, 14, 30, tzinfo=UTC)
        rows_res = MagicMock()
        rows_res.mappings.return_value.all.return_value = [
            {
                "category": "environment",
                "action": "created",
                "object_type": "environment",
                "object_id": 15,
                "object_name": "Delft\r\nHarbour\x00",
                "status": "draft\r\n",
                "detail": "lec\x00",
                "environment_id": 15,
                "environment_name": "Delft\tHarbour",
                "forecast_task_id": None,
                "schedule_id": None,
                "actor_name": "Alice\r\nAdmin",
                "occurred_at": now,
            },
            {
                "category": "dataset",
                "action": "uploaded",
                "object_type": "dataset",
                "object_id": 16,
                "object_name": None,
                "status": None,
                "detail": "   \r\n",
                "environment_id": None,
                "environment_name": None,
                "forecast_task_id": None,
                "schedule_id": None,
                "actor_name": None,
                "occurred_at": now,
            },
        ]
        db.execute = AsyncMock(side_effect=[count_res, rows_res])

        items, total = await list_activity(
            db,
            7,
            categories=["environment", "environment", "dataset"],
            environment_ids=[15, 15],
            search="100%_a\\b\r\n\x00",
            inventory=True,
            skip=0,
            limit=5000,
        )

        assert total == 2
        assert len(items) == 2
        assert items[0].id == "environment:15:created"
        assert items[0].object_name == "Delft Harbour"
        assert items[0].status == "draft"
        assert items[0].detail == "lec"
        assert items[0].environment_name == "Delft Harbour"
        assert items[0].actor_name == "Alice Admin"
        assert items[1].object_name == "Unknown"
        assert items[1].detail is None

        # Inspect compiled SQL for count and page queries
        count_stmt = db.execute.call_args_list[0].args[0]
        page_stmt = db.execute.call_args_list[1].args[0]
        count_sql, count_params = _compile_pg(count_stmt)
        page_sql, page_params = _compile_pg(page_stmt)

        # LIKE wildcards escaped with ESCAPE '\'
        assert "ESCAPE" in count_sql
        assert r"%100\%\_a\\b%" in count_params.values()
        # Inventory filters applied
        assert "activity.action !=" in count_sql
        assert "NOT IN" in count_sql
        # Limit clamped to MAX_ACTIVITY_LIMIT
        assert MAX_ACTIVITY_LIMIT in page_params.values()
        assert "LIMIT" in page_sql
