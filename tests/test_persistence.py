"""Real PostgreSQL/S3 tests; opt in with TEST_DATABASE_URL and TEST_S3_ENDPOINT_URL."""

from __future__ import annotations

import hashlib
import io
import os
import uuid
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import event, select
from sqlalchemy.exc import SQLAlchemyError

from app.main import create_app
from app.models import AccessSession, Job, Result, User, now
from app.security import token_hash
from app.settings import ROOT, Settings

pytestmark = pytest.mark.skipif(
    not (os.getenv("TEST_DATABASE_URL") and os.getenv("TEST_S3_ENDPOINT_URL")),
    reason="Run scripts/test_persistence.py with local PostgreSQL/S3, or configure TEST_* endpoints.",
)


@pytest.fixture(scope="module")
def persistent_settings():
    url = os.environ["TEST_DATABASE_URL"]
    with patch.dict(os.environ, {"DATABASE_URL": url}):
        command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
        command.check(Config(str(ROOT / "alembic.ini")))
    return Settings(
        database_url=url,
        s3_endpoint_url=os.environ["TEST_S3_ENDPOINT_URL"],
        s3_access_key=os.environ["AWS_ACCESS_KEY_ID"],
        s3_secret_key=os.environ["AWS_SECRET_ACCESS_KEY"],
        s3_images_bucket="signature-test-images",
        s3_models_bucket="signature-test-models",
        s3_create_buckets=True,
    )


@pytest.fixture(scope="module")
def persistent_client(persistent_settings):
    with TestClient(create_app(persistent_settings)) as client:
        yield client


def account(client):
    body = {
        "email": f"user-{uuid.uuid4().hex}@example.com",
        "name": "Integration User",
        "password": "correct-horse-integration-42",
    }
    response = client.post("/users", json=body)
    assert response.status_code == 201, response.text
    user = response.json()
    login = client.post("/auth/login", json={"email": body["email"], "password": body["password"]})
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]
    return user, {"Authorization": f"Bearer {token}"}, body, token


def document():
    stream = io.BytesIO()
    Image.new("RGB", (320, 180), "white").save(stream, format="PNG")
    return stream.getvalue()


def submit(client, headers):
    return client.post("/jobs", headers=headers, files={"file": ("document.png", document())})


def test_signup_login_hashes_expiry_and_logout(persistent_client):
    client = persistent_client
    user, headers, body, token = account(client)
    assert client.get("/users/me", headers=headers).json()["id"] == user["id"]
    assert "password_hash" not in user
    assert client.post("/users", json=body).status_code == 409
    with client.app.state.database.sessions() as session:
        row = session.get(User, uuid.UUID(user["id"]))
        assert row.password_hash != body["password"] and row.password_hash.startswith("scrypt$")
        assert session.get(AccessSession, token_hash(token)) is not None
        assert session.get(AccessSession, token) is None
    assert (
        client.post("/auth/login", json={"email": body["email"], "password": "wrong"}).status_code
        == 401
    )
    assert client.post("/auth/logout", headers=headers).status_code == 204
    assert client.get("/users/me", headers=headers).status_code == 401
    _, headers, _, token = account(client)
    with client.app.state.database.sessions.begin() as session:
        session.get(AccessSession, token_hash(token)).expires_at = now() - timedelta(seconds=1)
    assert client.get("/users/me", headers=headers).status_code == 401


def test_invalid_registration_does_not_echo_password(persistent_client):
    password = "pA55!"
    response = persistent_client.post(
        "/users", json={"email": "bad", "name": " ", "password": password}
    )
    assert response.status_code == 422
    assert '"input"' not in response.text
    assert password not in response.text


def test_email_password_only_signup_accepts_eight_characters(persistent_client):
    body = {"email": f"frontend-{uuid.uuid4().hex}@example.com", "password": "12345678"}
    assert persistent_client.post("/users", json=body).status_code == 201
    assert persistent_client.post("/auth/login", json=body).status_code == 200
    body["email"] = f"frontend-{uuid.uuid4().hex}@example.com"
    body["password"] = "1234567"
    assert persistent_client.post("/users", json=body).status_code == 422


