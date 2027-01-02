"""Boundary and finite-float hardening tests for the 9 batch-2 Pydantic v2 schemas.

Covers:
- app.schemas.agent
- app.schemas.forecast_task
- app.schemas.auth
- app.schemas.activity
- app.schemas.environment_run
- app.schemas.llm_settings
- app.schemas.models
- app.schemas.notification
- app.schemas.pagination
"""

from __future__ import annotations

import inspect
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from app.models.enums import SimulationStatus
from app.schemas import (
    activity,
    agent,
    auth,
    environment_run,
    forecast_task,
    llm_settings,
    models,
    notification,
    pagination,
)

ALL_SCHEMA_MODULES = (
    agent,
    forecast_task,
    auth,
    activity,
    environment_run,
    llm_settings,
    models,
    notification,
    pagination,
)

NON_FINITE_FLOATS = (float("nan"), float("inf"), float("-inf"))
NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=UTC)


def _deep_nested_payload(depth: int, leaf: Any) -> dict[str, Any]:
    """Build a deeply nested dict iteratively (recursion-safe)."""
    node: Any = leaf
    for _ in range(depth):
        node = {"next": [node]}
    return {"root": node}


def _valid_session_entry(**overrides: Any) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "type": "message",
        "id": "session-1:1",
        "parentId": None,
        "timestamp": "2026-06-01T12:00:00Z",
        "message": {"role": "user", "content": "hello"},
    }
    entry.update(overrides)
    return entry


# ── Module-wide invariants ────────────────────────────────────────────────────


class TestModuleWideInvariants:
    def test_every_basemodel_disallows_inf_nan(self) -> None:
        checked = 0
        for mod in ALL_SCHEMA_MODULES:
            for name, obj in inspect.getmembers(mod, inspect.isclass):
                if (
                    issubclass(obj, BaseModel)
                    and obj is not BaseModel
                    and obj.__module__ == mod.__name__
                ):
                    checked += 1
                    assert obj.model_config.get("allow_inf_nan") is False, (
                        f"{mod.__name__}.{name} must set allow_inf_nan=False"
                    )
        assert checked >= 60

    def test_no_noqa_comments_in_target_schemas(self) -> None:
        for mod in ALL_SCHEMA_MODULES:
            source = Path(inspect.getfile(mod)).read_text(encoding="utf-8")
            assert "# noqa" not in source, f"Found # noqa in {mod.__name__}"


# ── app.schemas.agent ─────────────────────────────────────────────────────────


