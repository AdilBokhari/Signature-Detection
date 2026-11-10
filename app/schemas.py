from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, field_validator


class Registration(BaseModel):
    email: EmailStr = Field(max_length=254)
    name: str = Field(default="User", min_length=1, max_length=100)
    password: SecretStr = Field(min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def nonempty_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Name cannot be blank.")
        return value.strip()


class Login(BaseModel):
    email: EmailStr = Field(max_length=254)
    password: SecretStr = Field(min_length=1, max_length=128)


class UserView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    name: str
    created_at: datetime


class TokenView(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_at: datetime


class DetectionView(BaseModel):
    box: tuple[float, float, float, float]
    score: float
    label: str = "signature"


class ResultView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    detection_count: int
    detections: list[DetectionView]
    width: int
    height: int
    inference_ms: float
    output_sha256: str
    created_at: datetime
    image_url: str


class JobView(BaseModel):
    id: UUID
    status: Literal["pending", "running", "succeeded", "failed"]
    original_filename: str
    model_sha256: str
    input_sha256: str
    confidence: float
    nms_iou: float
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    input_url: str
    result: ResultView | None


class JobList(BaseModel):
    items: list[JobView]
    offset: int
    limit: int
    has_more: bool
