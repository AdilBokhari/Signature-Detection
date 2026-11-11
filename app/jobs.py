from __future__ import annotations

import hashlib
import logging
import uuid

from fastapi import HTTPException, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.detector import InvalidDocument, decode_document
from app.models import Job, Result, now
from app.schemas import JobView, ResultView

LOGGER = logging.getLogger(__name__)


class JobIntegrityError(RuntimeError):
    """Permanent mismatch between a queued job and its trusted artifacts."""


def read_upload(file: UploadFile, maximum: int) -> bytes:
    payload = file.file.read(maximum + 1)
    if len(payload) > maximum:
        raise HTTPException(413, "Uploaded image exceeds the configured file size limit.")
    return payload


def view_job(session: Session, job: Job, result: Result | None = None) -> JobView:
    if result is None and job.status == "succeeded":
        result = session.scalar(select(Result).where(Result.job_id == job.id))
    output = None
    if result:
        output = ResultView(
            id=result.id,
            detection_count=result.detection_count,
            detections=result.detections,
            width=result.width,
            height=result.height,
            inference_ms=result.inference_ms,
            output_sha256=result.output_sha256,
            created_at=result.created_at,
            image_url=f"/jobs/{job.id}/images/output",
        )
    return JobView(
        id=job.id,
        status=job.status,
        original_filename=job.original_filename,
        model_sha256=job.model_sha256,
        input_sha256=job.input_sha256,
        confidence=job.confidence,
        nms_iou=job.nms_iou,
        error=job.error,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        input_url=f"/jobs/{job.id}/images/input",
        result=output,
    )


def owned_job(session: Session, identifier: uuid.UUID, user_id: uuid.UUID) -> Job:
    job = session.scalar(select(Job).where(Job.id == identifier, Job.user_id == user_id))
    if job is None:
        raise HTTPException(404, "Job not found.")
    return job


def run_job(
    request: Request,
    session: Session,
    user_id: uuid.UUID,
    payload: bytes,
    filename: str,
    confidence: float,
    nms_iou: float,
):
    settings = request.app.state.settings
    try:
        decode_document(payload, settings.max_image_pixels)
    except InvalidDocument as error:
        raise HTTPException(error.status_code, str(error)) from error
    identifier = uuid.uuid4()
    job = Job(
        id=identifier,
        user_id=user_id,
        model_sha256=request.app.state.detector.sha256,
        original_filename=filename.replace("\\", "/").rsplit("/", 1)[-1][:255] or "document",
        input_key=f"users/{user_id}/jobs/{identifier}/input",
        input_sha256=hashlib.sha256(payload).hexdigest(),
        confidence=confidence,
        nms_iou=nms_iou,
    )
    session.add(job)
    session.commit()
    storage = request.app.state.storage
    output_key = f"users/{user_id}/jobs/{identifier}/prediction.png"
    output_written = False
    try:
        storage.put(settings.s3_images_bucket, job.input_key, payload, "application/octet-stream")
        job.status, job.started_at = "running", now()
        session.commit()
        prediction = request.app.state.detector.predict(payload, confidence, nms_iou)
        output_written = True
        storage.put(settings.s3_images_bucket, output_key, prediction.png, "image/png")
        result = Result(
            job_id=job.id,
            output_key=output_key,
            output_sha256=hashlib.sha256(prediction.png).hexdigest(),
            detection_count=prediction.count,
            detections=[
                {"box": list(item.box), "score": item.score, "label": "signature"}
                for item in prediction.detections
            ],
            width=prediction.width,
            height=prediction.height,
            inference_ms=prediction.inference_ms,
        )
        session.add(result)
        job.status, job.finished_at = "succeeded", now()
        session.commit()
        return job, result, prediction
    except Exception as error:
        session.rollback()
        LOGGER.exception("Persisted prediction failed for job %s", identifier)
        if output_written:
            try:
                storage.delete(settings.s3_images_bucket, output_key)
            except Exception:
                LOGGER.exception("Could not remove uncommitted output for job %s", identifier)
        try:
            failed = session.get(Job, identifier)
            failed.status, failed.error, failed.finished_at = (
                "failed",
                "Prediction or storage operation failed.",
                now(),
            )
            session.commit()
        except Exception:
            session.rollback()
            LOGGER.exception("Could not record failed status for job %s", identifier)
        raise HTTPException(
            503,
            {
                "message": "Job could not complete. Check its status and server logs.",
                "job_id": str(identifier),
            },
        ) from error


