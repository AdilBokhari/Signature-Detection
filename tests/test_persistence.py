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


@pytest.fixture
def queued_client(persistent_client, monkeypatch):
    from app.tasks import process_signature_job

    client = persistent_client
    monkeypatch.setitem(
        client.app.state._state,
        "settings",
        replace(client.app.state.settings, job_execution="celery"),
    )
    messages = []
    monkeypatch.setattr(process_signature_job, "apply_async", lambda **kw: messages.append(kw))
    yield client, messages


def process_queued(client, job_id, **kwargs):
    from app.jobs import process_job

    with client.app.state.database.sessions() as session:
        process_job(
            job_id,
            session,
            client.app.state.settings,
            client.app.state.storage,
            client.app.state.detector,
            **kwargs,
        )


def test_queue_returns_202_and_duplicate_delivery_has_one_result(queued_client, monkeypatch):
    client, messages = queued_client
    _, headers, _, _ = account(client)
    response = submit(client, headers)
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["status"] == "pending" and job["result"] is None
    assert response.headers["location"] == f"/jobs/{job['id']}"
    assert messages == [{"args": [job["id"]], "task_id": job["id"]}]
    process_queued(client, job["id"])
    saved = client.get(response.headers["location"], headers=headers).json()
    assert saved["status"] == "succeeded" and saved["result"]["detection_count"] == 0
    monkeypatch.setattr(
        client.app.state.detector, "predict", lambda *_: pytest.fail("duplicate inference")
    )
    process_queued(client, job["id"])
    again = client.get(response.headers["location"], headers=headers).json()
    assert again["result"]["id"] == saved["result"]["id"]
    _, other, _, _ = account(client)
    assert client.get(response.headers["location"], headers=other).status_code == 404


def test_queue_publish_failure_is_durable(queued_client, monkeypatch):
    from app.tasks import process_signature_job

    client, _ = queued_client
    _, headers, _, _ = account(client)

    def fail(**_):
        raise ConnectionError("broker offline")

    monkeypatch.setattr(process_signature_job, "apply_async", fail)
    response = submit(client, headers)
    assert response.status_code == 503
    job = client.get("/jobs/" + response.json()["detail"]["job_id"], headers=headers).json()
    assert job["status"] == "failed" and job["finished_at"] and job["result"] is None


def test_queue_retry_cleans_uncertain_upload_and_then_succeeds(queued_client, monkeypatch):
    client, _ = queued_client
    _, headers, _, _ = account(client)
    job = submit(client, headers).json()
    storage = client.app.state.storage
    original = storage.put

    def lose_response(bucket, key, data, content_type):
        original(bucket, key, data, content_type)
        if key.endswith("prediction.png"):
            raise RuntimeError("lost upload response")

    monkeypatch.setattr(storage, "put", lose_response)
    with pytest.raises(RuntimeError, match="lost upload response"):
        process_queued(client, job["id"])
    pending = client.get(f"/jobs/{job['id']}", headers=headers).json()
    assert pending["status"] == "pending" and pending["result"] is None
    objects = storage.client.list_objects_v2(Bucket=client.app.state.settings.s3_images_bucket)
    assert not any(
        job["id"] in obj["Key"] and obj["Key"].endswith("prediction.png")
        for obj in objects.get("Contents", [])
    )
    monkeypatch.setattr(storage, "put", original)
    process_queued(client, job["id"])
    assert client.get(f"/jobs/{job['id']}", headers=headers).json()["status"] == "succeeded"


def test_queue_final_failure_is_terminal(queued_client, monkeypatch):
    client, _ = queued_client
    _, headers, _, _ = account(client)
    job = submit(client, headers).json()

    def fail(*_):
        raise RuntimeError("inference unavailable")

    monkeypatch.setattr(client.app.state.detector, "predict", fail)
    with pytest.raises(RuntimeError):
        process_queued(client, job["id"], final_attempt=True)
    saved = client.get(f"/jobs/{job['id']}", headers=headers).json()
    assert saved["status"] == "failed" and saved["finished_at"] and saved["result"] is None
    process_queued(client, job["id"])  # Terminal jobs are not restarted on redelivery.


