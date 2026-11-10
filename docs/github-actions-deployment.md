# GitHub Actions CI and Vercel deployment

Updated 10 November 2026. The active workflow is [API CI](../.github/workflows/api.yml). The old self-hosted Windows deployment job was removed and the Cloudflare tunnel stopped. The files remain local until you push them yourself.

## What runs in GitHub Actions

On relevant pushes, pull requests and manual runs, **Test, build and publish**:

1. Uses a GitHub-hosted Ubuntu runner with Python 3.12 and uv, installing the locked dependencies.
2. Verifies the serving model's SHA-256, checks Python formatting/lint, and runs real-model API/frontend-route tests with temporary PostgreSQL and private S3-compatible storage.
3. Builds a CPU Docker image, then runs the actual image's prediction smoke test.
4. Publishes the tested image to GHCR on successful non-PR runs. Pull requests test without publishing.

The temporary database/storage are isolated CI resources, not the production database. The workflow uses GitHub's built-in token for GHCR; it needs package write permission. Its Docker smoke test intentionally uses the supported stateless API mode; database-backed behavior is tested separately before the build.

## Browser setup

1. Push the project, workflow, lockfile and serving model to `AdilBokhari/Signature-Detection` yourself.
2. On GitHub, select **Actions -> API CI**. Open the push run and inspect **Test, build and publish**. A manual **Run workflow** button is available once the workflow is present on the repository's default branch.
3. Use [the complete Vercel browser guide](vercel-deployment.md) to create cloud PostgreSQL/private S3, migrate the cloud database and import the repository into Vercel.
4. In Vercel, configure the production branch and production environment variables. Its Git integration builds/deploys source automatically and gives the app its public URL. It does not deploy the GHCR Docker image.
5. If supported by your GitHub plan/repository, require pull requests and the **Test, build and publish** check on the production branch. Merge after CI passes; Vercel then deploys the merged commit. Vercel does not automatically wait for an unrelated Actions run on the same direct push.

The Vercel Git integration needs no Vercel API token in Actions. A Windows runner, laptop Docker service and tunnel are no longer involved in cloud deployment. Keep preview database/storage isolated from production, or restrict preview deployments.

## Show the CI/CD demonstration

Show a pull request's passing CI checks, the merged commit, Vercel's matching successful production deployment, then the live login/upload/result page and `/docs`. Confirm a real image produces a downloadable annotated PNG. Local frontend/API verification has passed; the actual Vercel build and cloud runtime remain to be verified after account/resource setup.

Earlier laptop deployment was incomplete: the runner pulled a tested image but the isolated Docker CLI could not locate Compose. That path has been superseded, and its previous image does not include the current database/frontend changes. See the [Cloudflare retirement note](public-demo.md).
