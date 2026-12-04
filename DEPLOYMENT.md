# Deploy the InsightForge AI public demo

This deployment uses Vercel Hobby for the static React frontend, Render Free for the FastAPI backend, Neon Free for PostgreSQL, and the Groq free tier for optional hosted assistance. Vercel Hobby is limited to personal, non-commercial use. The cloud steps below assume a personal demo and the default `vercel.app` and `onrender.com` domains. [Vercel Hobby terms](https://vercel.com/docs/plans/hobby)

## Accounts and credentials

| Account or credential | Where to use it |
| --- | --- |
| Personal GitHub account and repository | Repository import and repository-scoped access for Vercel and Render |
| Render Free account | Create a Blueprint from the GitHub repository |
| Vercel Hobby account | Import the repository as a Vite project |
| Neon Free account and direct PostgreSQL 17+ owner URL | Run the local migration and seed command through its masked prompt |
| Dedicated database reader password | Generate a random password of at least 20 characters. Supply it to the masked provisioner prompt and use it in the reader URL |
| Direct Neon reader URL | Render secret `DATABASE_URL` |
| Existing Groq free-tier key | Render secret `AI_API_KEY` |
| Public Render origin and public Vercel origin | Vercel `VITE_API_BASE_URL` and Render `CORS_ALLOWED_ORIGINS`, respectively |

Use the GitHub account connection dialogs to grant only this repository. Store the Neon owner URL and reader password in your password manager. Enter secrets at masked prompts or in the provider dashboards. The frontend receives only the public backend origin.

## 1. Prepare the repository

Create or select a personal GitHub repository. An empty private repository can host the source while serving a public demo. For an existing repository fetch the refs and run the history audit before publishing new content. Resolve any credential finding by rotating the credential and removing it from every affected ref before making the source public.

```powershell
git status --short --ignored
gitleaks git --redact --log-opts="--all"
gitleaks git --redact --staged
```

The initial staged audit applies once the source is staged. Check that `.env`, `.retail-private/`, `.phase*-artifacts/`, local PostgreSQL files, development caches, and signing keys are absent from the publication candidate. Keep the Phase 8 benchmark, report, figures, and sanitized exports in the repository. [Gitleaks commands](https://github.com/gitleaks/gitleaks)

## 2. Create and load Neon

1. Create a Neon **Free** project in the region closest to Render Oregon, such as AWS US West if available, and choose PostgreSQL **17** or later. Use a fresh database for this demo.
2. In **Connect**, select the database owner and disable the pooling toggle. Copy the direct URL privately from the Neon console.
3. Run the provisioner from the repository root. Enter the owner URL and a generated reader password at the masked prompts.

```powershell
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\.venv\Scripts\python.exe backend\provision_neon.py
```

The command applies Alembic migrations, verifies the dedicated reader, and loads the default synthetic dataset. It uses the bundled CA certificates to verify the Neon hostname, including when the Windows PostgreSQL client cannot load the system trust store. The command prints row counts and validation results. Rerunning with the same reader password verifies the identical seed and returns `already_loaded`. The loader refuses to replace a different dataset. The reader is created through SQL with specific view and column grants. Neon’s console-created roles receive administrative privileges. [Neon role management](https://neon.com/docs/manage/roles)

Build the direct reader URL with the same endpoint and database, username `insightforge_ai_reader`, and the reader password. Percent-encode reserved URL characters in the password. Use `sslmode=verify-full&sslrootcert=system` in its query string. The owner URL is used for migrations and seeding from your workstation. [Neon TLS configuration](https://neon.com/docs/connect/connect-securely)

For a Neon URL with these TLS settings, the backend uses its pinned CA bundle for both readiness and analytics. This keeps full certificate and hostname verification consistent across libpq builds. Render logs show a sanitized failure category when `/api/v1/health` returns HTTP 503.

## 3. Deploy Render Free

1. In Render select **New → Blueprint** and connect the repository. Review the resolved `render.yaml`, including **Free**, one service, the Oregon region, and `backend/Dockerfile.render`. Skip paid extras.
2. Set `DATABASE_URL` to the direct reader URL. Set `AI_API_KEY` to the existing Groq key. Use `[]` for `CORS_ALLOWED_ORIGINS` until Vercel assigns the domain.
3. Apply the Blueprint and copy the generated `https://…onrender.com` origin after the first build. Open `/api/v1/live` for process liveness and `/api/v1/health` for PostgreSQL readiness. Render redirects HTTP to HTTPS automatically.
4. For subsequent releases, select **Manual Deploy** in Render after verifying the new commit. The Blueprint disables automatic deployment.

The image uses one unprivileged Uvicorn worker and the pinned runtime requirements. Public production checks that `DATABASE_URL` names the dedicated reader. Dashboard and analyst use this same connection configuration with separate pools. Deployments outside public production can configure an independent `AI_DATABASE_URL`. Migrations, offline evaluation code, private seed metadata, and test tooling stay outside the image. The liveness probe has no database dependency, so a Neon cold start or outage does not restart the web service. [Render Blueprint](https://render.com/docs/blueprint-spec) · [Managed HTTPS](https://render.com/docs/tls)

## 4. Deploy Vercel Hobby and enable CORS

1. In your personal Hobby account select **New Project** and import the repository. Set **Root Directory** to `frontend`, keep the **Vite** preset, and choose **Node.js 24.x**.
2. Set the **Production** environment variable `VITE_API_BASE_URL` to the HTTPS Render origin, without an API path. Deploy and copy the canonical production `https://…vercel.app` origin. The checked-in Vercel rewrite handles direct links such as `/analyst` and `/investigation`.
3. On Render, replace `CORS_ALLOWED_ORIGINS` with a JSON array containing the exact Vercel production origin, for example `["https://your-project.vercel.app"]`. Use the origin without a trailing slash. Save and redeploy the backend.
4. Keep preview origins out of the production allowlist. If you explicitly add a second demo URL, add only its exact HTTPS origin.

## 5. Verify the public services

```powershell
.\.venv\Scripts\python.exe backend\verify_deployment.py https://your-project.vercel.app https://your-service.onrender.com
```

The check tests three Vercel routes, exact-origin CORS, the Render process, Neon readiness, and reconciliation of a dashboard KPI with both analyst modes. It verifies zero hosted calls for the default and provider-reported usage for one explicitly AI-assisted SQL request. Open the deployed frontend in a browser and use the Overview, System health, and AI analyst pages to confirm the application loads and returns evidence. The URLs alone do not establish that the deployment works.

If readiness and the dashboard work but verified analysis returns HTTP 503, check the Render logs after reproducing the query. Readiness uses `DATABASE_URL` for a fresh `SELECT 1` connection. Verified analysis uses the same connection configuration in public production, verifies the dedicated role, and runs a validated query inside a bounded read-only transaction. The log line beginning `Analytical database failed` shows the stage, error category, and PostgreSQL SQLSTATE where available. A line about the dedicated reader policy means the connection reached PostgreSQL but did not satisfy the privilege checks. The logs omit credentials, statements, and parameters.

## Free-tier capacity and behavior

| Service | Limit or deployment setting |
| --- | --- |
| Render Free | 512 MB RAM, 0.1 CPU, and 750 free instance hours per workspace per month. The service can sleep after 15 idle minutes and take about a minute to start. |
| Neon Free | The plan currently documents 1 GB of PostgreSQL storage per project, 100 CU-hours and 5 GB of public transfer per project per month. The existing local database occupies 32,822,963 bytes, including database overhead. Neon reports its own storage and compute usage after provisioning. |
| Vercel Hobby | A static deployment with browser requests to Render. The build uses no Vercel Functions. |
| Groq | The demo reserves up to 20 requests and 6,000 tokens per rolling minute, plus 400 requests and 100,000 tokens per rolling day. Confirm the model’s actual free limits in your Groq organization. |

[Render Free](https://render.com/docs/free) · [Render memory and CPU](https://render.com/articles/from-side-project-to-production-scaling-your-first-app) · [Neon Free](https://neon.com/docs/introduction/plans) · [Groq limits](https://console.groq.com/docs/rate-limits)

The local Windows production-mode smoke test measured 102,809,600 bytes of idle working set and 118,378,496 bytes at peak, including an assisted query. Six analytics requests and two verified chat requests returned HTTP 200 in one concurrent batch. This measures one Windows worker with local PostgreSQL. Check actual memory and response times on the Render dashboard after deploying.

Dashboard rates are capped at 120 requests per minute with six concurrent requests. Chat has a shared limit of 20 requests per minute, a per-peer cap of 12, and two concurrent requests. The app uses one worker with separate bounded database connection pools. It applies coarse shared limits without trusting caller-supplied forwarded IP headers. The process-local counters reset on restart, and Groq enforces its organization-wide quota independently.

The analyst opens in **Verified analysis**, which runs the canonical calculation through the existing SQL validator and dedicated read-only role. **AI-assisted analytics** uses Groq to select predefined tools. **AI-assisted SQL** uses a hosted proposal with canonical verification. When the hosted proposal is unavailable, that SQL mode can still return an independently verified result. An overloaded endpoint returns retry information. Cross-origin clients check for process liveness on demand and share the browser’s warm-up check. There is no scheduled keepalive.

## Local release checks

```powershell
$env:PYTHONPATH = 'backend'
$env:RETAIL_RUN_DB_TESTS = '1'
$env:AI_SQL_RUN_DB_TESTS = '1'
.\.venv\Scripts\python.exe -m pytest backend
Set-Location frontend
npm ci
npm test
npm run build
```

From the repository root, Docker installations can build the Render image with `docker build -f backend/Dockerfile.render -t insightforge-render backend`. The local Compose workflow and research commands remain available through the README.