class TestAgentSchemas:
    def test_experiment_intent_and_messages_reject_blank(self) -> None:
        assert agent.ExperimentIntent(text="Run forecast").text == "Run forecast"
        assert agent.MessageCreate(content="Hello").content == "Hello"
        assert agent.ConversationCreate().title == "New conversation"
        assert agent.ConversationUpdate(archived=True).title is None

        for blank in ("", "   ", "\t\n"):
            with pytest.raises(ValidationError):
                agent.ExperimentIntent(text=blank)
            with pytest.raises(ValidationError):
                agent.MessageCreate(content=blank)
            with pytest.raises(ValidationError):
                agent.ConversationCreate(title=blank)
            with pytest.raises(ValidationError):
                agent.ConversationUpdate(title=blank)
            with pytest.raises(ValidationError):
                agent.PlanApproveRequest(plan_version=1, plan_hash=blank)
            with pytest.raises(ValidationError):
                agent.InputCard(field=blank, value=1)

    @pytest.mark.parametrize("bad_float", NON_FINITE_FLOATS)
    def test_input_card_rejects_non_finite_scalar_and_nested(
        self, bad_float: float
    ) -> None:
        with pytest.raises(ValidationError):
            agent.InputCard(field="threshold", value=bad_float)
        with pytest.raises(ValidationError):
            agent.InputCard(field="cfg", value={"nested": [{"val": bad_float}]})
        with pytest.raises(ValidationError):
            agent.InputCard(field="cfg", value={bad_float: "bad-key"})
        with pytest.raises(ValidationError):
            agent.InputCard(field="cfg", value=(1.0, (bad_float,)))
        with pytest.raises(ValidationError):
            agent.InputCard(field="cfg", value={bad_float})

    def test_input_card_deep_nesting_is_iterative_and_cycle_safe(self) -> None:
        deep_ok = _deep_nested_payload(2000, 3.14)
        card = agent.InputCard(field="deep", value=deep_ok)
        assert card.field == "deep"

        deep_bad = _deep_nested_payload(2000, float("nan"))
        with pytest.raises(ValidationError):
            agent.InputCard(field="deep", value=deep_bad)

        cyclic_ok: dict[str, Any] = {"val": 1.0}
        cyclic_ok["self"] = cyclic_ok
        assert agent.InputCard(field="cyclic", value=cyclic_ok).field == "cyclic"

        cyclic_list: list[Any] = [1.0]
        cyclic_list.append(cyclic_list)
        assert (
            agent.InputCard(field="cyclic_list", value=cyclic_list).field
            == "cyclic_list"
        )

        cyclic_bad: dict[str, Any] = {"val": float("inf")}
        cyclic_bad["self"] = cyclic_bad
        with pytest.raises(ValidationError):
            agent.InputCard(field="cyclic_bad", value=cyclic_bad)

    def test_agent_context_input_and_ws_ticket_bounds(self) -> None:
        ctx = agent.AgentContextInput(
            workspace_id=1,
            environment_id=2,
            experiment_id=3,
            explanation_artifact_id=4,
        )
        assert ctx.workspace_id == 1

        for field_name in (
            "workspace_id",
            "environment_id",
            "experiment_id",
            "explanation_artifact_id",
        ):
            with pytest.raises(ValidationError):
                agent.AgentContextInput(**{field_name: 0})

        assert agent.WsTicketResponse(ticket="tok").expires_in == 60
        with pytest.raises(ValidationError):
            agent.WsTicketResponse(ticket="tok", expires_in=0)
        redeem = agent.WsTicketRedeemResponse(
            user_id=1, email="a@b.com", access_token="jwt"
        )
        assert redeem.user_id == 1

    @pytest.mark.parametrize("bad_float", NON_FINITE_FLOATS)
    def test_plan_payload_bounds_and_non_finite_rejection(
        self, bad_float: float
    ) -> None:
        ok = agent.PlanPayload(
            estimated_runtime_s=12.5,
            horizon_days=30,
            dataset_id=1,
            environment_changes={"battery_kwh": 100.0},
            environment_draft={"assets": [{"power_kw": 5.5}]},
            constraints={"max_import_kw": 50.0},
        )
        assert ok.estimated_runtime_s == 12.5

        with pytest.raises(ValidationError):
            agent.PlanPayload(estimated_runtime_s=bad_float)
        with pytest.raises(ValidationError):
            agent.PlanPayload(estimated_runtime_s=-0.1)
        with pytest.raises(ValidationError):
            agent.PlanPayload(horizon_days=0)
        with pytest.raises(ValidationError):
            agent.PlanPayload(horizon_days=3651)
        with pytest.raises(ValidationError):
            agent.PlanPayload(dataset_id=0)
        with pytest.raises(ValidationError):
            agent.PlanPayload(environment_changes={"x": bad_float})
        with pytest.raises(ValidationError):
            agent.PlanPayload(environment_draft={"x": [bad_float]})
        with pytest.raises(ValidationError):
            agent.PlanPayload(constraints={"nested": {"x": bad_float}})

    def test_orm_response_models_and_nested_finite_guards(self) -> None:
        plan_orm = SimpleNamespace(
            id=1,
            conversation_id=2,
            version=1,
            content_hash="abc",
            payload={"horizon_days": 7, "score": 0.95},
            state="proposed",
            approved_by=None,
            approved_at=None,
            created_at=NOW,
            diff=None,
            diff_additions=None,
            diff_deletions=None,
        )
        plan_resp = agent.PlanResponse.model_validate(plan_orm)
        assert plan_resp.id == 1

        with pytest.raises(ValidationError):
            agent.PlanResponse.model_validate(
                SimpleNamespace(**{**plan_orm.__dict__, "payload": {"x": float("nan")}})
            )

        run_orm = SimpleNamespace(
            id=10,
            plan_id=1,
            status="running",
            idempotency_key="k1",
            cancellation_requested_at=None,
            finished_at=None,
            running_children=0,
            created_at=NOW,
        )
        run_resp = agent.RunResponse.model_validate(run_orm)

        conv_orm = SimpleNamespace(
            id=2,
            workspace_id=1,
            owner_id=5,
            title="Test",
            state="running",
            created_at=NOW,
            updated_at=NOW,
        )
        conv_resp = agent.ConversationResponse.model_validate(conv_orm)

        cancel_resp = agent.RunCancelResponse(run=run_resp, conversation=conv_resp)
        approval_resp = agent.PlanApprovalResponse(
            plan=plan_resp, run=run_resp, conversation=conv_resp
        )
        assert cancel_resp.run.id == 10
        assert approval_resp.plan.version == 1

        msg_orm = SimpleNamespace(
            id=3,
            conversation_id=2,
            role="assistant",
            message_type="text",
            content="Done",
            entity_refs=[{"id": 1, "score": 0.8}],
            citations=[{"rank": 1, "weight": 0.5}],
            reasoning_summary="ok",
            reasoning_duration_s=1.25,
            created_at=NOW,
        )
        msg_resp = agent.MessageResponse.model_validate(msg_orm)
        assert msg_resp.reasoning_duration_s == 1.25

        history = agent.ConversationHistoryResponse(
            messages=[msg_resp],
            cards=[agent.InputCard(field="service", value="forecasting")],
            plan=plan_resp,
            run=run_resp,
        )
        assert len(history.messages) == 1

        for bad_field, bad_val in (
            ("reasoning_duration_s", float("nan")),
            ("reasoning_duration_s", float("inf")),
            ("entity_refs", [{"score": float("nan")}]),
            ("citations", [{"weight": float("-inf")}]),
        ):
            with pytest.raises(ValidationError):
                agent.MessageResponse.model_validate(
                    SimpleNamespace(**{**msg_orm.__dict__, bad_field: bad_val})
                )

    def test_session_audit_schemas_validation_and_finite_guards(self) -> None:
        entry = agent.SessionEntryIn(seq=1, entry=_valid_session_entry())
        assert entry.entry_id == "session-1:1"
        assert entry.parent_id is None
        assert entry.kind == "message"
        assert entry.custom_type is None
        assert entry.entry_ts == NOW

        # Naive timestamp gets UTC tzinfo attached
        naive = agent.SessionEntryIn(
            seq=2,
            entry=_valid_session_entry(
                id="session-1:2",
                parentId="session-1:1",
                type="custom",
                customType="session_outcome",
                timestamp="2026-06-01T12:00:00",
            ),
        )
        assert naive.parent_id == "session-1:1"
        assert naive.custom_type == "session_outcome"
        assert naive.entry_ts == NOW

        req = agent.AppendEntriesRequest(entries=[entry, naive])
        assert len(req.entries) == 2

        # Missing timestamp cleanly raises ValidationError (not KeyError)
        missing_ts = _valid_session_entry()
        missing_ts.pop("timestamp")
        with pytest.raises(ValidationError):
            agent.SessionEntryIn(seq=1, entry=missing_ts)

        # Invalid kind / id / parentId / customType / oversize
        with pytest.raises(ValidationError):
            agent.SessionEntryIn(seq=1, entry=_valid_session_entry(type="bogus"))
        with pytest.raises(ValidationError):
            agent.SessionEntryIn(seq=1, entry=_valid_session_entry(id=""))
        with pytest.raises(ValidationError):
            agent.SessionEntryIn(seq=1, entry=_valid_session_entry(parentId="p" * 193))
        with pytest.raises(ValidationError):
            agent.SessionEntryIn(
                seq=1, entry=_valid_session_entry(type="custom", customType="")
            )
        with pytest.raises(ValidationError):
            agent.SessionEntryIn(
                seq=1,
                entry=_valid_session_entry(
                    message={"content": "x" * agent.MAX_AUDIT_ENTRY_BYTES}
                ),
            )

        # Non-finite floats in SessionEntryIn, SessionEntryOut, SessionOutcomeOut
        for bad_float in NON_FINITE_FLOATS:
            with pytest.raises(ValidationError):
                agent.SessionEntryIn(
                    seq=1,
                    entry=_valid_session_entry(metrics={"loss": bad_float}),
                )
            with pytest.raises(ValidationError):
                agent.SessionEntryOut(
                    seq=1,
                    kind="message",
                    custom_type=None,
                    entry_ts=NOW,
                    origin="client",
                    entry={"val": [bad_float]},
                )
            with pytest.raises(ValidationError):
                agent.SessionOutcomeOut(seq=1, entry_ts=NOW, data={"score": bad_float})

        # Duplicate seq rejected
        with pytest.raises(ValidationError):
            agent.AppendEntriesRequest(entries=[entry, entry])

        # Valid outputs
        entry_out = agent.SessionEntryOut(
            seq=1,
            kind="message",
            custom_type=None,
            entry_ts=NOW,
            origin="client",
            entry={"val": [1.0, 2.0]},
        )
        assert entry_out.seq == 1
        outcome = agent.SessionOutcomeOut(seq=1, entry_ts=NOW, data={"ok": True})
        summary = agent.SessionSummary(
            session_id="s1",
            started_at=NOW,
            entry_count=1,
            last_seq=1,
            last_entry_at=NOW,
            last_outcome=outcome,
        )
        assert summary.last_outcome is not None


