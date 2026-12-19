from typing import Any

from celery import Celery
from celery import Task
from celery.signals import setup_logging
from celery.signals import worker_init
from celery.signals import worker_process_init
from celery.signals import worker_process_shutdown

from museflow.infrastructure.entrypoints.worker import dependencies
from museflow.infrastructure.entrypoints.worker.const import BATCH_QUEUE
from museflow.infrastructure.entrypoints.worker.const import DEAD_LETTER_QUEUE
from museflow.infrastructure.entrypoints.worker.const import INTERACTIVE_QUEUE
from museflow.infrastructure.entrypoints.worker.const import TASK_EXCHANGE
from museflow.infrastructure.entrypoints.worker.const import TRANSIENT_ERRORS
from museflow.infrastructure.observability.loggers.setup import configure_loggers
from museflow.infrastructure.observability.telemetry.setup import configure_telemetry
from museflow.infrastructure.observability.telemetry.setup import shutdown_telemetry
from museflow.infrastructure.settings.app import app_settings
from museflow.infrastructure.settings.broker import broker_settings


class MuseflowTask(Task):  # type: ignore[type-arg]
    """The retry policy of every task: transient errors only, with an exponential backoff and some jitter."""

    autoretry_for = TRANSIENT_ERRORS
    max_retries = app_settings.WORKER_TASK_MAX_RETRIES
    retry_backoff = True
    retry_backoff_max = app_settings.WORKER_TASK_RETRY_BACKOFF_MAX_SECONDS
    # Each wait drawn at random below its backoff: tasks that failed together (the database restarting) don't all retry
    # at the same second and bring it down again
    retry_jitter = True
    # Before the retry of a task whose process was lost (killed, out of memory)
    default_retry_delay = 10


celery_app = Celery(
    "museflow",
    broker=str(broker_settings.URL.get_secret_value()),  # type: ignore[union-attr]
    task_cls=MuseflowTask,
    # The modules of the tasks, a package per theme, loaded by the worker: they import this app
    include=[
        "museflow.infrastructure.entrypoints.worker.tasks.track.history_import",
        "museflow.infrastructure.entrypoints.worker.tasks.track.enrich",
        "museflow.infrastructure.entrypoints.worker.tasks.taste.build",
        "museflow.infrastructure.entrypoints.worker.tasks.playlist.create",
        "museflow.infrastructure.entrypoints.worker.tasks.job.sweep",
    ],
)
celery_app.conf.update(
    # A worker consumes both unless told one (`--queues`). A task goes to the batch queue, unless its name (`<theme>.`
    # first) routes it to the interactive one: a playlist, or the sweep, short, which must not wait behind a batch.
    task_queues=(BATCH_QUEUE, INTERACTIVE_QUEUE),
    task_routes={"playlist.*": {"queue": INTERACTIVE_QUEUE.name}, "job.*": {"queue": INTERACTIVE_QUEUE.name}},
    task_default_queue=BATCH_QUEUE.name,
    task_default_exchange=TASK_EXCHANGE.name,
    task_default_routing_key=BATCH_QUEUE.routing_key,
    # At least once: a message is acknowledged once its task ends, so that a worker dying mid-task leaves it to another
    # one. Every task is idempotent.
    task_acks_late=True,
    # A task that failed is rejected instead, without a requeue: RabbitMQ moves it to the dead-letter queue.
    task_acks_on_failure=False,
    # A process lost mid-task (the worker itself stays up): retried like a transient error, up to the same limit, then
    # dead-lettered. A requeue instead would loop forever on a task that kills its process every time.
    task_retry_on_worker_lost=True,
    # A task running when the broker connection drops is cancelled: its message, unacknowledged, is redelivered anyway,
    # and would otherwise run twice
    worker_cancel_long_running_tasks_on_connection_loss=True,
    # One message at a time per process: a long task never holds others back in its prefetch.
    worker_prefetch_multiplier=1,
    worker_concurrency=app_settings.WORKER_CONCURRENCY,
    # No result backend: the job state lives in the database.
    task_ignore_result=True,
    # A publish returns once RabbitMQ has stored the message: the relay marks a job published only then
    broker_transport_options={"confirm_publish": True},
    task_serializer="json",
    accept_content=["json"],
    broker_connection_retry_on_startup=True,
    # Sent by Celery beat (`celery beat`, one process only: two would send each round twice)
    beat_schedule={
        "job-sweep": {
            "task": "job.sweep",
            "schedule": app_settings.WORKER_SWEEP_INTERVAL,
            # A round still waiting when the next one is sent is dropped: only the latest is worth running
            "options": {"expires": app_settings.WORKER_SWEEP_INTERVAL.total_seconds()},
        },
        **(
            {
                "track-enrich-sweep": {
                    "task": "track.enrich_sweep",
                    "schedule": app_settings.ENRICH_SCHEDULE_INTERVAL,
                    "options": {"expires": app_settings.ENRICH_SCHEDULE_INTERVAL.total_seconds()},
                },
            }
            if app_settings.ENRICH_SCHEDULE_INTERVAL
            else {}
        ),
    },
)


@setup_logging.connect
def configure_worker_loggers(**kwargs: Any) -> None:
    """Our loggers instead of Celery's: connecting to this signal stops Celery from configuring logging."""
    configure_loggers(
        level=app_settings.LOG_LEVEL_WORKER,
        third_party_level=app_settings.LOG_LEVEL_THIRD_PARTY,
        handlers=app_settings.LOG_HANDLERS_WORKER,
    )


@worker_init.connect
def declare_dead_letter_queue(**kwargs: Any) -> None:
    """Declares the dead-letter queue, which no worker consumes, so that Celery would never declare it.

    Its exchange holds no message: without the queue bound to it, a message dead-lettered would be dropped.
    """
    with celery_app.connection_for_write() as connection:
        DEAD_LETTER_QUEUE(connection.default_channel).declare()


@worker_process_init.connect
def open_worker_process(**kwargs: Any) -> None:
    # In the child, after the fork: an engine, and the sockets of its pool, must never cross a fork; nor the threads
    # that send the spans and the measures. Telemetry first: the engine is instrumented when built.
    configure_telemetry("museflow-worker")
    dependencies.open_process()


@worker_process_shutdown.connect
def close_worker_process(**kwargs: Any) -> None:
    try:
        dependencies.close_process()
    finally:
        shutdown_telemetry()
