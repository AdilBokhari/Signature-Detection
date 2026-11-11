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
    job = session.scalar(
        select(Job).where(Job.id == identifier, Job.user_id == user_id)
    )
    if job is None:
        raise HTTPException(404, "Job not found.")
    return job


def create_job(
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
        original_filename=filename.replace("\\", "/").rsplit("/", 1)[-1][:255]
        or "document",
        input_key=f"users/{user_id}/jobs/{identifier}/input",
        input_sha256=hashlib.sha256(payload).hexdigest(),
        confidence=confidence,
        nms_iou=nms_iou,
        status="pending",
    )

    session.add(job)
    session.commit()

    try:
        request.app.state.storage.put(
            settings.s3_images_bucket,
            job.input_key,
            payload,
            "application/octet-stream",
        )
    except Exception as error:
        session.rollback()
        job = session.get(Job, identifier)
        job.status = "failed"
        job.error = "Could not store uploaded document."
        job.finished_at = now()
        session.commit()
        raise HTTPException(503, "Could not store uploaded document.") from error

    return job


def process_job(job_id: str, session: Session, settings, storage, detector):
    identifier = uuid.UUID(job_id)
    job = session.get(Job, identifier)

    if job is None or job.status != "pending":
        return

    job.status = "running"
    job.started_at = now()
    session.commit()

    output_key = (
        f"users/{job.user_id}/jobs/{job.id}/prediction.png"
    )

    try:
        payload = storage.get(
            settings.s3_images_bucket,
            job.input_key,
            settings.max_upload_bytes,
        )

        prediction = detector.predict(
            payload,
            job.confidence,
            job.nms_iou,
        )

        storage.put(
            settings.s3_images_bucket,
            output_key,
            prediction.png,
            "image/png",
        )

        result = Result(
            job_id=job.id,
            output_key=output_key,
            output_sha256=hashlib.sha256(prediction.png).hexdigest(),
            detection_count=prediction.count,
            detections=[
                {
                    "box": list(item.box),
                    "score": item.score,
                    "label": "signature",
                }
                for item in prediction.detections
            ],
            width=prediction.width,
            height=prediction.height,
            inference_ms=prediction.inference_ms,
        )

        session.add(result)
        job.status = "succeeded"
        job.finished_at = now()
        session.commit()

    except Exception:
        session.rollback()
        LOGGER.exception("Prediction failed for job %s", identifier)

        failed_job = session.get(Job, identifier)
        if failed_job:
            failed_job.status = "failed"
            failed_job.error = "Prediction or storage operation failed."
            failed_job.finished_at = now()
            session.commit()