# ── app.schemas.forecast_task ─────────────────────────────────────────────────


class TestForecastTaskSchemas:
    def test_forecast_crawl_request_geo_and_horizon_bounds(self) -> None:
        default_req = forecast_task.ForecastCrawlRequest()
        assert default_req.latitude == pytest.approx(51.4416)
        assert default_req.longitude == pytest.approx(5.4697)

        # Boundary corners accepted
        assert (
            forecast_task.ForecastCrawlRequest(
                latitude=-90.0, longitude=-180.0, horizon_hours=1
            ).latitude
            == -90.0
        )
        assert (
            forecast_task.ForecastCrawlRequest(
                latitude=90.0, longitude=180.0, horizon_hours=168
            ).longitude
            == 180.0
        )

        for bad_lat in (-90.01, 90.01, *NON_FINITE_FLOATS):
            with pytest.raises(ValidationError):
                forecast_task.ForecastCrawlRequest(latitude=bad_lat)
        for bad_lon in (-180.01, 180.01, *NON_FINITE_FLOATS):
            with pytest.raises(ValidationError):
                forecast_task.ForecastCrawlRequest(longitude=bad_lon)
        for bad_h in (0, 169):
            with pytest.raises(ValidationError):
                forecast_task.ForecastCrawlRequest(horizon_hours=bad_h)

    def test_issued_covariate_extra_forbid_and_finite_lead_hours(self) -> None:
        cov = forecast_task.IssuedCovariate(column="temp_d2", lead_hours=48.0)
        assert cov.lead_hours == 48.0

        with pytest.raises(ValidationError):
            forecast_task.IssuedCovariate(
                column="temp_d2",
                lead_hours=48.0,
                extra_field=1,  # type: ignore[call-arg]
            )
        with pytest.raises(ValidationError):
            forecast_task.IssuedCovariate(column="   ", lead_hours=48.0)
        for bad_lead in (0.0, -1.0, *NON_FINITE_FLOATS):
            with pytest.raises(ValidationError):
                forecast_task.IssuedCovariate(column="temp_d2", lead_hours=bad_lead)

    @pytest.mark.parametrize("bad_float", NON_FINITE_FLOATS)
    def test_forecast_task_create_update_response_nested_finite_guards(
        self, bad_float: float
    ) -> None:
        valid = forecast_task.ForecastTaskCreate(
            name="Load forecast",
            forecast_type="electric_demand",
            workspace_id=1,
            dataset_id=2,
            advanced_config={"lr": 0.01, "layers": [64, 32]},
        )
        assert valid.model_id == "auto"

        for field_name in (
            "historical_source",
            "column_mappings",
            "covariate_provider_config",
            "advanced_config",
            "schedule_policy",
        ):
            with pytest.raises(ValidationError):
                forecast_task.ForecastTaskCreate.model_validate(
                    {
                        "name": "Task",
                        "forecast_type": "electric_demand",
                        field_name: {"nested": [bad_float]},
                    }
                )

        for field_name in (
            "historical_source",
            "column_mappings",
            "eda_profile",
            "covariate_provider_config",
            "advanced_config",
            "schedule_policy",
        ):
            with pytest.raises(ValidationError):
                forecast_task.ForecastTaskUpdate.model_validate(
                    {field_name: {"deep": {"v": bad_float}}}
                )

        orm = SimpleNamespace(
            id=1,
            workspace_id=1,
            owner_id=1,
            name="Task",
            forecast_type="electric_demand",
            historical_source={},
            start_date=None,
            end_date=None,
            dataset_id=None,
            target_column=None,
            timestamp_column=None,
            series_id_column=None,
            column_mappings={},
            eda_profile={"mean": 42.5},
            dataset_fingerprint=None,
            use_multivariate=False,
            covariate_provider=None,
            covariate_provider_config={},
            feature_pack=None,
            selected_covariates=[],
            model_id="auto",
            metrics=["rmse"],
            primary_metric="rmse",
            advanced_config={},
            latest_experiment_id=None,
            latest_experiment={"mae": 1.2},
            schedule_policy=None,
            created_at=NOW,
            updated_at=NOW,
        )
        resp = forecast_task.ForecastTaskResponse.model_validate(orm)
        assert resp.id == 1

        with pytest.raises(ValidationError):
            forecast_task.ForecastTaskResponse.model_validate(
                SimpleNamespace(
                    **{**orm.__dict__, "latest_experiment": {"mae": bad_float}}
                )
            )

    def test_forecast_task_blank_and_numeric_boundaries(self) -> None:
        with pytest.raises(ValidationError):
            forecast_task.ForecastTaskCreate(
                name="   ", forecast_type="electric_demand"
            )
        with pytest.raises(ValidationError):
            forecast_task.ForecastTaskCreate(
                name="ok", forecast_type="electric_demand", model_id="   "
            )
        with pytest.raises(ValidationError):
            forecast_task.ForecastTaskUpdate(name="  ")
        with pytest.raises(ValidationError):
            forecast_task.ForecastTaskUpdate(model_id="  ")
        with pytest.raises(ValidationError):
            forecast_task.ForecastTaskCreate(
                name="ok", forecast_type="electric_demand", workspace_id=0
            )
        with pytest.raises(ValidationError):
            forecast_task.HistoricalSourceSchema(dataset_id=0)
        with pytest.raises(ValidationError):
            forecast_task.ProfileRequest(dataset_id=0)
        with pytest.raises(ValidationError):
            forecast_task.HistoricalCrawlRequest(
                endpoint="   ", start_date="2026-01-01", end_date="2026-01-02"
            )
        with pytest.raises(ValidationError):
            forecast_task.ScheduleRequest(first_run_at="  ", timezone="UTC")
        with pytest.raises(ValidationError):
            forecast_task.ScheduleRequest(
                first_run_at="2026-06-01T08:00:00Z", timezone="   "
            )

        # Deep nesting recursion safety in ForecastTaskCreate
        with pytest.raises(ValidationError):
            forecast_task.ForecastTaskCreate(
                name="deep",
                forecast_type="electric_demand",
                advanced_config=_deep_nested_payload(1500, float("inf")),
            )

    @pytest.mark.parametrize("bad_float", NON_FINITE_FLOATS)
    def test_forecast_series_catalog_and_run_summary_reject_non_finite(
        self, bad_float: float
    ) -> None:
        pt = forecast_task.ForecastSeriesPoint(
            timestamp="2026-06-01T00:00:00Z", value=12.3
        )
        series = forecast_task.ForecastSeriesResponse(
            date=date(2026, 6, 1),
            points=[pt],
            prev_date=None,
            next_date=None,
            first_date=date(2026, 6, 1),
            last_date=date(2026, 6, 1),
        )
        assert len(series.points) == 1

        with pytest.raises(ValidationError):
            forecast_task.ForecastSeriesPoint(
                timestamp="2026-06-01T00:00:00Z", value=bad_float
            )

        with pytest.raises(ValidationError):
            forecast_task.ForecastModelParam(
                key="lr",
                label="LR",
                type="float",
                default=bad_float,
                min=0.0,
                max=1.0,
                step=0.01,
                options=None,
                description="learning rate",
            )

        with pytest.raises(ValidationError):
            forecast_task.ForecastBaselineSummary(
                column="nom",
                rows=24,
                model_mae=bad_float,
                baseline_mae=1.0,
                mae_delta=0.0,
                mae_delta_ci95=(0.0, 1.0),
                significant=False,
            )

        with pytest.raises(ValidationError):
            forecast_task.ForecastBaselineSummary(
                column="nom",
                rows=24,
                model_mae=1.0,
                baseline_mae=1.0,
                mae_delta=0.0,
                mae_delta_ci95=(0.0, bad_float),
                significant=False,
            )

        with pytest.raises(ValidationError):
            forecast_task.ForecastRunSummary(
                experiment_id=1,
                name="Run 1",
                status="completed",
                progress_pct=100,
                created_at=NOW,
                completed_at=NOW,
                duration_sec=1.5,
                error_message=None,
                model_id="tide",
                model_label="TiDE",
                chosen_model_id="tide",
                fallback_reason=None,
                primary_metric="rmse",
                metrics={"rmse": bad_float},
            )


