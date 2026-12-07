from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

ActivityCategory = Literal[
    "environment", "simulation", "forecast", "optimisation", "schedule", "dataset"
]
ActivityAction = Literal["created", "updated", "ran", "uploaded"]
ActivityObjectType = Literal[
    "environment",
    "environment_run",
    "simulation",
    "experiment",
    "forecast_task",
    "schedule",
    "dataset",
]


class ActivityItem(BaseModel):
    """One change in the user's portfolio, derived from the objects' own timestamps."""

    model_config = ConfigDict(allow_inf_nan=False)

    id: str
    category: ActivityCategory
    action: ActivityAction
    object_type: ActivityObjectType
    object_id: int
    object_name: str
    status: str | None
    detail: str | None
    environment_id: int | None
    environment_name: str | None
    forecast_task_id: int | None
    schedule_id: int | None
    actor_name: str | None
    occurred_at: datetime
