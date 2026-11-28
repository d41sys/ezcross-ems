from celery import Celery  # type: ignore[import-untyped]

from app.core.config import settings

celery_app = Celery(
    "digires",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=[
        "app.tasks.simulation_task",
        "app.tasks.environment_run_task",
        "app.tasks.comparison_task",
        "app.tasks.experiment_task",
        "app.tasks.schedule_task",
        "app.tasks.shap_task",
        "app.tasks.agent_task",
        "app.tasks.explanation_artifact_task",
    ],
)
celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=True,
    result_expires=3600,
    # Beat schedule: dispatch due experiment schedules every 5 minutes.
    beat_schedule={
        "dispatch-due-experiment-schedules": {
            "task": "app.tasks.schedule_task.dispatch_due_schedules",
            "schedule": 300,  # seconds
        },
    },
)