@pytest.mark.parametrize("corruption", ["input", "model"])
def test_queue_rejects_artifact_mismatch(queued_client, corruption):
    from app.jobs import JobIntegrityError

    client, _ = queued_client
    _, headers, _, _ = account(client)
    job = submit(client, headers).json()
    with client.app.state.database.sessions.begin() as session:
        saved = session.get(Job, uuid.UUID(job["id"]))
        if corruption == "input":
            client.app.state.storage.put(
                client.app.state.settings.s3_images_bucket,
                saved.input_key,
                b"corrupted",
                "application/octet-stream",
            )
        else:
            # Existing model FK remains valid; use a different detector identity.
            from types import SimpleNamespace

            with pytest.raises(JobIntegrityError):
                from app.jobs import process_job

                with client.app.state.database.sessions() as worker_session:
                    process_job(
                        job["id"],
                        worker_session,
                        client.app.state.settings,
                        client.app.state.storage,
                        SimpleNamespace(sha256="0" * 64),
                    )
    if corruption == "input":
        with pytest.raises(JobIntegrityError):
            process_queued(client, job["id"])
    assert client.get(f"/jobs/{job['id']}", headers=headers).json()["status"] == "failed"


def test_queue_concurrent_delivery_and_rollback_recovery(queued_client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    client, _ = queued_client
    _, headers, _, _ = account(client)
    job = submit(client, headers).json()
    with client.app.state.database.sessions() as interrupted:
        row = interrupted.scalar(
            select(Job).where(Job.id == uuid.UUID(job["id"])).with_for_update()
        )
        row.status = "running"
        interrupted.flush()
        interrupted.rollback()  # Connection/process loss has the same transactional effect.
    entered, release = Event(), Event()
    original = client.app.state.detector.predict
    calls = []

    def slow(*args):
        calls.append(1)
        entered.set()
        assert release.wait(10)
        return original(*args)

    monkeypatch.setattr(client.app.state.detector, "predict", slow)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(process_queued, client, job["id"])
        assert entered.wait(10)
        second = pool.submit(process_queued, client, job["id"])
        release.set()
        first.result(timeout=20)
        second.result(timeout=20)
    assert len(calls) == 1
    assert client.get(f"/jobs/{job['id']}", headers=headers).json()["status"] == "succeeded"


@pytest.mark.skipif(
    not os.getenv("TEST_BROKER_URL"), reason="Requires isolated RabbitMQ credentials."
)
def test_real_rabbitmq_worker_round_trip(
    persistent_client, persistent_settings, monkeypatch, tmp_path
):
    import subprocess
    import sys
    import time

    from app.celery_app import celery_app
    from app.tasks import process_signature_job

    client = persistent_client
    queue = "test-" + uuid.uuid4().hex
    broker = os.environ["TEST_BROKER_URL"]
    monkeypatch.setitem(
        client.app.state._state, "settings", replace(persistent_settings, job_execution="celery")
    )
    # A fresh producer connection prevents previous test connection caches affecting this test.
    original = process_signature_job.apply_async

    def publish(**kwargs):
        with celery_app.connection_for_write(url=broker) as connection:
            return original(**kwargs, queue=queue, connection=connection)

    monkeypatch.setattr(process_signature_job, "apply_async", publish)
    environment = {
        **os.environ,
        "DATABASE_URL": persistent_settings.database_url,
        "S3_ENDPOINT_URL": persistent_settings.s3_endpoint_url,
        "S3_IMAGES_BUCKET": persistent_settings.s3_images_bucket,
        "S3_MODELS_BUCKET": persistent_settings.s3_models_bucket,
        "S3_CREATE_BUCKETS": "true",
        "CELERY_BROKER_URL": broker,
        "SIGNATURE_JOB_EXECUTION": "celery",
        "SIGNATURE_MODEL_SOURCE": "local",
    }
    with (tmp_path / "worker.log").open("w+") as log:
        worker = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "celery",
                "-A",
                "app.celery_app:celery_app",
                "worker",
                "--pool=solo",
                "--concurrency=1",
                "--queues=" + queue,
                "--without-gossip",
                "--without-mingle",
                "--loglevel=WARNING",
            ],
            env=environment,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            _, headers, _, _ = account(client)
            response = submit(client, headers)
            assert response.status_code == 202, response.text
            job = response.json()
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline:
                assert worker.poll() is None, "Queue worker exited; inspect worker.log."
                saved = client.get(f"/jobs/{job['id']}", headers=headers).json()
                if saved["status"] in {"succeeded", "failed"}:
                    break
                time.sleep(0.5)
            assert saved["status"] == "succeeded", saved
            assert saved["result"]["detection_count"] == 0
            output = client.get(saved["result"]["image_url"], headers=headers)
            assert output.status_code == 200
            assert hashlib.sha256(output.content).hexdigest() == saved["result"]["output_sha256"]
        finally:
            worker.terminate()
            try:
                worker.wait(timeout=10)
            except subprocess.TimeoutExpired:
                worker.kill()
                worker.wait(timeout=10)
            with celery_app.connection_for_write(url=broker) as connection:
                connection.channel().queue_delete(queue=queue)