# ── app.schemas.auth ──────────────────────────────────────────────────────────


class TestAuthSchemas:
    def test_valid_auth_requests_and_orm_serialization(self) -> None:
        reg = auth.RegisterRequest(
            email="demo@digires.eu", password="password123", name="Demo User"
        )
        assert reg.email == "demo@digires.eu"

        login = auth.LoginRequest(email="demo@digires.eu", password="demo1234")
        assert login.password == "demo1234"

        upd = auth.UpdateProfileRequest(name="New Name", country="NL")
        assert upd.country == "NL"
        assert auth.UpdateProfileRequest().name is None

        chg = auth.ChangePasswordRequest(
            current_password="oldpassword", new_password="newpassword1"
        )
        assert chg.new_password == "newpassword1"

        user_orm = SimpleNamespace(
            id=1, email="demo@digires.eu", name="Demo", role="ADMIN", country="NL"
        )
        user_resp = auth.UserResponse.model_validate(user_orm)
        assert user_resp.id == 1

        tok = auth.TokenResponse(access_token="jwt-token")
        assert tok.token_type == "bearer"

    def test_auth_boundary_rejections(self) -> None:
        with pytest.raises(ValidationError):
            auth.RegisterRequest(email="a@example.com", password="short", name="Valid")
        with pytest.raises(ValidationError):
            auth.RegisterRequest(
                email="a@example.com", password="        ", name="Valid"
            )
        with pytest.raises(ValidationError):
            auth.RegisterRequest(
                email="a@example.com", password="password123", name="   "
            )
        with pytest.raises(ValidationError):
            auth.UpdateProfileRequest(name="   ")
        with pytest.raises(ValidationError):
            auth.UpdateProfileRequest(country="DE")  # type: ignore[arg-type]
        with pytest.raises(ValidationError):
            auth.ChangePasswordRequest(current_password="", new_password="password123")
        with pytest.raises(ValidationError):
            auth.ChangePasswordRequest(current_password="old", new_password="short")
        with pytest.raises(ValidationError):
            auth.ChangePasswordRequest(current_password="old", new_password="        ")
        with pytest.raises(ValidationError):
            auth.LoginRequest(email="demo@digires.eu", password="")


