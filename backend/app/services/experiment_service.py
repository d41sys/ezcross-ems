from __future__ import annotations

from typing import Any


def build_model_comparison_payload() -> dict[str, Any]:
    """Return honest model availability for the comparison endpoint.

    The endpoint previously mixed a real TiDE entry with placeholder GRU/LSTM/
    XGBoost metrics. Until measured benchmark results exist, only expose the
    available trained model and mark metrics as unavailable instead of making up
    evidence.
    """
    models: list[dict[str, Any]] = [
        {
            "id": "tide",
            "name": "TiDE",
            "status": "available",
            "metrics_available": False,
            "smape": None,
            "mae": None,
            "rmse": None,
            "r2": None,
        }
    ]
    return {
        "models": models,
        "best_model": None,
        "dataset": "available_trained_models",
    }
