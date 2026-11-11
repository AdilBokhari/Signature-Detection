
from __future__ import annotations

import logging

from celery.signals import worker_process_init, worker_process_shutdown

from app.celery_app import celery_app
from app.database import Database
from app.detector import SignatureDetector
from app.jobs import process_job
from app.settings import Settings
from app.storage import ObjectStorage

LOGGER = logging.getLogger(__name__)

database = None
storage = None
detector = None
settings = None


def initialize_worker():
    global database, storage, detector, settings

    if detector is not None:
        return

    settings = Settings.from_environment()

    database = Database(settings.database_url)
    database.check(schema=False)

    storage = ObjectStorage(settings)
    storage.initialize()

    model_settings = storage.prepare_model(settings)
    detector = SignatureDetector(model_settings)

    LOGGER.info("Celery worker initialized successfully")


@worker_process_init.connect
def on_worker_process_init(**kwargs):
    initialize_worker()


@worker_process_shutdown.connect
def on_worker_process_shutdown(**kwargs):
    global database, storage, detector, settings

    if database is not None:
        database.close()

    database = None
    storage = None
    detector = None
    settings = None


@celery_app.task(
    name="app.tasks.process_signature_job",
    bind=True,
    max_retries=3,
    default_retry_delay=10,
)
def process_signature_job(self, job_id: str):
    initialize_worker()

    session = database.sessions()

    try:
        process_job(
            job_id=job_id,
            session=session,
            settings=settings,
            storage=storage,
            detector=detector,
        )
    finally:
        session.close()