# ── app.schemas.activity ──────────────────────────────────────────────────────


class TestActivitySchemas:
    def test_activity_item_valid_and_invalid_literals(self) -> None:
        item = activity.ActivityItem(
            id="env:1:created",
            category="environment",
            action="created",
            object_type="environment",
            object_id=1,
            object_name="Delft Harbour",
            status="draft",
            detail=None,
            environment_id=1,
            environment_name="Delft Harbour",
            forecast_task_id=None,
            schedule_id=None,
            actor_name="Researcher",
            occurred_at=NOW,
        )
        assert item.category == "environment"

        with pytest.raises(ValidationError):
            activity.ActivityItem(
                **{**item.model_dump(), "category": "invalid"}  # type: ignore[arg-type]
            )


# ── app.schemas.environment_run ───────────────────────────────────────────────


class TestEnvironmentRunSchemas:
    def test_valid_create_and_orm_response(self) -> None:
        create = environment_run.EnvironmentRunCreate(
            algorithm="TROEF LEC Model",
            selected_simulation_ids=["1", "2"],
            input_metadata_snapshot={
                "series": [8.0] * 100,
                "nested": {"k": 1.5},
            },
            status="RUNNING",
        )
        # Only the runner says how far a run is.
        assert "status" not in create.model_dump()

        orm = SimpleNamespace(
            id=1,
            environment_id=2,
            status=SimulationStatus.COMPLETED,
            algorithm="TROEF LEC Model",
            selected_simulation_ids=["1"],
            input_metadata_snapshot={"a": 1.0},
            result_summary={"kpi": {"cost": 123.45}},
            error_message=None,
            started_at=NOW,
            completed_at=NOW,
            created_at=NOW,
            updated_at=NOW,
        )
        resp = environment_run.EnvironmentRunResponse.model_validate(orm)
        assert resp.result_summary == {"kpi": {"cost": 123.45}}

    @pytest.mark.parametrize("bad_float", NON_FINITE_FLOATS)
    def test_environment_run_rejects_blank_algorithm_and_non_finite_payloads(
        self, bad_float: float
    ) -> None:
        with pytest.raises(ValidationError):
            environment_run.EnvironmentRunCreate(algorithm="   ")

        with pytest.raises(ValidationError):
            environment_run.EnvironmentRunCreate(
                algorithm="MILP",
                input_metadata_snapshot={"nested": {"series": [1.0, bad_float]}},
            )

        with pytest.raises(ValidationError):
            environment_run.EnvironmentRunCreate(
                algorithm="MILP",
                input_metadata_snapshot=_deep_nested_payload(1500, bad_float),
            )

        with pytest.raises(ValidationError):
            environment_run.EnvironmentRunResponse(
                id=1,
                environment_id=2,
                status=SimulationStatus.COMPLETED,
                algorithm="MILP",
                selected_simulation_ids=[],
                input_metadata_snapshot={},
                result_summary={"kpi": bad_float},
                error_message=None,
                started_at=None,
                completed_at=None,
                created_at=NOW,
                updated_at=NOW,
            )


