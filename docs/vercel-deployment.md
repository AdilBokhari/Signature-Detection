# Vercel deployment

Deployed and verified on **10 November 2026**.

**11 November 2026 merge update:** PR #1's Celery integration is available in root Compose. Vercel retains inline inference with `SIGNATURE_JOB_EXECUTION=inline`; it needs no laptop worker or RabbitMQ. The frontend supports either response mode. See [background jobs](background-jobs.md) for local queue tests and requirements for cloud worker hosting.

- App: **https://signature-detection-six.vercel.app**
- Swagger: **https://signature-detection-six.vercel.app/docs**
- Health: **https://signature-detection-six.vercel.app/health**
- Vercel project: `signature-detection`, team `bokhariadil-9717s-projects`.
- Runtime: **Container**, built from the existing root Dockerfile, with Fluid compute in Singapore (`sin1`).
- Previous verified release: `49c708215b6527457419675b749bf70d38cbce42` (`Configure Vercel container deployment`), deployment `dpl_G8eomwGQiPQdJJty66B9a9pg3KQv`, **READY**. The merge update uses the same runtime and data stores; find the deployed source SHA in the Vercel deployment's Git metadata.

## Account and storage setup

Vercel, Neon and AWS plugin connections were verified. Vercel needed team authorization and GitHub account/repository access, which the user supplied. AWS identity/read access worked, but an organization service control policy explicitly denied S3 bucket creation. No AWS bucket or IAM access key was created.

The deployed app uses the existing Neon project `my-first-project` in `aws-ap-southeast-1`, production branch `br-proud-frog-aowgenwh`. The database is `neondb`. The previously empty database now contains the Alembic-managed application schema at revision `0001_persistence`.

Private Neon S3-compatible buckets `signature-images` and `signature-models` store documents, prediction PNGs and trusted model artifacts. A branch-scoped credential permits storage read/write; secret values are stored as sensitive Vercel production environment variables. A local ignored `.env.deployment` supports deployment verification; the original local `.env` was preserved. Never commit or share either credential file.

## Why the Container runtime is used

The native Python build installed the locked CPU dependencies and produced a 1202.73 MB function. It then failed with `NOW_SANDBOX_WORKER_MAX_LAMBDA_SIZE` despite large-functions packaging and Fluid settings. The working release uses Vercel's supported Container runtime with the existing Dockerfile, retaining the same model and inference code.

`vercel.json` selects `container`, enables Fluid compute and selects `sin1`. `.vercelignore` includes the Dockerfile, Docker allowlist, migration files, application, vendor code and the two serving-model files. Datasets, training outputs, local secrets and verification artifacts are excluded. See [Vercel Container runtime](https://vercel.com/docs/functions/runtimes/container).

## Test the public app

1. Open the app URL and log in with `temp@mail.com` / `12345678`, or use **Sign up** to create your own account.
2. Upload a suitable document image and select **Execute detection**.
3. Review the annotated image and detection count, then choose **Download PNG**.
4. Sign out. For API testing, open `/docs`, call `/auth/login`, and enter the returned bearer token in **Authorize**.

The demo account is shared and has a publicly documented password. Use your own account for your documents. Hosted uploads are capped at 4 MiB and 12 million decoded pixels. Result images use owner-authorized, five-minute signed S3 links; buckets remain private. Container cold starts can take longer than warm requests. Cloudflare is stopped and the laptop is not required for the hosted app.

## Production settings

| Variable | Configured value or source |
|---|---|
| `DATABASE_URL` | Neon pooled PostgreSQL URL, SQLAlchemy psycopg scheme, SSL enabled; sensitive |
| `S3_ENDPOINT_URL` | Production branch's Neon HTTPS S3 endpoint |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Branch-scoped storage credential; sensitive |
| `S3_REGION` | `ap-southeast-1` |
| `S3_IMAGES_BUCKET`, `S3_MODELS_BUCKET` | `signature-images`, `signature-models` |
| `S3_CREATE_BUCKETS` | `false` |
| `S3_DIRECT_IMAGE_URLS` | `true` |
| `SIGNATURE_DEVICE`, `SIGNATURE_TORCH_THREADS` | `cpu`, `1` |
| `SIGNATURE_MODEL_SOURCE` | `local`; trusted packaged model also stored in the models bucket |
| `SIGNATURE_MAX_UPLOAD_MB`, `SIGNATURE_MAX_IMAGE_PIXELS` | `4`, `12000000` |
| `AUTH_SESSION_HOURS` | `24` |
| `SIGNATURE_JOB_EXECUTION` | `inline`; Celery/RabbitMQ are local Docker services |
| `PORT` | `8000`, matching the Dockerfile's server command |
| `VERCEL_SUPPORT_LARGE_FUNCTIONS` | `1` |
| `VERCEL_ANALYZE_BUILD_OUTPUT` | `0` |

Use a direct database connection for migrations, preserving the existing Alembic workflow. The deployed app uses the pooled connection for requests. Changes to Vercel environment variables require a new deployment. Preview environments are disabled and have not been provisioned with production credentials.

## GitHub CI/CD

GitHub Actions continues to provide the **API CI / Test, build and publish** workflow. The production deployment above was created through the Vercel API from the exact pushed GitHub commit.

**Automatic redeployment on future pushes is not configured/verified yet.** The connector's create-or-reuse Git-link helper returned a conflict for the already-created project. To finish Git-based CD in the browser:

1. Open the existing `signature-detection` project in Vercel.
2. Go to **Settings -> Git -> Connect Git Repository**.
3. Select `AdilBokhari/Signature-Detection` and set the production branch to `main`.
4. Keep the Container framework preset, existing production environment variables and `PORT=8000`.
5. For subsequent code changes, check GitHub Actions and the matching Vercel production deployment. Require passing checks before merging into main if your repository plan supports branch protection.

The Git integration is separate from Actions: Vercel does not inherently wait for an unrelated Actions run on a direct push. Its Container builder uses source and the Dockerfile, not the GHCR image produced by Actions.

## Completed verification

The live API passed model SHA-256/readiness, PostgreSQL/storage readiness, frontend assets, Swagger/OpenAPI, wrong-password rejection, authenticated login, a model prediction using an **800 x 1000 generated page**, private signed PNG download, PNG checksum/dimensions, saved job retrieval, token revocation and logout. The generated page returned zero detections; this is a deployment smoke test, not a rerun of dataset accuracy evaluation.

Edge browser checks passed demo login, signup, upload/execute, prediction display, PNG download, reload/session restoration, logout, unauthenticated routing and mobile width. A string-evaluation assertion in the test harness was replaced with a DOM-property assertion to respect the app's Content Security Policy; the app's CSP was not weakened.

An automatic approval review rejected one held-out-document upload test due to possible sensitivity. A separately approved parallel browser test had already submitted that document before the rejection arrived. Its original/predicted objects and job/result rows were subsequently removed. Final checks used only a generated synthetic image.

Runtime error/fatal log scans found no matching errors after verification. No log drain or external monitoring service is configured. Verification JSON, generated PNG and screenshots are local in ignored `.artifacts/`. Credentials are absent from committed documentation and deployment reports.