def create_job(request, session, user_id, payload, filename, confidence, nms_iou):
    """Store an input before publishing its identifier to the broker."""
    settings = request.app.state.settings
    try:
        decode_document(payload, settings.max_image_pixels)
    except InvalidDocument as error:
        raise HTTPException(error.status_code, str(error)) from error
    identifier = uuid.uuid4()
    job = Job(
        id=identifier,
        user_id=user_id,
        model_sha256=request.app.state.detector.sha256,
        original_filename=filename.replace("\\", "/").rsplit("/", 1)[-1][:255] or "document",
        input_key=f"users/{user_id}/jobs/{identifier}/input",
        input_sha256=hashlib.sha256(payload).hexdigest(),
        confidence=confidence,
        nms_iou=nms_iou,
    )
    session.add(job)
    session.commit()
    try:
        request.app.state.storage.put(
            settings.s3_images_bucket, job.input_key, payload, "application/octet-stream"
        )
    except Exception as error:
        session.rollback()
        job = session.get(Job, identifier)
        job.status, job.error, job.finished_at = (
            "failed",
            "Could not store uploaded document.",
            now(),
        )
        session.commit()
        raise HTTPException(
            503, {"message": "Could not store uploaded document.", "job_id": str(identifier)}
        ) from error
    return job


def process_job(job_id, session, settings, storage, detector, *, final_attempt=False):
    """Retain a PostgreSQL row lock through result commit to serialize deliveries.

    A killed worker loses its transaction and lock, so redelivery can resume.
    Pollers see pending until commit; no stale-running timeout is needed.
    """
    identifier = uuid.UUID(str(job_id))
    job = session.scalar(select(Job).where(Job.id == identifier).with_for_update())
    if job is None or job.status in {"succeeded", "failed"}:
        session.rollback()
        return
    output_key = f"users/{job.user_id}/jobs/{job.id}/prediction.png"
    output_attempted = False
    try:
        # Keep the outer row lock during error cleanup/status updates.
        with session.begin_nested():
            job.status, job.started_at, job.error = "running", now(), None
            if job.model_sha256 != detector.sha256:
                raise JobIntegrityError("Queued model checksum differs from worker model.")
            payload = storage.get(
                settings.s3_images_bucket, job.input_key, settings.max_upload_bytes
            )
            if hashlib.sha256(payload).hexdigest() != job.input_sha256:
                raise JobIntegrityError("Stored input checksum mismatch.")
            prediction = detector.predict(payload, job.confidence, job.nms_iou)
            output_attempted = True
            storage.put(settings.s3_images_bucket, output_key, prediction.png, "image/png")
            session.add(
                Result(
                    job_id=job.id,
                    output_key=output_key,
                    output_sha256=hashlib.sha256(prediction.png).hexdigest(),
                    detection_count=prediction.count,
                    detections=[
                        {"box": list(item.box), "score": item.score, "label": "signature"}
                        for item in prediction.detections
                    ],
                    width=prediction.width,
                    height=prediction.height,
                    inference_ms=prediction.inference_ms,
                )
            )
            job.status, job.finished_at = "succeeded", now()
            session.flush()
        session.commit()
    except Exception as error:
        LOGGER.exception("Queued prediction failed for job %s", identifier)
        if output_attempted:
            try:
                storage.delete(settings.s3_images_bucket, output_key)
            except Exception:
                LOGGER.exception("Could not clean uncommitted output for job %s", identifier)
        permanent = isinstance(error, (JobIntegrityError, InvalidDocument))
        job.status = "failed" if final_attempt or permanent else "pending"
        job.error = "Prediction or storage operation failed." if job.status == "failed" else None
        job.finished_at = now() if job.status == "failed" else None
        session.commit()
        raise