# ── app.schemas.llm_settings ──────────────────────────────────────────────────


class TestLLMSettingsSchemas:
    def test_valid_llm_settings_and_analysis(self) -> None:
        upd = llm_settings.LLMSettingsUpdate(
            llm_provider="ollama",
            ollama_endpoint="https://ollama.internal:11434",
            ollama_model="llama3",
        )
        assert upd.llm_provider == "ollama"

        none_upd = llm_settings.LLMSettingsUpdate(
            llm_provider="none",
            openai_api_key=None,
            openai_model=None,
            ollama_endpoint=None,
            ollama_model=None,
        )
        assert none_upd.ollama_endpoint is None

        orm = SimpleNamespace(
            llm_provider="openai",
            openai_model="gpt-4o",
            ollama_endpoint=None,
            ollama_model=None,
            has_openai_key=True,
        )
        resp = llm_settings.LLMSettingsResponse.model_validate(orm)
        assert resp.has_openai_key is True

        req = llm_settings.AnalysisRequest(comparison_simulation_id=42)
        assert req.comparison_simulation_id == 42

        res = llm_settings.AnalysisResult(
            simulation_id=1,
            provider="openai",
            summary="Peak shaved by 12%",
            key_findings=["Lower peak"],
            recommendations=["Increase BESS"],
        )
        assert res.simulation_id == 1

    def test_llm_settings_boundary_rejections(self) -> None:
        with pytest.raises(ValidationError):
            llm_settings.LLMSettingsUpdate(llm_provider="anthropic")
        with pytest.raises(ValidationError):
            llm_settings.LLMSettingsUpdate(llm_provider="openai", openai_api_key="   ")
        with pytest.raises(ValidationError):
            llm_settings.LLMSettingsUpdate(llm_provider="openai", openai_model="   ")
        with pytest.raises(ValidationError):
            llm_settings.LLMSettingsUpdate(llm_provider="ollama", ollama_model="   ")
        with pytest.raises(ValidationError):
            llm_settings.LLMSettingsUpdate(llm_provider="ollama", ollama_endpoint="   ")
        with pytest.raises(ValidationError):
            llm_settings.LLMSettingsUpdate(
                llm_provider="ollama", ollama_endpoint="file:///etc/passwd"
            )
        with pytest.raises(ValidationError):
            llm_settings.AnalysisRequest(comparison_simulation_id=0)


