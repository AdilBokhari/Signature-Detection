# Background signature detection

The merged application supports two explicit modes:

| Mode | Configuration | POST /jobs | Inference process |
|---|---|---|---|
| Inline | `SIGNATURE_JOB_EXECUTION=inline` (default) | `201`, completed job/result | FastAPI |
| Celery | `SIGNATURE_JOB_EXECUTION=celery` and `CELERY_BROKER_URL` | `202`, poll `GET /jobs/{id}` | Separate Celery worker |

The frontend accepts both responses, polls queued jobs once per second for up to five minutes, and displays failures. A timeout includes the job ID to check in Swagger before submitting again. `/predict` retains its synchronous PNG response in both modes. Authentication, ownership checks, PostgreSQL records and private image storage apply to both.

## Local Docker stack

Root Compose runs PostgreSQL, S3-compatible storage, migrations, RabbitMQ, API and worker. API and worker share the complete database, storage and model configuration. RabbitMQ uses a persistent volume and a dedicated `signature` account. Its password defaults to the random PostgreSQL password; optionally set an independent URL-safe `RABBITMQ_PASSWORD` in `.env`.

```powershell
# First setup only; refuses to overwrite an existing .env.
uv run --frozen python scripts/configure_storage.py
docker compose -p signature-storage up -d --build
docker compose -p signature-storage run --rm api python -m app.seed_demo
docker compose -p signature-storage logs --tail 100 worker
```

Open `http://127.0.0.1:8001`, log in, upload and execute; Swagger is at `/docs`. The request returns `202`, followed by a saved prediction. Broker port 5672 binds to localhost; no management console is exposed. Worker concurrency is one, limited to two CPUs/two GB, with lazy model loading. Use the Linux Docker worker on Windows. The older `deploy/compose.laptop.yaml` remains a stateless image-only deployment; use root Compose for persistence/queues.

## Local uv development

Start PostgreSQL and object storage. Leave `SIGNATURE_JOB_EXECUTION=inline` in `.env` for a simple run:

```powershell
uv sync --frozen
uv run --frozen --env-file .env python -m app.migrate
uv run --frozen --env-file .env python -m app.seed_demo
uv run --frozen --env-file .env uvicorn app.main:app --host 127.0.0.1 --port 8001
```

For a uv API with a Docker worker, keep the worker and RabbitMQ running and stop the Docker API to free port 8001. Set execution to `celery` and uncomment/fill the host `CELERY_BROKER_URL` example in `.env`. API and worker must share the database, buckets and model. Use the actual broker password.

## Delivery and recovery

Messages contain a job UUID, not image bytes or credentials. Inputs are validated/stored before publication. Persistent messages, publisher confirms and bounded publish retries are enabled. Publication failure returns `503` with a durable failed job ID.

Workers verify input/model SHA-256 and hold a PostgreSQL row lock through result commit, serializing duplicate deliveries. The result table also enforces one result per job. A rollback or lost connection releases the lock, allowing redelivery to resume. Pollers see `pending` during processing and the terminal state after commit; `running` is internal to the transaction. Old `running` rows can also resume on redelivery.

Processing errors retry three times after 10, 20 and 40 seconds. Corruption/model mismatch or exhausted retries marks the job failed. Uncommitted output writes/SQL result failures trigger best-effort PNG deletion. Late acknowledgments and worker-loss rejection allow RabbitMQ redelivery. A hard crash can leave an output object before SQL commit; redelivery safely overwrites the same key.

This is at-least-once processing, not a distributed transaction. A crash before publication completes can leave a pending job without a message; this release has no automatic outbox reconciler. Database or worker-initialization outages may require operator inspection of pending jobs after recovery.

## Vercel

The existing Container deployment explicitly uses **inline** execution and does not depend on the laptop. Celery/RabbitMQ are included and tested locally; **no RabbitMQ service or Celery worker is deployed on Vercel**. Do not enable hosted queue mode until both are provisioned with the same production database, storage and model. Starting a worker inside the autoscaling API container does not provide durable worker hosting.

Vercel supports native Celery queue-triggered Python workers, but this project's large PyTorch bundle previously exceeded native Python packaging limits. Adapting to that service or hosting a separate container worker/broker is a separate hosting change. See [deployment details](vercel-deployment.md) and [Vercel's Celery documentation](https://vercel.com/docs/frameworks/backend/celery).

## Tests

The suite covers queued responses, duplicate/concurrent delivery, rollback recovery, corruption, publication failure, retry cleanup and terminal failure. Set `TEST_BROKER_URL` alongside `TEST_DATABASE_URL`/`TEST_S3_ENDPOINT_URL` for the real subprocess worker/RabbitMQ test. GitHub Actions supplies all three isolated services and checks lockfile freshness.

```powershell
uv run --frozen --env-file .env python scripts/test_persistence.py
uv run --frozen ruff check app scripts tests migrations
uv run --frozen ruff format --check app scripts tests migrations
```

The helper uses a separate `signatures_test` database and test buckets. The real broker test uses a unique queue and solo-pool subprocess for portability; the Docker worker uses Celery's normal Linux pool.

Verified locally on 11 November 2026: **41 tests passed**, lockfile/lint/format/JavaScript checks passed, and the built API plus Linux prefork worker completed a queued browser prediction. Browser checks covered login rejection, demo login, upload, annotated PNG download, signup, reload, logout and mobile layout using a generated test image. The API container was healthy and RabbitMQ reported healthy.
