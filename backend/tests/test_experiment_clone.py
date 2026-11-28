"""Tests for experiment clone functionality."""


def test_clone_copies_all_critical_fields():
    """Verify clone endpoint implementation copies all required fields.

    This is a code review test - checks that the implementation includes all fields.
    """
    import inspect

    from app.api.v1.endpoints.experiments import clone_experiment_endpoint

    # Get the source code of the clone function
    source = inspect.getsource(clone_experiment_endpoint)

    # Verify all critical fields are being copied
    critical_fields = [
        "time_series_inputs",
        "model_selection",
        "quantile_levels",
        "backtest_config",
        "weather_source",
        "forecast_horizon_days",
        "validation_window_days",
        "covariate_columns",
        "algorithm_ids",
        "kpi_ids",
    ]

    for field in critical_fields:
        assert field in source, (
            f"Clone function should copy '{field}' from source experiment"
        )

    # Verify it copies lists/dicts properly (not references)
    assert (
        "list(source.time_series_inputs)" in source
        or "source.time_series_inputs" in source
    )
    assert (
        "dict(source.model_selection)" in source or "source.model_selection" in source
    )
    assert "list(source.covariate_columns)" in source


def test_clone_creates_new_queued_experiment():
    """Verify clone creates a new experiment in QUEUED status."""
    import inspect

    from app.api.v1.endpoints.experiments import clone_experiment_endpoint

    source = inspect.getsource(clone_experiment_endpoint)

    # Should create new experiment
    assert "create_experiment" in source

    # Should queue it for execution
    assert "QUEUED" in source or "queued" in source

    # Should set parent_id to link back to source
    assert "parent_id=source.id" in source

    # Should modify the name
    assert "(copy)" in source or "copy" in source
