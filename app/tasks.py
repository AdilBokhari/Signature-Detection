from __future__ import annotations

from celery.signals import worker_process_shutdown

from app.celery_app import celery_app
from app.database import Database
from app.detector import InvalidDocument, SignatureDetector
from app.jobs import JobIntegrityError, process_job
from app.settings import Settings
from app.storage import ObjectStorage

database = storage = detector = settings = None


def initialize_worker():
    global database, storage, detector, settings
    if detector is not None:
        return
    # Lazy initialization avoids Celery's four-second worker_process_init limit.
    config = Settings.from_environment()
    if not config.database_url:
        raise RuntimeError("The worker requires PostgreSQL and S3 configuration.")
    db = Database(config.database_url)
    objects = None
    try:
        db.check(schema=True)
        objects = ObjectStorage(config)
        objects.initialize()
        model = SignatureDetector(objects.prepare_model(config))
    except Exception:
        db.close()
        if objects:
            objects.client.close()
        raise
    database, storage, detector, settings = db, objects, model, config


@worker_process_shutdown.connect
def close_worker(**kwargs):
    global database, storage, detector, settings
    if database:
        database.close()
    if storage:
        storage.client.close()
    database = storage = detector = settings = None


@celery_app.task(name="app.tasks.process_signature_job", bind=True, max_retries=3)
def process_signature_job(self, job_id: str):
    try:
        initialize_worker()
        with database.sessions() as session:
            process_job(
                job_id,
                session,
                settings,
                storage,
                detector,
                final_attempt=self.request.retries >= self.max_retries,
            )
    except (JobIntegrityError, InvalidDocument):
        raise  # Already marked failed; corrupt artifacts cannot succeed on retry.
    except Exception as error:
        raise self.retry(exc=error, countdown=min(60, 10 * 2**self.request.retries)) from error
