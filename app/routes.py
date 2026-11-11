from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.dependencies import SessionDependency, UserDependency
from app.jobs import create_job, owned_job, read_upload, run_job, view_job
from app.models import AccessSession, Job, Result, User, now
from app.schemas import JobList, JobView, Login, Registration, TokenView, UserView
from app.security import hash_password, token_hash, verify_password

router = APIRouter()
DUMMY_HASH = hash_password("dummy-login-password-only")


@router.post("/users", response_model=UserView, status_code=201, tags=["Users"])
def register(body: Registration, session: SessionDependency):
    user = User(
        email=str(body.email).lower(),
        name=body.name,
        password_hash=hash_password(body.password.get_secret_value()),
    )
    session.add(user)
    try:
        session.commit()
    except IntegrityError as error:
        session.rollback()
        raise HTTPException(409, "An account with this email already exists.") from error
    return user


@router.post("/auth/login", response_model=TokenView, tags=["Authentication"])
def login(body: Login, request: Request, session: SessionDependency, response: Response):
    user = session.scalar(select(User).where(User.email == str(body.email).lower()))
    valid = verify_password(
        body.password.get_secret_value(), user.password_hash if user else DUMMY_HASH
    )
    if not valid or user is None:
        raise HTTPException(401, "Incorrect email or password.")
    token = secrets.token_urlsafe(32)
    expiry = now() + timedelta(hours=request.app.state.settings.session_hours)
    session.add(AccessSession(token_hash=token_hash(token), user_id=user.id, expires_at=expiry))
    session.execute(
        delete(AccessSession).where(
            AccessSession.user_id == user.id, AccessSession.expires_at <= now()
        )
    )
    session.commit()
    response.headers["Cache-Control"] = "no-store"
    return TokenView(access_token=token, expires_at=expiry)


@router.post("/auth/logout", status_code=204, tags=["Authentication"])
def logout(request: Request, user: UserDependency, session: SessionDependency):
    token = request.headers["Authorization"].split(None, 1)[1]
    session.execute(
        delete(AccessSession).where(
            AccessSession.token_hash == token_hash(token), AccessSession.user_id == user.id
        )
    )
    session.commit()


@router.get("/users/me", response_model=UserView, tags=["Users"])
def me(user: UserDependency):
    return user


@router.post(
    "/jobs",
    response_model=JobView,
    status_code=201,
    tags=["Jobs"],
    summary="Submit a document for signature detection",
    responses={202: {"model": JobView, "description": "Queued; poll GET /jobs/{id}."}},
)
def submit_job(
    request: Request,
    response: Response,
    user: UserDependency,
    session: SessionDependency,
    file: Annotated[UploadFile, File(description="One document image.")],
    confidence: Annotated[float, Query(ge=0.01, le=1)] = 0.25,
    nms_iou: Annotated[float, Query(ge=0.01, le=1)] = 0.65,
):
    payload = read_upload(file, request.app.state.settings.max_upload_bytes)
    if request.app.state.settings.job_execution == "inline":
        job, result, _ = run_job(
            request, session, user.id, payload, file.filename or "document", confidence, nms_iou
        )
        return view_job(session, job, result)

    job = create_job(
        request,
        session,
        user.id,
        payload,
        file.filename or "document",
        confidence,
        nms_iou,
    )

    try:
        # Import only in queue mode: Vercel's inline app needs no broker or worker.
        from app.tasks import process_signature_job

        process_signature_job.apply_async(args=[str(job.id)], task_id=str(job.id))
    except Exception as error:
        session.rollback()
        failed_job = session.scalar(select(Job).where(Job.id == job.id).with_for_update())
        if failed_job is not None and failed_job.status == "pending":
            failed_job.status = "failed"
            failed_job.error = "Background job submission failed."
            failed_job.finished_at = now()
            session.commit()
        raise HTTPException(
            503, {"message": "Background job submission failed.", "job_id": str(job.id)}
        ) from error

    response.status_code = 202
    response.headers["Location"] = f"/jobs/{job.id}"
    session.refresh(job)
    return view_job(session, job)


