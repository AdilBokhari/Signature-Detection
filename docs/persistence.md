**Execution modes:** see [background jobs](background-jobs.md), [local login/signup and upload testing](frontend.md) and [Vercel deployment](vercel-deployment.md). Root Compose uses Celery/RabbitMQ; uv and Vercel default to inline inference. Signup accepts email/password with a minimum of eight password characters.

# PostgreSQL and S3-compatible storage

Added 10 November 2026. The API now supports users, authenticated predictions, durable jobs/results, private document storage and versioned model artifacts.

## Architecture

```mermaid
flowchart LR
    Client[Swagger or API client] --> API[FastAPI]
    API --> PG[(PostgreSQL: users, sessions, jobs, results, models)]
    API --> S3[(S3: original images, annotated PNGs, model artifacts)]
    API --> Model[YOLOX-Tiny CPU inference]
```

PostgreSQL stores metadata, ownership and relationships; file bytes stay in object storage. Local Compose uses PostgreSQL 17 and [SeaweedFS 4.53](https://github.com/seaweedfs/seaweedfs), an S3-compatible server. The boto3 adapter can also target MinIO or AWS S3 by configuration. SeaweedFS runs in one container with a persistent named volume; the database has its own persistent named volume. Their host ports bind to loopback.

## Start on this laptop

From the repository root:

```powershell
uv sync --frozen
python scripts/configure_storage.py
docker compose -p signature-storage up -d postgres objectstore
uv run --frozen --env-file .env python -m app.migrate
uv run --frozen --env-file .env uvicorn app.main:app --host 127.0.0.1 --port 8001
```

The credential helper generates random database/storage passwords in ignored `.env`. It deliberately refuses to overwrite an existing file. If `.env` already exists, skip that command and review `.env.example`. Do not replace credentials for an existing database without also rotating the database user's password.

Open **http://127.0.0.1:8001/docs**. Port 8001 keeps this instance separate from the earlier model-only API on port 8000; its Cloudflare tunnel is now stopped. PostgreSQL listens locally on 55432 and S3 on 8333.

For the full Docker stack, build the updated image first. The old API image does not contain the new dependencies or migrations. Use the existing limited-memory builder on this laptop:

```powershell
docker buildx build --builder signature-api-step1 --load --provenance=false --tag signature-detection-api:local .
if ($LASTEXITCODE -ne 0) { throw 'API image build failed.' }
docker buildx stop signature-api-step1
docker compose -p signature-storage up --no-build -d --wait --wait-timeout 180
```

On a different machine, create that builder once using `docker buildx create --name signature-api-step1 --driver docker-container --driver-opt memory=256m --driver-opt memory-swap=2g --driver-opt cpuset-cpus=0-1`, or use a normal `docker compose -p signature-storage up --build -d` if sufficient memory is available.

Compose starts PostgreSQL, runs the one-shot `migrate` service, then starts the API. Its readiness check includes the model, database connection and both object buckets. If a local uvicorn process is already using port 8001, stop it before starting the API container.

## Test through Swagger

1. Use **POST /users** with your email, an optional name and a password of 8–128 characters.
2. Use **POST /auth/login** with the same email/password.
3. Copy `access_token`, click **Authorize**, and paste the token value without adding another `Bearer` prefix.
4. Use **POST /jobs** to upload a document image. The request waits for inference and returns `201` with job/result JSON.
5. Use **GET /jobs** or **GET /jobs/{job_id}** to retrieve saved records.
6. Use **GET /jobs/{job_id}/images/input** or `/images/output` through Swagger to download the stored images. These URLs require the same bearer token; opening one in a new browser tab does not automatically attach it.
7. **GET /models/current** shows the model SHA-256, bucket, object keys and model metadata. `/models/current/artifacts/weights` and `/metadata` download the saved artifacts.
8. **POST /auth/logout** revokes the current token.

With persistence enabled, **POST /predict** also requires authentication and stores a job/result. It retains the annotated PNG response and adds `X-Job-ID`, so an existing image client can retrieve its saved job afterward. If `DATABASE_URL` is omitted, the original stateless `/predict` remains available; users/jobs/model-storage routes return `503` because persistence is unconfigured.

The smoke-test CLI reads a bearer token from `SIGNATURE_API_TOKEN` (or the environment variable named by `--token-env`):

```powershell
uv run --frozen python scripts/smoke_test.py --url http://127.0.0.1:8001 --output .artifacts/prediction.png
```

## Database schema

| Table | Contents |
|---|---|
| `users` | UUID, normalized unique email, name, salted scrypt password hash, creation time |
| `access_sessions` | SHA-256 of an opaque bearer token, owner, creation and expiry times |
| `model_artifacts` | Model SHA-256, S3 weights/metadata keys, model metadata, creation time |
| `jobs` | Owner/model foreign keys, status, original filename, input key/checksum, confidence/NMS settings, timestamps and safe error text |
| `results` | One result per successful job, output key/checksum, signature count, boxes/scores, image dimensions and inference time |

Boxes use `(x1, y1, x2, y2)` pixel coordinates in the EXIF-oriented document. Both job reads and image downloads enforce ownership; another user's job appears as `404`. Passwords and raw bearer tokens are never stored in the database. Tokens expire after 24 hours by default and remain valid across API restarts until expiry/logout. Public registration is enabled; account invitation, password recovery and an administrator UI are outside this implementation.

Alembic migrations live in `migrations/`; `python -m app.migrate` applies them. The API checks the schema revision at startup rather than creating tables automatically. Run migrations once before starting or updating cloud replicas. Back up PostgreSQL and the object buckets together, since SQL rows reference object keys.

## Object layout and model loading

```text
signature-images/
  users/<user-id>/jobs/<job-id>/input
  users/<user-id>/jobs/<job-id>/prediction.png
signature-models/
  models/<model-sha256>/model.pth
  models/<model-sha256>/metadata.json
```

Input objects preserve uploaded bytes; the download uses an attachment with `application/octet-stream`. Result objects are annotated PNGs. UUID-based keys prevent client filenames from choosing storage paths. Buckets are accessed by the server, and the API checks stored image checksums before returning them.

By default, startup verifies the packaged model, uploads its weights/metadata when missing or changed, and registers its artifact record in PostgreSQL. After this first successful start, set **`SIGNATURE_MODEL_SOURCE=s3`** to load weights and metadata from storage into a temporary local cache on subsequent starts. The bundled metadata pins the trusted SHA-256; downloaded weights must match it before PyTorch loads the tensor-only state dictionary. This does not accept arbitrary user-uploaded models or change the trained architecture.

## Configuration for MinIO, AWS S3 or cloud PostgreSQL

| Environment variable | Meaning |
|---|---|
| `DATABASE_URL` | `postgresql+psycopg://USER:PASSWORD@HOST:5432/DB`; URL-encode special characters in credentials; append `?sslmode=require` for a server that requires TLS |
| `S3_ENDPOINT_URL` | Local default `http://127.0.0.1:8333`; use your MinIO/custom S3 endpoint, or leave unset for AWS S3 |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | Storage credentials; may be omitted when using boto3's supported AWS credential-provider chain |
| `AWS_SESSION_TOKEN` | Optional token for temporary AWS credentials |
| `AWS_DEFAULT_REGION` | Storage region; default `us-east-1` |
| `S3_IMAGES_BUCKET`, `S3_MODELS_BUCKET` | Existing private buckets; local defaults shown above |
| `S3_CREATE_BUCKETS` | `true` for local initialization; default `false` for pre-provisioned cloud buckets |
| `SIGNATURE_MODEL_SOURCE` | `local` to use/publish packaged weights; `s3` to download the pinned model |
| `SIGNATURE_MODEL_CACHE` | Writable cache path; defaults to a directory under the OS temporary directory |
| `AUTH_SESSION_HOURS` | Positive integer; default `24` |

Cloud deployments need durable external PostgreSQL and object storage. Store credentials in the host's secret configuration. Azure Blob Storage needs a separate adapter; this implementation uses the S3 API. Docker Compose service names such as `postgres` and `objectstore` are for the local Docker network, not cloud connection URLs.

## Failure handling and boundaries

Jobs transition `pending → running → succeeded` or `failed`. Validation failures do not create jobs. Runtime/storage failures return `503` with the job ID, retain a failed record where the database remains reachable, and remove uncommitted output objects on a best-effort basis. Failed jobs may retain their original input for diagnosis. There is no automatic retry endpoint or distributed worker queue.

PostgreSQL and S3 do not share a transaction. A process crash or simultaneous dependency outage can leave an incomplete job or orphaned object requiring reconciliation. Jobs execute synchronously in the request; a browser timeout does not prove that the job failed. Use the saved job ID/list to check status. Named volumes survive ordinary `docker compose down`; removing volumes deletes their data. The local single-node setup is not a replicated production storage cluster.

## Automated verification

```powershell
uv run --frozen --env-file .env python scripts/test_persistence.py
```

The local helper creates a separate `signatures_test` database and uses `signature-test-images` / `signature-test-models` buckets. It does not clear application records or application buckets. Test accounts/documents are synthetic. It also uses a workspace-local pytest temporary directory to avoid Windows temp-folder permission conflicts.

The GitHub workflow now provisions PostgreSQL and S3-compatible storage before pytest, so the integration suite runs in CI instead of being silently skipped. Plain `uv run pytest` without `TEST_DATABASE_URL` and `TEST_S3_ENDPOINT_URL` runs the standalone tests and explicitly skips integration tests. Formatting/lint cover migrations as well as application code.

### Completed local verification — 10 November 2026

- **26 tests passed** against real PostgreSQL and SeaweedFS, including the existing model tests, Alembic schema-drift check, password/token storage, expiry/logout, ownership, result rollback, ambiguous-upload cleanup, private object access, checksum rejection and S3-backed model loading after restart.
- Ruff lint/format checks, lockfile validation, workflow YAML checks and Compose configuration validation passed.
- The updated Linux image was built with the memory-limited builder. The full `signature-storage` Compose stack started successfully; its migration service exited with status 0 and its API/PostgreSQL readiness checks passed.
- Real HTTP checks on port **8001** passed registration, login, Swagger/OpenAPI, job submission, original/output downloads, model metadata download, authenticated `/predict`, invalid/empty uploads and logout revocation.
- An API-container restart preserved the bearer session, completed job and byte-identical result image.
- A held-out **1190 x 1683** document produced **nine detections**. Their boxes/scores were retrieved unchanged from a fresh database-backed request; the stored PNG matched its saved checksum. A generated blank page returned zero detections.

At the end of the original persistence verification, the stack was running locally at **http://127.0.0.1:8001/docs**. These checks created synthetic test accounts and a local held-out-document verification record. Verification JSON/PNGs are in ignored `.artifacts/`; credentials are in ignored `.env`. No training was rerun. The updated GitHub workflow has been configured locally but was not pushed or executed on GitHub during this change.
