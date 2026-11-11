# Signature Studio: local frontend

The frontend is served by FastAPI itself; it needs no Node.js build or separate web server. `/login` and `/signup` accept email/password, and `/workspace` provides an image picker, drag and drop, **Execute detection**, original/predicted image previews and a **Download PNG** button. `/docs` remains Swagger UI.

## Run locally with uv

The frontend supports immediate results and queued jobs. Root Compose enables Celery/RabbitMQ; the uv commands below default to inline inference. See [background job setup](background-jobs.md).

From the project root in PowerShell, with Docker Desktop running:

```powershell
uv sync --frozen
docker compose -p signature-storage up -d postgres objectstore
docker compose -p signature-storage stop api
uv run --frozen --env-file .env python -m app.migrate
uv run --frozen --env-file .env python -m app.seed_demo
uv run --frozen --env-file .env uvicorn app.main:app --host 127.0.0.1 --port 8001
```

The existing `.env` already contains this laptop's database/storage credentials. On a new checkout, run `uv run --frozen python scripts/configure_storage.py` once before the Docker commands. Do not overwrite an existing `.env`. Stopping `api` frees port 8001 for uv and leaves PostgreSQL and image storage running. Keep the uv terminal open; press **Ctrl+C** to stop the app. An older model-only container on port 8000 is separate.

Open **http://127.0.0.1:8001/**. The requested demo account is:

| Field | Value |
|---|---|
| Email | `temp@mail.com` |
| Password | `12345678` |

This is a real PostgreSQL user with a salted scrypt password hash. The explicit seed command is idempotent and refuses to overwrite an existing account with a different password. Startup does not automatically create a public demo account.

## Manual test

1. Log in with the demo credentials. An incorrect password should show a useful error.
2. Choose or drop a document image. **Execute detection** stays disabled until a valid-sized file is selected.
3. Select **Execute detection**. Wait for the annotated result, signature count, model time and original dimensions. Select **Download PNG**.
4. Change the source image and execute again. A blank page should return zero detections and an unmarked image.
5. Refresh: your login persists in the same browser tab, and a new document can be uploaded. The current preview is not restored after refresh; saved jobs remain accessible through `/jobs` in Swagger.
6. Sign out. Select **Sign up**, enter a different email and a password of at least eight characters, and create an account. Successful signup logs you in automatically.
7. In a separate browser session, opening `/workspace` without logging in should show login. Another user's job or image must not be readable with your account.

Supported uploads: JPEG, PNG, WEBP, BMP and single-page TIFF, normally up to 20 MiB and 40 million decoded pixels locally. A browser may not preview TIFF, but the server can process it. PDFs and multipage TIFFs are rejected. Detection locates handwriting; it does not verify identity or authenticity.

## How the UI connects

| Action | API |
|---|---|
| Signup | `POST /users` with email/password; name is optional |
| Login / logout | `POST /auth/login`, `POST /auth/logout` |
| Restore session | `GET /users/me` |
| Execute | Authenticated multipart `POST /jobs` |
| Display/download | Owner-authorized `GET /jobs/{id}/result-link` |
| Swagger | `/docs`, with bearer-token **Authorize** |

Tokens are held in tab-scoped `sessionStorage`; logout revokes the server-side session and clears previews. Users, jobs and structured predictions live in PostgreSQL, and original/predicted images and model artifacts live in private S3-compatible storage. Jobs run synchronously. No upload or model retraining occurs until you execute a prediction.

Local result links point to an authenticated API download, fetched as a browser blob. With `S3_DIRECT_IMAGE_URLS=true` (automatic on Vercel), the API authorizes the owner and issues a five-minute signed S3 URL. The browser loads that image directly without passing a potentially large PNG through the Vercel function. A signed URL grants temporary access to anyone holding it; the buckets remain private. Re-execute if a displayed link expires.

## Verification

```powershell
uv run --frozen --env-file .env python scripts/test_persistence.py
uv run --frozen ruff check app scripts tests migrations
uv run --frozen ruff format --check app scripts tests migrations
```

Verification on 10 November 2026 passed **33 automated tests**, Python lint/format checks and JavaScript syntax checking. Browser verification used installed Edge in headless mode and the real model/database/object store. Demo login, wrong password, signup, refresh, logout, upload, annotated image, PNG download, unauthenticated redirect and mobile width were checked. The held-out 1190 × 1683 document returned **9 detections**. Screenshots and the downloaded PNG are local in ignored `.artifacts/`. The training/evaluation report was not rerun.

The temporary uv verification server has been stopped to leave port 8001 free for your manual run. PostgreSQL and SeaweedFS remain running. The existing Docker API image has not been rebuilt for this frontend change; use uv above, or rebuild it before using Docker for the updated app.

For deployment, follow [Vercel setup](vercel-deployment.md). Cloudflare sharing has been stopped; see the [retirement note](public-demo.md).