def test_demo_seed_is_idempotent_and_uses_real_password_hash(
    persistent_client, persistent_settings, monkeypatch
):
    from app.security import verify_password
    from app.seed_demo import main

    monkeypatch.setattr(Settings, "from_environment", lambda: persistent_settings)
    main()
    main()
    reply = persistent_client.post(
        "/auth/login", json={"email": "temp@mail.com", "password": "12345678"}
    )
    assert reply.status_code == 200
    with persistent_client.app.state.database.sessions() as session:
        user = session.scalar(select(User).where(User.email == "temp@mail.com"))
        assert user.password_hash != "12345678"
        assert verify_password("12345678", user.password_hash)


def test_signed_result_link_is_private_owned_and_usable(persistent_client, monkeypatch):
    client = persistent_client
    _, headers, _, _ = account(client)
    job = submit(client, headers).json()
    monkeypatch.setitem(
        client.app.state._state,
        "settings",
        replace(client.app.state.settings, direct_image_urls=True),
    )
    endpoint = f"/jobs/{job['id']}/result-link"
    assert client.get(endpoint).status_code == 401
    _, other_headers, _, _ = account(client)
    assert client.get(endpoint, headers=other_headers).status_code == 404
    response = client.get(endpoint, headers=headers)
    assert response.headers["cache-control"] == "no-store"
    signed = response.json()
    assert signed["expires_in"] == 300
    assert "X-Amz-Expires=300" in signed["url"]
    with httpx.Client(trust_env=False, timeout=10) as remote:
        image = remote.get(signed["url"])
        assert image.status_code == 200
        assert hashlib.sha256(image.content).hexdigest() == job["result"]["output_sha256"]


def test_real_prediction_images_results_and_tenant_isolation(persistent_client):
    client = persistent_client
    user, headers, _, _ = account(client)
    response = submit(client, headers)
    assert response.status_code == 201, response.text
    job = response.json()
    assert job["status"] == "succeeded" and job["result"]["detection_count"] == 0
    assert job["result"]["detections"] == []
    assert job["result"]["inference_ms"] > 0
    assert client.get(job["input_url"], headers=headers).content == document()
    output = client.get(job["result"]["image_url"], headers=headers)
    assert output.status_code == 200 and output.headers["content-type"] == "image/png"
    assert hashlib.sha256(output.content).hexdigest() == job["result"]["output_sha256"]
    assert Image.open(io.BytesIO(output.content)).size == (320, 180)
    link = client.get(f"/jobs/{job['id']}/result-link", headers=headers)
    assert link.json() == {"url": job["result"]["image_url"], "expires_in": None}
    assert link.headers["cache-control"] == "no-store"
    with client.app.state.database.sessions() as session:
        row = session.get(Job, uuid.UUID(job["id"]))
        result = session.scalar(select(Result).where(Result.job_id == row.id))
        assert str(row.user_id) == user["id"] and result.output_key.endswith("prediction.png")
    listing = client.get("/jobs?limit=1", headers=headers).json()
    assert listing["items"][0]["id"] == job["id"]
    assert client.get("/jobs", headers=headers, params={"offset": 1}).json()["items"] == []
    assert client.get(f"/jobs/{job['id']}").status_code == 401
    _, other_headers, _, _ = account(client)
    assert client.get(f"/jobs/{job['id']}", headers=other_headers).status_code == 404
    assert client.get(job["input_url"], headers=other_headers).status_code == 404
    assert client.get(job["result"]["image_url"], headers=other_headers).status_code == 404
    assert client.get(f"/jobs/{job['id']}/result-link", headers=other_headers).status_code == 404
    assert client.get("/jobs", headers=other_headers).json()["items"] == []
    assert submit(client, {}).status_code == 401


def test_predict_requires_login_and_persists_same_png_contract(persistent_client):
    client = persistent_client
    assert client.post("/predict", files={"file": ("x.png", document())}).status_code == 401
    _, headers, _, _ = account(client)
    response = client.post("/predict", headers=headers, files={"file": ("x.png", document())})
    assert response.status_code == 200, response.text
    job = client.get("/jobs/" + response.headers["X-Job-ID"], headers=headers).json()
    assert client.get(job["result"]["image_url"], headers=headers).content == response.content
    bad = client.post("/jobs", headers=headers, files={"file": ("bad.txt", b"invalid")})
    assert bad.status_code == 415
    assert len(client.get("/jobs", headers=headers).json()["items"]) == 1


def test_failed_inference_is_durable(persistent_client, monkeypatch):
    client = persistent_client
    _, headers, _, _ = account(client)

    def fail(*_args):
        raise RuntimeError("simulated inference outage")

    monkeypatch.setattr(client.app.state.detector, "predict", fail)
    response = submit(client, headers)
    assert response.status_code == 503
    job = client.get("/jobs/" + response.json()["detail"]["job_id"], headers=headers).json()
    assert job["status"] == "failed" and job["result"] is None and job["finished_at"]