@router.get("/jobs", response_model=JobList, tags=["Jobs"])
def list_jobs(
    user: UserDependency,
    session: SessionDependency,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    rows = session.execute(
        select(Job, Result)
        .outerjoin(Result, Result.job_id == Job.id)
        .where(Job.user_id == user.id)
        .order_by(Job.created_at.desc(), Job.id.desc())
        .offset(offset)
        .limit(limit + 1)
    ).all()
    return JobList(
        items=[view_job(session, job, result) for job, result in rows[:limit]],
        offset=offset,
        limit=limit,
        has_more=len(rows) > limit,
    )


@router.get("/jobs/{job_id}", response_model=JobView, tags=["Jobs"])
def job_details(job_id: uuid.UUID, user: UserDependency, session: SessionDependency):
    return view_job(session, owned_job(session, job_id, user.id))


@router.get(
    "/jobs/{job_id}/images/{kind}",
    tags=["Results"],
    response_class=Response,
    responses={200: {"content": {"image/png": {}, "application/octet-stream": {}}}},
)
def download_image(
    job_id: uuid.UUID,
    kind: Literal["input", "output"],
    request: Request,
    user: UserDependency,
    session: SessionDependency,
):
    job = owned_job(session, job_id, user.id)
    settings = request.app.state.settings
    key, digest, content_type = job.input_key, job.input_sha256, "application/octet-stream"
    limit = settings.max_upload_bytes
    if kind == "output":
        result = session.scalar(select(Result).where(Result.job_id == job.id))
        if result is None:
            raise HTTPException(404, "No result is available for this job.")
        key, digest, content_type = result.output_key, result.output_sha256, "image/png"
        limit = settings.max_image_pixels * 4 + 1024 * 1024
    data = request.app.state.storage.get(settings.s3_images_bucket, key, limit)
    if hashlib.sha256(data).hexdigest() != digest:
        raise HTTPException(503, "Stored image checksum mismatch.")
    filename = "prediction.png" if kind == "output" else "document.bin"
    return Response(
        data,
        media_type=content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/jobs/{job_id}/result-link", tags=["Results"])
def result_link(
    job_id: uuid.UUID,
    request: Request,
    user: UserDependency,
    session: SessionDependency,
    response: Response,
):
    """Authorize the owner before issuing a short-lived private S3 image link."""
    job = owned_job(session, job_id, user.id)
    result = session.scalar(select(Result).where(Result.job_id == job.id))
    if result is None:
        raise HTTPException(404, "No result is available for this job.")
    response.headers["Cache-Control"] = "no-store"
    if not request.app.state.settings.direct_image_urls:
        return {"url": f"/jobs/{job.id}/images/output", "expires_in": None}
    url = request.app.state.storage.client.generate_presigned_url(
        "get_object",
        Params={
            "Bucket": request.app.state.settings.s3_images_bucket,
            "Key": result.output_key,
            "ResponseContentType": "image/png",
            "ResponseContentDisposition": 'attachment; filename="prediction.png"',
        },
        ExpiresIn=300,
    )
    return {"url": url, "expires_in": 300}


@router.get("/models/current", tags=["Models"])
def current_model(request: Request, user: UserDependency):
    detector = request.app.state.detector
    storage = request.app.state.storage
    weights, metadata = storage.model_keys(detector.sha256)
    return {
        "sha256": detector.sha256,
        "bucket": request.app.state.settings.s3_models_bucket,
        "weights_key": weights,
        "metadata_key": metadata,
        "metadata": detector.metadata,
    }


@router.get("/models/current/artifacts/{kind}", tags=["Models"], response_class=Response)
def download_model(kind: Literal["weights", "metadata"], request: Request, user: UserDependency):
    weights_key, metadata_key = request.app.state.storage.model_keys(
        request.app.state.detector.sha256
    )
    data = request.app.state.storage.get(
        request.app.state.settings.s3_models_bucket,
        weights_key if kind == "weights" else metadata_key,
        64 * 1024 * 1024,
    )
    if kind == "weights" and hashlib.sha256(data).hexdigest() != request.app.state.detector.sha256:
        raise HTTPException(503, "Stored model checksum mismatch.")
    return Response(
        data,
        media_type="application/octet-stream" if kind == "weights" else "application/json",
        headers={
            "Content-Disposition": f'attachment; filename="{"model.pth" if kind == "weights" else "metadata.json"}"',
            "Cache-Control": "no-store",
        },
    )