# ── app.schemas.models ────────────────────────────────────────────────────────


class TestModelsSchemas:
    def test_forecast_model_out_valid_and_bounds(self) -> None:
        m1 = models.ForecastModelOut(
            model_id="tide-load-v1",
            model_name="TiDE Load",
            model_version=1,
            algorithm_id="tide",
            target_role="load",
            resolution_minutes=15,
            horizon_steps=96,
            created_at=NOW,
            artifact_sha256="a" * 64,
        )
        m2 = models.ForecastModelOut(
            **{**m1.model_dump(), "model_id": "tide-load-v2", "model_version": 2}
        )
        # Ensure default_factory produces distinct list instances
        m1.feature_columns.append("temp")
        assert m2.feature_columns == []

        for bad_field, bad_val in (
            ("model_version", 0),
            ("resolution_minutes", 0),
            ("horizon_steps", 0),
        ):
            with pytest.raises(ValidationError):
                models.ForecastModelOut(**{**m1.model_dump(), bad_field: bad_val})


# ── app.schemas.notification ──────────────────────────────────────────────────


class TestNotificationSchemas:
    def test_valid_notifications_and_orm(self) -> None:
        created = notification.NotificationCreate(
            type="experiment",
            title="Run finished",
            body="RMSE 0.42",
            metadata={"metrics": {"rmse": 0.42}},
            workspace_id=1,
        )
        assert created.type == "experiment"

        orm = SimpleNamespace(
            id=1,
            user_id=2,
            workspace_id=1,
            type="experiment",
            title="Run finished",
            body=None,
            metadata={"href": "/experiments/1"},
            read=False,
            created_at=NOW,
        )
        out = notification.NotificationOut.model_validate(orm)
        assert out.read is False

        assert notification.NotificationUpdate(read=True).read is True
        assert notification.UnreadCountOut(count=0).count == 0

    @pytest.mark.parametrize("bad_float", NON_FINITE_FLOATS)
    def test_notification_rejects_blank_bounds_and_non_finite_metadata(
        self, bad_float: float
    ) -> None:
        with pytest.raises(ValidationError):
            notification.NotificationCreate(type="   ", title="Valid")
        with pytest.raises(ValidationError):
            notification.NotificationCreate(type="info", title="   ")
        with pytest.raises(ValidationError):
            notification.NotificationCreate(type="info", title="Valid", workspace_id=0)
        with pytest.raises(ValidationError):
            notification.UnreadCountOut(count=-1)
        with pytest.raises(ValidationError):
            notification.NotificationCreate(
                type="info",
                title="Valid",
                metadata={"nested": {"v": bad_float}},
            )
        with pytest.raises(ValidationError):
            notification.NotificationOut(
                id=1,
                user_id=2,
                workspace_id=None,
                type="info",
                title="Valid",
                body=None,
                metadata={"vals": [1.0, bad_float]},
                read=False,
                created_at=NOW,
            )


