from app.celery_app import celery_app
from app.tasks import process_signature_job


if __name__ == "__main__":
    celery_app.worker_main(
        [
            "worker",
            "--loglevel=info",
            "--concurrency=1",
            "--queues=celery",
        ]
    )