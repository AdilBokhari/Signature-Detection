from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from dataclasses import replace
from pathlib import Path

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError, EndpointConnectionError

from app.settings import Settings


class ObjectStorage:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            region_name=settings.s3_region,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            aws_session_token=settings.s3_session_token,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=30,
                retries={"max_attempts": 2},
            ),
        )

    def initialize(self) -> None:
        for attempt in range(30):
            try:
                self._initialize()
                return
            except EndpointConnectionError:
                if attempt == 29:
                    raise
                time.sleep(1)

    def _initialize(self) -> None:
        for bucket in (self.settings.s3_images_bucket, self.settings.s3_models_bucket):
            try:
                self.client.head_bucket(Bucket=bucket)
            except ClientError as error:
                if not self.settings.s3_create_buckets or error.response["Error"]["Code"] not in {
                    "404",
                    "NoSuchBucket",
                    "NotFound",
                }:
                    raise
                arguments = {"Bucket": bucket}
                if self.settings.s3_region != "us-east-1":
                    arguments["CreateBucketConfiguration"] = {
                        "LocationConstraint": self.settings.s3_region
                    }
                try:
                    self.client.create_bucket(**arguments)
                except ClientError as concurrent:
                    if concurrent.response["Error"]["Code"] != "BucketAlreadyOwnedByYou":
                        raise

    def check(self) -> None:
        for bucket in (self.settings.s3_images_bucket, self.settings.s3_models_bucket):
            self.client.head_bucket(Bucket=bucket)

    def put(self, bucket: str, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            Metadata={"sha256": hashlib.sha256(data).hexdigest()},
        )

    def get(self, bucket: str, key: str, limit: int) -> bytes:
        reply = self.client.get_object(Bucket=bucket, Key=key)
        body = reply["Body"]
        try:
            if reply["ContentLength"] > limit:
                raise RuntimeError("Stored object exceeds the configured read limit.")
            data = body.read(limit + 1)
            if len(data) > limit:
                raise RuntimeError("Stored object exceeds the configured read limit.")
            return data
        finally:
            body.close()

    def delete(self, bucket: str, key: str) -> None:
        self.client.delete_object(Bucket=bucket, Key=key)

    @staticmethod
    def model_keys(digest: str) -> tuple[str, str]:
        return f"models/{digest}/model.pth", f"models/{digest}/metadata.json"

    def publish_model(self, settings: Settings, digest: str) -> tuple[str, str]:
        keys = self.model_keys(digest)
        for key, path, content_type in zip(
            keys,
            (settings.model_path, settings.metadata_path),
            ("application/octet-stream", "application/json"),
            strict=True,
        ):
            data = path.read_bytes()
            checksum = hashlib.sha256(data).hexdigest()
            try:
                head = self.client.head_object(Bucket=settings.s3_models_bucket, Key=key)
                if head.get("Metadata", {}).get("sha256") == checksum:
                    continue
            except ClientError as error:
                if error.response["Error"]["Code"] not in {"404", "NoSuchKey", "NotFound"}:
                    raise
            self.put(settings.s3_models_bucket, key, data, content_type)
        return keys

    def prepare_model(self, settings: Settings) -> Settings:
        if settings.model_source == "local":
            return settings
        # Bundled metadata pins the trusted model. Never load arbitrary uploaded weights.
        expected = json.loads(settings.metadata_path.read_text(encoding="utf-8"))["weights_sha256"]
        weights_key, metadata_key = self.model_keys(expected)
        metadata = self.get(settings.s3_models_bucket, metadata_key, 1024 * 1024)
        if json.loads(metadata)["weights_sha256"] != expected:
            raise RuntimeError("Stored model metadata differs from the trusted model digest.")
        weights = self.get(settings.s3_models_bucket, weights_key, 64 * 1024 * 1024)
        if hashlib.sha256(weights).hexdigest() != expected:
            raise RuntimeError("Stored model checksum mismatch.")
        directory = settings.model_cache / expected
        directory.mkdir(parents=True, exist_ok=True)
        for name, data in (("model.pth", weights), ("metadata.json", metadata)):
            handle, temporary = tempfile.mkstemp(dir=directory)
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(data)
                os.replace(temporary, directory / name)
            finally:
                Path(temporary).unlink(missing_ok=True)
        return replace(
            settings, model_path=directory / "model.pth", metadata_path=directory / "metadata.json"
        )
