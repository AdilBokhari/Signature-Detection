import os

from celery import Celery

celery_app = Celery(
    "signature_detection",
    broker=os.getenv(
        "CELERY_BROKER_URL",
        "amqp://signature:configure-password@127.0.0.1:5672//",
    ),
    include=["app.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_default_delivery_mode="persistent",
    task_publish_retry_policy={
        "max_retries": 2,
        "interval_start": 0,
        "interval_step": 1,
        "interval_max": 2,
    },
    broker_connection_timeout=5,
    broker_transport_options={"confirm_publish": True},
    worker_prefetch_multiplier=1,
    task_track_started=True,
    task_ignore_result=True,
    broker_connection_retry_on_startup=True,
)
