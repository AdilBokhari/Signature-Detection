# Signature Identifier

Detect handwritten signatures in document images with the trained official YOLOX-Tiny model. The API returns a PNG of the uploaded page with signature boxes and confidence labels.

## Frontend: login, signup and document predictions

Signature Studio now provides email/password login and signup, an image upload area, **Execute detection**, prediction preview and PNG download. See [local frontend instructions](docs/frontend.md). The local demo account is **temp@mail.com / 12345678**; run the explicit seed command below once.

## Users, jobs and storage

Celery/RabbitMQ background jobs are available through root Docker Compose. The frontend handles queued results; local uv and the current Vercel deployment default to inline inference. See [background jobs and verification](docs/background-jobs.md).

The API now includes **PostgreSQL** for users, sessions, jobs/results and model references, plus **S3-compatible storage** for original documents, annotated PNGs and model artifacts. Local Docker uses SeaweedFS; MinIO and AWS S3 are configurable through the same adapter. See the [database and storage guide](docs/persistence.md) for migrations, Docker setup, Swagger authentication, object layout and tests.

Start the dependencies and API locally:

```powershell
uv sync --frozen
uv run --frozen python scripts/configure_storage.py
docker compose -p signature-storage up -d postgres objectstore
docker compose -p signature-storage stop api
uv run --frozen --env-file .env python -m app.migrate
uv run --frozen --env-file .env python -m app.seed_demo
uv run --frozen --env-file .env uvicorn app.main:app --host 127.0.0.1 --port 8001
```

Skip the credential-generation command if `.env` already exists. Open **http://127.0.0.1:8001/** for the frontend. For Swagger, open **http://127.0.0.1:8001/docs**, sign up at `POST /users`, log in at `POST /auth/login`, then paste the returned token into **Authorize**. `POST /jobs` returns saved prediction metadata; authenticated `POST /predict` returns the annotated PNG plus `X-Job-ID`.

## Deploy with GitHub Actions and Vercel

Follow the [step-by-step Vercel guide](docs/vercel-deployment.md) to provision cloud PostgreSQL/private S3, import your GitHub repository, set environment variables and receive a public URL. GitHub Actions handles CI; Vercel's Git integration handles deployment. The app is live at **https://signature-detection-six.vercel.app**, using the Container runtime and Neon PostgreSQL/private S3 storage. Native Python packaging hit a size-limit error. The guide records the verified deployment and the remaining browser step to connect automatic Git-based redeployment.

The Cloudflare tunnel has been stopped, and the laptop deployment job removed. See the [retirement note](docs/public-demo.md) and [current CI guide](docs/github-actions-deployment.md).

## Run with Docker

The full stack defaults to port **8001**. The earlier `signature-api-laptop` container on port 8000 is a separate model-only instance until rebuilt/redeployed. Generate `.env` as above before starting the new Compose stack.

From this directory, with Docker Desktop running, build with the memory-limited builder used on this laptop. Create the builder only once; **skip the first command if `signature-api-step1` already exists** (it does on this laptop).

```powershell
docker buildx create --name signature-api-step1 --driver docker-container --driver-opt memory=256m --driver-opt memory-swap=2g --driver-opt cpuset-cpus=0-1
docker buildx build --builder signature-api-step1 --load --provenance=false --tag signature-detection-api:local .
if ($LASTEXITCODE -ne 0) { throw "Docker image build failed." }
docker buildx stop signature-api-step1
docker compose -p signature-storage up --no-build -d --wait --wait-timeout 180
docker compose -p signature-storage ps
```

Rebuild after API, dependency, migration or model changes. For later starts, run `docker compose -p signature-storage up --no-build -d`. The stack runs database migrations before API startup and retains PostgreSQL/object data in named volumes. See the [current persistence guide](docs/persistence.md) for details; the older Docker report records the earlier model-only release.

Open **[Swagger UI](http://localhost:8001/docs)**, register/login and **Authorize**. Expand `POST /predict`, select **Try it out**, upload a document image in `file`, and select **Execute**. The response is the annotated image. `POST /jobs` returns JSON describing the saved job and result.

```powershell
curl.exe --fail --request POST "http://localhost:8001/predict?confidence=0.25&nms_iou=0.65" --header "Authorization: Bearer YOUR_ACCESS_TOKEN" --form "file=@C:/path/to/document.jpg" --output prediction.png
```

The trained model is included in `signature_yolox/api_model/`; no training, dataset download, or full training workspace is needed. The Docker image uses CPU inference.

## Run the standalone model-only API

```powershell
uv sync --frozen
uv run --frozen uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Without `DATABASE_URL` configured, this runs the original stateless API. Use [Swagger UI](http://localhost:8000/docs) to test it, selecting a different port if 8000 is occupied. For users and durable results, use the persistence commands above instead.

## Verify

```powershell
uv run --frozen pytest -q
uv run --frozen --env-file .env python scripts/test_persistence.py
uv run --frozen python scripts/smoke_test.py --image "C:/path/to/document.jpg" --output .artifacts/prediction.png
```

See **[the complete project and API documentation](docs/README.md#15-document-image-api-and-docker)** for testing steps, response headers, settings, model packaging, and the training/evaluation report. The original notebook is [Signature_Detection_YOLOX_Tiny.ipynb](Signature_Detection_YOLOX_Tiny.ipynb).

Live container checks on 5 November 2026 returned **nine detections** on a held-out document and **zero** on a blank page. Swagger HTML, OpenAPI, both UI assets, and upload error responses passed HTTP checks. The annotated PNG was visually inspected. See [verification results and limits](docs/README.md#1510-completed-container-checks-5-november-2026).
