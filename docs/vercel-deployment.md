# Deploy Signature Studio on Vercel

Prepared 10 November 2026. These files are ready locally; no Vercel account, cloud database, bucket or live Vercel deployment has been created by this change. You will push the code yourself.

## Deployment layout and feasibility

```mermaid
flowchart LR
    G[GitHub repository] --> C[GitHub Actions: checks and Docker build]
    G --> V[Vercel Git integration: deploy]
    B[Browser] -->|HTTPS: UI, login, upload| A[FastAPI on Vercel / CPU model]
    V --> A
    A --> P[(Managed PostgreSQL)]
    A --> S[(Private S3: images and model)]
    B -->|Short-lived signed result URL| S
```

This deploys the frontend **and** the FastAPI model service together. Vercel detects `app.main:app`, installs Python dependencies using `pyproject.toml`/`uv.lock`, and runs the ASGI application. It does not run Docker Compose. The existing localhost PostgreSQL and SeaweedFS cannot serve a cloud function, so create cloud equivalents first. [FastAPI on Vercel](https://vercel.com/docs/frameworks/backend/fastapi), [Python runtime](https://vercel.com/docs/functions/runtimes/python).

The PyTorch bundle exceeds the standard 500 MB Python limit. Current Vercel documentation offers a **5 GB large-functions public beta** with Fluid compute and Active CPU. This deployment depends on that feature being available to your project; a successful local test does not prove a successful Vercel build. Hobby has a 2 GB function memory ceiling and 300-second maximum duration. Vercel limits request/response bodies to 4.5 MB, so this app caps hosted uploads at **4 MiB** and loads result PNGs directly from private S3 using short-lived links. [Current function limits](https://vercel.com/docs/functions/limitations).

Vercel Hobby is free for eligible personal, noncommercial use within its quotas. PostgreSQL and S3 have separate plans, quotas and possible charges; the complete service is not guaranteed to cost zero. [Hobby plan](https://vercel.com/docs/plans/hobby).

## 1. Finish local testing and push

Follow [local frontend testing](frontend.md). Push the completed application to your own `AdilBokhari/Signature-Detection` repository and the branch you want Vercel to deploy. Include `app/`, `vendor/`, `pyproject.toml`, `uv.lock`, `.python-version`, `vercel.json`, `.vercelignore`, the migrations and the two serving-model files:

```text
signature_yolox/api_model/model.pth
signature_yolox/api_model/metadata.json
```

The serving model is deliberately allowed by `.gitignore`. Keep `.env`, `.env.vercel`, `.venv`, datasets, notebook training outputs and `.artifacts` out of uploads. `.vercelignore` restricts deployment uploads to runtime files, not the notebook or training workspace.

## 2. Create cloud PostgreSQL

1. In the Neon console, create a PostgreSQL project/database in a region close to the chosen Vercel function region. You can also use another reachable managed PostgreSQL provider.
2. Select **Connect**, copy the connection URL and retain its SSL query parameters. For the running app, use the pooled URL if supplied; it typically contains `-pooler` in the hostname. For migrations, use the direct URL from the same dialog.
3. Change only the URL scheme from `postgresql://` to **`postgresql+psycopg://`**. Keep the password URL-encoded. The app uses SQLAlchemy with psycopg, not a provider-specific HTTP driver.
4. Make a separate preview database/branch if you want Vercel preview deployments. Do not point unreviewed previews at your production database.

On Vercel, the app uses `NullPool` and disables automatic prepared statements, allowing the provider's pooler to manage connections. [Neon connection instructions](https://neon.com/docs/connect/connect-from-any-app).

## 3. Create private AWS S3 buckets

1. In AWS, open **S3 → Create bucket**. Create two uniquely named buckets, for example `adil-signature-images-UNIQUE` and `adil-signature-models-UNIQUE`, in the same region.
2. Keep **Block all public access** enabled and the default bucket-owner-enforced object ownership. Use default S3-managed encryption for this example. Do not turn either bucket into a public website.
3. In **IAM**, create an application user with no console login. Create an access key for this application. Save the access key ID and secret in your password manager.
4. Create/attach a policy using [deploy/vercel/s3-policy.json](../deploy/vercel/s3-policy.json), replacing both placeholder bucket names throughout. It grants bucket readiness checks, image read/write/cleanup and trusted model read/write. It does not require administrator access or bucket creation.
5. Set `S3_REGION` to the buckets' region. For AWS S3, leave `S3_ENDPOINT_URL` **unset**; never copy the local `http://127.0.0.1:8333` endpoint into Vercel. A different S3 provider needs its own public HTTPS API endpoint and signing credentials.

An image is fetched with an authenticated, expiring signed GET URL; no public-read policy or browser CORS configuration is needed for the UI's `<img>` display/download. [S3 public-access controls](https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html), [AWS bucket policy examples](https://docs.aws.amazon.com/AmazonS3/latest/userguide/example-bucket-policies.html).

## 4. Apply migrations once from your laptop

Keep your local `.env` unchanged. Copy the cloud template:

```powershell
Copy-Item deploy/vercel/environment.example .env.vercel
```

Edit the ignored `.env.vercel` with the **direct cloud PostgreSQL URL**, S3 credentials and real bucket names. Then:

```powershell
uv run --frozen --env-file .env.vercel python -m app.migrate
```

The new cloud database starts empty: local users/jobs/images are not automatically copied. Create an account through the deployed signup page. If you deliberately want the same shared demo account in the cloud database too, run this explicit command against `.env.vercel`:

```powershell
uv run --frozen --env-file .env.vercel python -m app.seed_demo
```

That account has the publicly documented demo password, so keep its documents suitable for a shared demonstration. Migrations are intentionally not run on every Vercel build or from preview builds. Apply future schema changes explicitly before releasing compatible app code.

## 5. Import the repository in the Vercel browser UI

1. Sign in to Vercel using the GitHub account that owns the personal repository.
2. Choose **Add New → Project → Import Git Repository**. Install/authorize the Vercel GitHub integration for `AdilBokhari/Signature-Detection`, then select **Import**.
3. Use the repository root as **Root Directory**. Select **FastAPI** if the framework is not detected. Leave install/build/output overrides at their framework defaults. There is no frontend `npm build`, Dockerfile build, or `uvicorn` start command to enter.
4. Before the first deployment, open **Environment Variables** and add the values in the next section for **Production**. Add separate preview values only if you have created separate preview storage/database resources.
5. Enable **Fluid compute / Active CPU** if your project does not already use it. Set `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` before building. If large functions cannot be enabled for your project, stop here: this CPU PyTorch backend cannot fit the standard bundle limit. Use a container host for the backend instead of repeatedly rebuilding the same oversized package.
6. Select **Deploy**. After import, verify **Settings → Git** shows the intended production branch (usually `main`). In **Settings → Functions**, choose a region close to PostgreSQL/S3. Apply changes with a new deployment if needed.

Vercel supports Python 3.12 and reads the version constraint from this repository. `vercel.json` sets a 300-second function duration and explicitly includes the trusted weights, metadata, vendored YOLOX and frontend assets.

## 6. Production environment variables

Use the template as a checklist, entering the actual values in Vercel's settings. **Do not put secret keys in browser JavaScript or commit `.env.vercel`.**

| Name | Value |
|---|---|
| `DATABASE_URL` | Cloud **pooled** URL, starting `postgresql+psycopg://`, with SSL enabled |
| `S3_ACCESS_KEY_ID` | Application IAM access key ID |
| `S3_SECRET_ACCESS_KEY` | Application IAM secret access key |
| `S3_REGION` | Region of both buckets, e.g. `us-east-1` |
| `S3_IMAGES_BUCKET` | Exact private images bucket name |
| `S3_MODELS_BUCKET` | Exact private models bucket name |
| `S3_CREATE_BUCKETS` | `false` |
| `S3_DIRECT_IMAGE_URLS` | `true` |
| `SIGNATURE_DEVICE` | `cpu` |
| `SIGNATURE_TORCH_THREADS` | `1` |
| `SIGNATURE_MODEL_SOURCE` | `local` |
| `SIGNATURE_MAX_UPLOAD_MB` | `4` |
| `SIGNATURE_MAX_IMAGE_PIXELS` | `12000000` |
| `AUTH_SESSION_HOURS` | `24` |
| `VERCEL_SUPPORT_LARGE_FUNCTIONS` | `1` |
| `VERCEL_ANALYZE_BUILD_OUTPUT` | `1` while checking bundle size |

`VERCEL` itself is set by the platform; do not manually set it for normal local development. For temporary AWS credentials, also set `S3_SESSION_TOKEN` and refresh all three before expiry; omit it when using the IAM key above. The custom `S3_*` names avoid inheriting platform AWS placeholder credentials. Local `AWS_*` credentials remain supported.

The packaged model is loaded from the deployment bundle and published to the private models bucket on startup if absent; only `/tmp` may be used for temporary caches. No training workspace is needed. With existing S3 artifacts, `SIGNATURE_MODEL_SOURCE=s3` is optional, but it adds model-download work on cold startup.

## 7. Verify the hosted app and URL

1. Wait for **Ready** in Vercel's deployment view. Check build logs for the function's final bundle size; it must fit the enabled large-function limit.
2. Open the project-assigned **`https://YOUR-PROJECT.vercel.app`** URL. Use `/health` to verify model and persistence readiness, `/docs` for Swagger, and `/` for the frontend. The first request after a cold start may take longer while Python imports and the model loads.
3. Sign up (or log in if you seeded the cloud demo account), upload a document smaller than 4 MiB and select **Execute detection**. Confirm the PNG preview/download, then sign out and log in again. Verify your deployment's logs if startup or storage returns an error.
4. The URL will work independently of your laptop. There is no Cloudflare tunnel or Windows runner involved. Review Vercel's deployment protection settings if you need to share a preview link with someone outside your account.

No actual `vercel.app` hostname can be confirmed until you import and successfully deploy the project in your account.

## 8. CI/CD after the first deployment

GitHub Actions **API CI → Test, build and publish** runs lint, real-model tests with temporary PostgreSQL/S3 services, a Docker build and a smoke test. Successful non-PR runs publish the tested image to GHCR. The old self-hosted laptop deployment job has been removed.

The **Vercel GitHub integration** separately builds/deploys pushes to the configured production branch and can create preview deployments. Vercel installs the application from source; it does not use the GHCR image. You do not need Vercel tokens in GitHub Actions for this integration. [Vercel GitHub deployments](https://vercel.com/docs/git/vercel-for-github).

For production changes to wait for checks: after one CI run, open GitHub **Settings → Rules → Rulesets** (or branch protection), target the production branch, require pull requests and the **Test, build and publish** status check, and avoid direct pushes to that branch. Merge only after checks pass. Vercel's automatic Git deployment does **not** inherently wait for a separate Actions workflow on the same push; branch protection provides the merge gate when your GitHub plan/repository supports it. Preview resources must be separate from production, or restrict preview deployment accordingly.

For a CI/CD demonstration, show the pull request's passing Actions run, the merged production commit, Vercel's successful deployment for that commit and the resulting frontend/Swagger URL. You can promote a previous compatible deployment in Vercel to roll back code; database schema/data are not automatically rolled back.

## Troubleshooting

| Symptom | Check |
|---|---|
| Standard 500 MB bundle error | Large functions enabled, Fluid/Active CPU, and deployment environment variable applied before rebuild |
| Torch CUDA dependencies or oversized bundle | Locked CPU indexes from `pyproject.toml`/`uv.lock`; do not replace with unconstrained torch requirements |
| Missing weights or `vendor.yolox` import | Serving files included in the pushed branch and Vercel bundle; inspect `.vercelignore` |
| Missing `alembic_version` / schema error | Run step 4 against the same database used by that deployment |
| PostgreSQL unavailable | Cloud hostname/port, SSL, encoded password, correct database and pooled runtime URL |
| S3 `403` / signature error | Bucket names, region, IAM policy, custom `S3_*` credentials, and any expired session token |
| Upload `413` | Image file must be at most 4 MiB on Vercel, including room for multipart overhead below the platform limit |
| PNG preview fails after several minutes | Signed URL expired; execute again, and check the bucket's public HTTPS endpoint |
| Timeout or memory limit | Inspect runtime logs and decoded image size; if realistic demo inputs still exceed the function budget, use a container host for the backend |
| Login works locally but not online | Cloud database is separate; sign up or explicitly seed the cloud account |

The frontend and backend were tested locally. Vercel packaging, cloud connectivity, cold-start behavior and resource usage must still be verified during the first real cloud deployment.

The older binary `/predict` and model-artifact download routes still pass their response through the function and remain subject to Vercel's body limit. Use the frontend's `/jobs` plus signed-result-link flow for larger predicted images; obtain model artifacts through your private bucket tooling rather than proxying the weight file through Vercel.
