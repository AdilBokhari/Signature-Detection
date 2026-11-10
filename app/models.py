from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, CheckConstraint, DateTime, Float, ForeignKey, Integer, String, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    password_hash: Mapped[str] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class AccessSession(Base):
    __tablename__ = "access_sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ModelArtifact(Base):
    __tablename__ = "model_artifacts"
    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    weights_key: Mapped[str] = mapped_column(String(256))
    metadata_key: Mapped[str] = mapped_column(String(256))
    metadata_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("status IN ('pending','running','succeeded','failed')", name="job_status"),
        CheckConstraint("confidence >= 0.01 AND confidence <= 1", name="job_confidence"),
        CheckConstraint("nms_iou >= 0.01 AND nms_iou <= 1", name="job_nms_iou"),
    )
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), index=True)
    model_sha256: Mapped[str] = mapped_column(ForeignKey("model_artifacts.sha256"))
    status: Mapped[str] = mapped_column(String(16), default="pending", index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    input_key: Mapped[str] = mapped_column(String(256), unique=True)
    input_sha256: Mapped[str] = mapped_column(String(64))
    confidence: Mapped[float] = mapped_column(Float)
    nms_iou: Mapped[float] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(String(256))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Result(Base):
    __tablename__ = "results"
    __table_args__ = (CheckConstraint("detection_count >= 0", name="result_count"),)
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    job_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("jobs.id"), unique=True)
    output_key: Mapped[str] = mapped_column(String(256), unique=True)
    output_sha256: Mapped[str] = mapped_column(String(64))
    detection_count: Mapped[int] = mapped_column(Integer)
    detections: Mapped[list] = mapped_column(JSON)
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    inference_ms: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
