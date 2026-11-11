from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware import Middleware

from app.database import Database
from app.dependencies import prediction_user
from app.detector import InvalidDocument, SignatureDetector
from app.jobs import read_upload, run_job
from app.models import ModelArtifact, User
from app.routes import router
from app.settings import ROOT, Settings
from app.storage import ObjectStorage

LOGGER = logging.getLogger(__name__)


class BodyLimitMiddleware:
    """Limit multipart bodies before the parser can spool unbounded uploads to disk."""

    def __init__(self, app, max_bytes: int):
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get("method") != "POST":
            return await self.app(scope, receive, send)
        headers = dict(scope.get("headers", []))
        length = headers.get(b"content-length")
        if length is not None:
            try:
                too_large = int(length) > self.max_bytes
            except ValueError:
                return await JSONResponse({"detail": "Invalid Content-Length."}, status_code=400)(
                    scope, receive, send
                )
            if too_large:
                return await JSONResponse(
                    {"detail": "Upload exceeds the request size limit."}, status_code=413
                )(scope, receive, send)
        received = 0

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    # FastAPI preserves HTTPException while translating arbitrary
                    # receive errors into a generic multipart parsing error.
                    raise HTTPException(413, "Upload exceeds the request size limit.")
            return message

        await self.app(scope, limited_receive, send)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_environment()

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.settings = settings
        application.state.database = None
        application.state.storage = None
        try:
            model_settings = settings
            if settings.database_url:
                database = Database(settings.database_url)
                application.state.database = database
                database.check(schema=True)
                storage = ObjectStorage(settings)
                application.state.storage = storage
                storage.initialize()
                model_settings = storage.prepare_model(settings)
            detector = SignatureDetector(model_settings)
            application.state.detector = detector
            if settings.database_url:
                weights_key, metadata_key = storage.publish_model(model_settings, detector.sha256)
                with database.sessions.begin() as session:
                    session.execute(
                        insert(ModelArtifact)
                        .values(
                            sha256=detector.sha256,
                            weights_key=weights_key,
                            metadata_key=metadata_key,
                            metadata_json=detector.metadata,
                        )
                        .on_conflict_do_nothing(index_elements=["sha256"])
                    )
            yield
        finally:
            if application.state.database:
                application.state.database.close()
            if application.state.storage:
                application.state.storage.client.close()
            if hasattr(application.state, "detector"):
                del application.state.detector

    application = FastAPI(
        title="Signature Detection API",
        version="2.0.0",
        description=(
            "Upload a document image to locate handwritten signatures using the trained "
            "official YOLOX-Tiny model. The response is the annotated PNG at the document's "
            "original, EXIF-oriented dimensions. This detects signatures; it does not verify identity. "
            "With DATABASE_URL configured, sign up at POST /users, log in at POST /auth/login, "
            "and enter the bearer token in Authorize. Predictions then save user-owned jobs and "
            "results in PostgreSQL and images/model artifacts in S3-compatible storage. "
            "POST /jobs returns 201 with a result in inline mode (the Vercel default), or "
            "202 in Celery mode; poll GET /jobs/{id} until succeeded or failed. "
            "POST /predict always returns a PNG synchronously."
        ),
        lifespan=lifespan,
        middleware=[
            Middleware(BodyLimitMiddleware, max_bytes=settings.max_upload_bytes + 256 * 1024)
        ],
        swagger_ui_parameters={"displayRequestDuration": True},
    )
    application.include_router(router)
    application.mount("/static", StaticFiles(directory=ROOT / "app/static"), name="static")

    @application.exception_handler(SQLAlchemyError)
    async def database_error(request: Request, error: SQLAlchemyError):
        LOGGER.exception("Database operation failed", exc_info=error)
        return JSONResponse({"detail": "Database operation unavailable."}, status_code=503)

    @application.exception_handler(BotoCoreError)
    @application.exception_handler(ClientError)
    async def storage_error(request: Request, error: Exception):
        LOGGER.exception("Object storage operation failed", exc_info=error)
        return JSONResponse({"detail": "Object storage is unavailable."}, status_code=503)

    @application.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError):
        # Validation details must not reflect submitted passwords or tokens.
        return JSONResponse(
            {
                "detail": [
                    {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
                    for item in error.errors()
                ]
            },
            status_code=422,
        )

    @application.get("/", include_in_schema=False)
    @application.get("/login", include_in_schema=False)
    @application.get("/signup", include_in_schema=False)
    @application.get("/workspace", include_in_schema=False)
    async def index():
        return FileResponse(
            ROOT / "app/static/index.html",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": (
                    "default-src 'self'; img-src 'self' blob: https:; "
                    "script-src 'self'; style-src 'self'; connect-src 'self'; "
                    "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
                ),
            },
        )

    @application.get("/ui/config", include_in_schema=False)
    def ui_config():
        return {
            "max_upload_bytes": settings.max_upload_bytes,
            "accounts_enabled": bool(settings.database_url),
        }

    @application.get("/health", tags=["Service"], summary="Model readiness and upload limits")
    def health(request: Request):
        detector = request.app.state.detector
        if request.app.state.database:
            try:
                request.app.state.database.check()
                request.app.state.storage.check()
            except Exception:
                LOGGER.exception("Persistence readiness check failed")
                return JSONResponse(
                    {"status": "unavailable", "persistence": "unavailable"}, status_code=503
                )
        return {
            "status": "ready",
            "model": "yolox-tiny",
            "classes": ["signature"],
            "device": str(detector.device),
            "input_size": list(detector.input_size),
            "model_sha256": detector.sha256,
            "max_upload_bytes": settings.max_upload_bytes,
            "max_image_pixels": settings.max_image_pixels,
            "persistence": "ready" if settings.database_url else "disabled",
        }

    @application.post(
        "/predict",
        tags=["Detection"],
        summary="Return a document image with signature predictions",
        response_class=Response,
        responses={
            200: {
                "description": "Annotated PNG. Zero detections returns an unmarked document PNG.",
                "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}},
                "headers": {
                    "X-Detection-Count": {"schema": {"type": "integer"}},
                    "X-Inference-Time-Ms": {"schema": {"type": "number"}},
                },
            },
            400: {"description": "Empty upload or malformed request."},
            413: {"description": "Upload or decoded image exceeds the configured limit."},
            415: {"description": "Unsupported or unreadable image."},
            422: {"description": "Missing file, invalid threshold, or multipage image."},
            503: {"description": "Inference resources are unavailable."},
        },
    )
    def predict(
        request: Request,
        file: Annotated[
            UploadFile,
            File(
                description="JPEG, PNG, WEBP, BMP, or single-page TIFF document. Default limit: 20 MiB."
            ),
        ],
        confidence: Annotated[
            float,
            Query(ge=0.01, le=1.0, description="Minimum objectness × class-confidence score."),
        ] = 0.25,
        nms_iou: Annotated[
            float,
            Query(
                ge=0.01,
                le=1.0,
                description="Overlap threshold for suppressing duplicate predictions.",
            ),
        ] = 0.65,
        user: Annotated[User | None, Depends(prediction_user)] = None,
    ):
        payload = read_upload(file, settings.max_upload_bytes)
        job_id = None
        if user is not None:
            with request.app.state.database.sessions() as session:
                job, _, prediction = run_job(
                    request,
                    session,
                    user.id,
                    payload,
                    file.filename or "document",
                    confidence,
                    nms_iou,
                )
                job_id = str(job.id)
        else:
            prediction = None
        try:
            if prediction is None:
                prediction = request.app.state.detector.predict(payload, confidence, nms_iou)
        except InvalidDocument as error:
            raise HTTPException(error.status_code, str(error)) from error
        except RuntimeError as error:
            LOGGER.exception("Model inference failed")
            raise HTTPException(
                503, "Model inference is unavailable; check the server log."
            ) from error
        return Response(
            content=prediction.png,
            media_type="image/png",
            headers={
                "Content-Disposition": 'inline; filename="prediction.png"',
                "X-Detection-Count": str(prediction.count),
                "X-Inference-Time-Ms": f"{prediction.inference_ms:.2f}",
                "X-Image-Width": str(prediction.width),
                "X-Image-Height": str(prediction.height),
                "Cache-Control": "no-store",
                **({"X-Job-ID": job_id} if job_id else {}),
            },
        )

    return application


app = create_app()