def test_database_result_failure_rolls_back_and_removes_output(persistent_client):
    client = persistent_client
    _, headers, _, _ = account(client)

    def fail_result(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO results"):
            raise SQLAlchemyError("simulated result commit failure")

    engine = client.app.state.database.engine
    event.listen(engine, "before_cursor_execute", fail_result)
    try:
        response = submit(client, headers)
    finally:
        event.remove(engine, "before_cursor_execute", fail_result)
    assert response.status_code == 503, response.text
    job = client.get("/jobs/" + response.json()["detail"]["job_id"], headers=headers).json()
    assert job["status"] == "failed" and job["result"] is None
    objects = client.app.state.storage.client.list_objects_v2(
        Bucket=client.app.state.settings.s3_images_bucket, Prefix="users/"
    )
    assert not any(
        job["id"] in item["Key"] and item["Key"].endswith("prediction.png")
        for item in objects.get("Contents", [])
    )


def test_readiness_detects_storage_outage(persistent_client, monkeypatch):
    def unavailable():
        raise RuntimeError("simulated storage outage")

    monkeypatch.setattr(persistent_client.app.state.storage, "check", unavailable)
    assert persistent_client.get("/health").status_code == 503


def test_uncertain_output_upload_is_cleaned_and_failed_job_is_saved(persistent_client, monkeypatch):
    client = persistent_client
    _, headers, _, _ = account(client)
    storage = client.app.state.storage
    original = storage.put

    def lose_response(bucket, key, data, content_type):
        original(bucket, key, data, content_type)
        if key.endswith("prediction.png"):
            raise RuntimeError("simulated lost successful upload response")

    monkeypatch.setattr(storage, "put", lose_response)
    response = submit(client, headers)
    assert response.status_code == 503
    job = client.get("/jobs/" + response.json()["detail"]["job_id"], headers=headers).json()
    assert job["status"] == "failed" and job["result"] is None
    assert client.get(job["input_url"], headers=headers).status_code == 200
    objects = storage.client.list_objects_v2(Bucket=client.app.state.settings.s3_images_bucket)
    assert not any(
        job["id"] in item["Key"] and item["Key"].endswith("prediction.png")
        for item in objects.get("Contents", [])
    )


def test_model_storage_is_private_and_rejects_corrupted_weights(
    persistent_client, persistent_settings, tmp_path
):
    storage = persistent_client.app.state.storage
    digest = persistent_client.app.state.detector.sha256
    key, _ = storage.model_keys(digest)
    url = f"{persistent_settings.s3_endpoint_url}/{persistent_settings.s3_models_bucket}/{key}"
    with httpx.Client(trust_env=False, timeout=10) as client:
        assert client.get(url).status_code == 403
    original = storage.get(persistent_settings.s3_models_bucket, key, 64 * 1024 * 1024)
    try:
        storage.put(
            persistent_settings.s3_models_bucket, key, b"damaged-model", "application/octet-stream"
        )
        with pytest.raises(RuntimeError, match="checksum"):
            storage.prepare_model(
                replace(persistent_settings, model_source="s3", model_cache=tmp_path)
            )
    finally:
        storage.put(persistent_settings.s3_models_bucket, key, original, "application/octet-stream")


def test_restart_loads_model_from_s3_and_keeps_saved_jobs(
    persistent_client, persistent_settings, tmp_path
):
    user, headers, _, _ = account(persistent_client)
    response = submit(persistent_client, headers)
    assert response.status_code == 201
    job_id = response.json()["id"]
    settings = replace(
        persistent_settings,
        model_source="s3",
        model_path=tmp_path / "missing.pth",
        model_cache=tmp_path,
    )
    with TestClient(create_app(settings)) as restarted:
        assert restarted.get("/health").json()["persistence"] == "ready"
        assert restarted.get("/users/me", headers=headers).json()["id"] == user["id"]
        assert restarted.get("/jobs/" + job_id, headers=headers).json()["status"] == "succeeded"
        model = restarted.get("/models/current", headers=headers).json()
        weights = restarted.get("/models/current/artifacts/weights", headers=headers)
        assert hashlib.sha256(weights.content).hexdigest() == model["sha256"]
        assert (tmp_path / model["sha256"] / "model.pth").is_file()
