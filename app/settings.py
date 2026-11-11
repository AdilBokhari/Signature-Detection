from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def positive_integer(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be a positive integer.")
    return value


@dataclass(frozen=True)
class Settings:
    model_path: Path = ROOT / "signature_yolox/api_model/model.pth"
    metadata_path: Path = ROOT / "signature_yolox/api_model/metadata.json"
    device: str = "cpu"
    torch_threads: int = 2
    max_upload_bytes: int = 20 * 1024 * 1024
    max_image_pixels: int = 40_000_000
    database_url: str | None = None
    s3_endpoint_url: str | None = None
    s3_region: str = "us-east-1"
    s3_access_key: str | None = None
    s3_secret_key: str | None = None
    s3_session_token: str | None = None
    s3_images_bucket: str = "signature-images"
    s3_models_bucket: str = "signature-models"
    s3_create_buckets: bool = False
    model_source: str = "local"
    model_cache: Path = Path(tempfile.gettempdir()) / "signature-model-cache"
    session_hours: int = 24
    direct_image_urls: bool = False
    job_execution: str = "inline"

    @classmethod
    def from_environment(cls) -> Settings:
        model = Path(os.getenv("SIGNATURE_MODEL_PATH", str(cls.model_path))).resolve()
        metadata = Path(
            os.getenv("SIGNATURE_MODEL_METADATA", str(model.with_name("metadata.json")))
        )
        device = os.getenv("SIGNATURE_DEVICE", "cpu").lower()
        if device not in {"cpu", "cuda", "auto"}:
            raise ValueError("SIGNATURE_DEVICE must be cpu, cuda, or auto.")
        database_url = os.getenv("DATABASE_URL") or None
        if database_url and not database_url.startswith("postgresql+psycopg://"):
            raise ValueError("DATABASE_URL must use postgresql+psycopg://.")
        model_source = os.getenv("SIGNATURE_MODEL_SOURCE", "local").lower()
        if model_source not in {"local", "s3"}:
            raise ValueError("SIGNATURE_MODEL_SOURCE must be local or s3.")
        if model_source == "s3" and not database_url:
            raise ValueError("S3 model loading requires DATABASE_URL and storage configuration.")
        # Custom names avoid inheriting the hosting platform's placeholder AWS credentials.
        custom_access_key = os.getenv("S3_ACCESS_KEY_ID") or None
        custom_secret_key = os.getenv("S3_SECRET_ACCESS_KEY") or None
        if bool(custom_access_key) != bool(custom_secret_key):
            raise ValueError("Set both S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY.")
        job_execution = os.getenv("SIGNATURE_JOB_EXECUTION", "inline").lower()
        if job_execution not in {"inline", "celery"}:
            raise ValueError("SIGNATURE_JOB_EXECUTION must be inline or celery.")
        if job_execution == "celery" and not (database_url and os.getenv("CELERY_BROKER_URL")):
            raise ValueError("Celery execution requires DATABASE_URL and CELERY_BROKER_URL.")
        return cls(
            model_path=model,
            metadata_path=metadata.resolve(),
            device=device,
            torch_threads=positive_integer("SIGNATURE_TORCH_THREADS", 2),
            max_upload_bytes=min(
                positive_integer("SIGNATURE_MAX_UPLOAD_MB", 20) * 1024 * 1024,
                4 * 1024 * 1024 if os.getenv("VERCEL") else 20 * 1024 * 1024,
            ),
            max_image_pixels=positive_integer("SIGNATURE_MAX_IMAGE_PIXELS", 40_000_000),
            database_url=database_url,
            job_execution=job_execution,
            s3_endpoint_url=os.getenv("S3_ENDPOINT_URL") or None,
            s3_region=os.getenv("S3_REGION") or os.getenv("AWS_DEFAULT_REGION", "us-east-1"),
            s3_access_key=custom_access_key or os.getenv("AWS_ACCESS_KEY_ID") or None,
            s3_secret_key=custom_secret_key or os.getenv("AWS_SECRET_ACCESS_KEY") or None,
            s3_session_token=(
                os.getenv("S3_SESSION_TOKEN") or None
                if custom_access_key
                else os.getenv("AWS_SESSION_TOKEN") or None
            ),
            s3_images_bucket=os.getenv("S3_IMAGES_BUCKET", "signature-images"),
            s3_models_bucket=os.getenv("S3_MODELS_BUCKET", "signature-models"),
            s3_create_buckets=os.getenv("S3_CREATE_BUCKETS", "false").lower() == "true",
            model_source=model_source,
            model_cache=Path(os.getenv("SIGNATURE_MODEL_CACHE", str(cls.model_cache))),
            session_hours=positive_integer("AUTH_SESSION_HOURS", 24),
            direct_image_urls=os.getenv(
                "S3_DIRECT_IMAGE_URLS", "true" if os.getenv("VERCEL") else "false"
            ).lower()
            == "true",
        )