# ── app.schemas.pagination ────────────────────────────────────────────────────


class TestPaginationSchemas:
    def test_paginated_response_bounds(self) -> None:
        page = pagination.PaginatedResponse[int](
            items=[1, 2, 3],
            total=10,
            skip=0,
            limit=pagination.MAX_PAGE_LIMIT,
            has_more=True,
        )
        assert page.limit == pagination.MAX_PAGE_LIMIT

        min_page = pagination.PaginatedResponse[str](
            items=[], total=0, skip=0, limit=1, has_more=False
        )
        assert min_page.total == 0

        for kwargs in (
            {"total": -1, "skip": 0, "limit": 10},
            {"total": 0, "skip": -1, "limit": 10},
            {"total": 0, "skip": 0, "limit": 0},
            {"total": 0, "skip": 0, "limit": -5},
            {"total": 0, "skip": 0, "limit": pagination.MAX_PAGE_LIMIT + 1},
        ):
            with pytest.raises(ValidationError):
                pagination.PaginatedResponse[int](items=[], has_more=False, **kwargs)

    @pytest.mark.parametrize("bad_float", NON_FINITE_FLOATS)
    def test_paginated_response_rejects_non_finite_items(
        self, bad_float: float
    ) -> None:
        with pytest.raises(ValidationError):
            pagination.PaginatedResponse[float](
                items=[1.0, bad_float],
                total=2,
                skip=0,
                limit=10,
                has_more=False,
            )
        with pytest.raises(ValidationError):
            pagination.PaginatedResponse[dict[str, Any]](
                items=[{"nested": [bad_float]}],
                total=1,
                skip=0,
                limit=10,
                has_more=False,
            )
