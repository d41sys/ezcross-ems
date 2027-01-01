import pytest
from pydantic import ValidationError

from app.api.v1.endpoints.experiments import ExperimentCreate


def test_forecasting_experiment_requires_target_column() -> None:
    with pytest.raises(ValidationError):
        ExperimentCreate(
            name="Load forecast",
            environment_id=1,
            engine_id="ezcross",
            service="forecasting",
            dataset_id=1,
            algorithm_ids=["lstm"],
            kpi_ids=["rmse"],
        )


def test_forecasting_experiment_rejects_target_as_covariate() -> None:
    with pytest.raises(ValidationError):
        ExperimentCreate(
            name="Load forecast",
            environment_id=1,
            engine_id="ezcross",
            service="forecasting",
            dataset_id=1,
            target_column="load_kw",
            covariate_columns=["temperature_c", "load_kw"],
            algorithm_ids=["lstm"],
            kpi_ids=["rmse"],
        )


def test_forecasting_experiment_accepts_role_inputs_and_model_selection() -> None:
    payload = ExperimentCreate(
        name="Day-ahead load forecast",
        environment_id=None,
        engine_id="ezcross",
        service="forecasting",
        algorithm_ids=["tide"],
        kpi_ids=["mae"],
        time_series_inputs=[
            {
                "role": "load",
                "dataset_id": 1,
                "time_column": "DateTime",
                "value_column": "load_kw",
            },
            {
                "role": "price",
                "dataset_id": 2,
                "time_column": "DateTime",
                "value_column": "price_eur_mwh",
            },
        ],
        target_role="load",
        forecast_horizon_steps=96,
        validation_window_days=7,
        model_selection={"tide": "innova-tide-load-v1"},
    )

    assert payload.time_series_inputs[0].role == "load"
    assert payload.forecast_horizon_steps == 96
    assert payload.validation_window_days == 7
    assert payload.model_selection == {"tide": "innova-tide-load-v1"}


def test_forecasting_experiment_rejects_raw_model_paths() -> None:
    with pytest.raises(ValidationError):
        ExperimentCreate(
            name="Unsafe forecast",
            environment_id=None,
            engine_id="ezcross",
            service="forecasting",
            dataset_id=1,
            target_column="load_kw",
            algorithm_ids=["tide"],
            kpi_ids=["mae"],
            model_selection={"tide": "../models/model.pkl"},
        )


def test_optimisation_experiment_allows_no_forecast_options() -> None:
    payload = ExperimentCreate(
        name="Optimise district",
        environment_id=1,
        engine_id="ezcross",
        service="optimisation",
        dataset_id=None,
        algorithm_ids=["rule_based"],
        kpi_ids=["total_cost_eur"],
    )

    assert payload.target_column is None
    assert payload.covariate_columns == []
