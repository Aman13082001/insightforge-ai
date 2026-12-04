# InsightForge AI

InsightForge AI is a retail analytics dashboard with a FastAPI service, a reproducible synthetic data pipeline, and deterministic business analytics on PostgreSQL. The System Health page calls `GET /api/v1/health`. FastAPI runs a fixed `SELECT 1` through Psycopg and returns `200 {"status":"healthy"}` when PostgreSQL responds or `503 {"status":"unavailable"}` when the database check fails. The endpoint acts as a readiness probe and omits connection details from responses.

## Start with Docker Compose

Install Docker Engine with the Docker Compose plugin, or use Docker Desktop on Windows. Run these commands in the repository root from PowerShell. If `.env` already exists, keep it and skip the copy.

```powershell
Copy-Item .env.example .env
```

Set `POSTGRES_PASSWORD` in `.env` to a private local password. Keep `.env` out of version control. Compose requires a nonempty password. The initial database name, username, and password are applied when PostgreSQL initializes the named volume. For an existing volume, change the database role's password in PostgreSQL and update `.env` together.

```powershell
docker compose config --quiet
docker compose up -d --build --wait
docker compose ps
Invoke-RestMethod http://127.0.0.1:8080/api/v1/health
```

`config --quiet` validates the Compose file without printing the resolved environment. `up` builds the application images and `--wait` waits for their health checks. After migrating and loading retail data, open the dashboard at the frontend origin. Use your configured `APP_PORT` if you changed it from `8080`. [InsightForge AI](http://127.0.0.1:8080/)

```powershell
docker compose logs backend db
docker compose down
```

Use `logs` to diagnose startup failures. `down` stops and removes the service containers and leaves the PostgreSQL volume in place.

## Run locally with hot reload

Use Python 3.14, Node.js 24 LTS, and a reachable PostgreSQL instance. Create the database and role for native development, then supply the connection in `.env` using `DATABASE_URL` or the `POSTGRES_*` values. The Compose database uses an internal network and is reached by the containerized backend.

Start FastAPI from the repository root in one terminal.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
.\.venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --app-dir backend --reload --reload-dir backend --host 127.0.0.1 --port 8000
```

Start Vite from the repository root in a second terminal.

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run dev
```

Open [the Vite development server](http://127.0.0.1:5173/). Vite forwards `/api` to FastAPI at `127.0.0.1:8000`. On macOS or Linux, use `.venv/bin/python` and `npm` in place of the Windows executable paths above.

## Test and build

After installing the dependencies as shown above, run these commands from the repository root.

```powershell
.\.venv\Scripts\python.exe -m pytest backend
npm.cmd --prefix frontend run build
```

The default Pytest run covers readiness, deterministic generation, scenario configuration, and exact financial calculations. The frontend build checks TypeScript and writes static assets to `frontend/dist/`. The HTTP probe in the Compose instructions exercises a real database connection through the frontend proxy.

## Migrate, generate, and validate retail data

Run these commands from the repository root with PostgreSQL running and the backend dependencies installed. The migration and CLI use the same connection settings as FastAPI.

```powershell
.\.venv\Scripts\python.exe -m alembic -c backend\alembic.ini upgrade head
.\.venv\Scripts\python.exe backend\retail_data.py generate
.\.venv\Scripts\python.exe backend\retail_data.py validate
```

Alembic applies the versioned PostgreSQL schema. The generator defaults to seed `202601`, 5,000 customers, 500 products, and 50,000 orders across January 2024 through December 2025. It creates four regions, three customer segments, five product categories, seasonal order volumes, different basket sizes by segment, and price and cost snapshots for every order item.

Use `retail.example.json` as a template for a custom configuration. The five scenarios can be enabled independently and their targets, magnitude, and windows can be set in JSON. Month windows are inclusive and one-based relative to `start_date`. If you shorten `months`, adjust or disable every enabled scenario whose window would extend past the new end. Keep rates and multipliers as decimal strings. Use the same `--config path/to/config.json` for both generation and validation.

Generation loads all four empty tables in one transaction. It validates the stored data, checks the row fingerprint, and reconciles the database's financial totals against an independent Python `Decimal` calculation before committing. An identical rerun reports `already_loaded`; a different or edited dataset causes the command to exit without changing any rows. Use a fresh database for a different dataset. The seed and configuration reproduce the rows with the same generator revision and Python version.

The generator writes the ground truth to `.retail-private/scenario-metadata.json` after the database commits. The file includes the configuration, actual target SKUs and dates, and a dataset SHA-256 fingerprint. Keep this ignored file available to evaluators and outside the analytical database. Use `--metadata` to choose another private location. Running the same generation command recreates the file if it is missing. A pre-existing file with different contents is preserved and the command fails.

Validation runs read-only and exits nonzero for violations. It checks expected table counts, duplicate keys, missing required values, invalid prices, costs, quantities, discounts, statuses and dates, orphan references, and orders without items. Order dates must fall in the configured history and respect customer signup and product availability.

### Run the data commands with Compose

After starting Compose, run the migration in the backend container. For generation, bind a private directory into a one-off container so the sidecar survives container removal. The directory must be writable by the container user. On Linux, pass `--user "$(id -u):$(id -g)"` to `docker compose run` when the directory belongs to your host user. You can also use `generate --metadata -` and save its stdout to a private file if the mount does not support hard links. The SQL validation summary then goes to stderr.

```powershell
docker compose exec -T backend python -m alembic upgrade head
New-Item -ItemType Directory -Force .retail-private | Out-Null
$privateDir = (Resolve-Path .retail-private).Path
docker compose run --rm -T -v "${privateDir}:/private" backend python retail_data.py generate --metadata /private/compose-scenario-metadata.json
docker compose exec -T backend python retail_data.py validate
```

For a custom Compose run, keep the config in the private directory and pass `--config /private/your-config.json`. Run validation through the same one-off bind mount so it can read the same config.

### Schema and financial definitions

| Relation | Contents and keys |
| --- | --- |
| `customers` | Customer ID primary key, unique email, region, segment, signup date. |
| `products` | Product ID primary key, unique SKU, category, list price, standard cost, and availability dates. |
| `orders` | Order ID primary key, customer foreign key, order date, and completed or cancelled status. |
| `order_items` | Order ID and line number primary key, foreign keys to orders and products, unique product per order, quantity, unit price, discount rate, and unit cost snapshots. |
| `retail_sales` | A view with one row per completed order line, customer and product dimensions, and canonical financial measures. |

All monetary values are in USD. Unit prices and costs are PostgreSQL `NUMERIC(12,2)`, and discount rates are fractions stored as `NUMERIC(5,4)`. Prices and costs recorded on order items are used for historical calculations. The catalog values are reference values.

- **Revenue** is `quantity × unit_price × (1 − discount_rate)`, rounded once per line to cents using half-up rounding.
- **Cost** is `quantity × unit_cost`. **Gross profit** is rounded line revenue minus line cost. Aggregate by summing the line amounts. These measures exclude tax and shipping.
- Cancelled orders and their items are retained for integrity and operational counts. They are excluded from `retail_sales` and therefore contribute zero to reported revenue, cost, and gross profit.

### Test with PostgreSQL

Opt in to the integration tests on a local or development database. They create uniquely named schemas and remove those schemas during teardown. They exercise Alembic, real constraints, SQL financial arithmetic, validation, and safe reruns.

```powershell
$env:RETAIL_RUN_DB_TESTS = '1'
.\.venv\Scripts\python.exe -m pytest backend
Remove-Item Env:RETAIL_RUN_DB_TESTS
```

## Analytics API

Run the Phase 2 migration and start FastAPI, then call the routes below. Use `http://127.0.0.1:8000` for native FastAPI or the Compose frontend origin at `http://127.0.0.1:8080`. Optional `region`, `category`, `segment`, and `product_id` filters apply to completed lines. GET filters are query parameters and POST filters are fields under `filters`. Date ranges are inclusive, with a maximum of 3,660 days per period.

| Method | Route | Purpose |
| --- | --- | --- |
| GET | `/api/v1/analytics/options` | Source order-date coverage and available region, category, and customer-segment filters. |
| GET | `/api/v1/analytics/kpis` | KPIs for one period using `start_date` and `end_date`. |
| GET | `/api/v1/analytics/trends` | A daily, Monday-start weekly, or calendar-month series for one `metric`, with robust anomaly evidence. |
| GET | `/api/v1/analytics/breakdown` | A ranked `metric` breakdown by `region`, `product`, `category`, `segment`, or `month`. Both optional `previous_start_date` and `previous_end_date` enable change rankings. |
| POST | `/api/v1/analytics/compare` | Current and previous KPI values, absolute and percentage change, and period coverage. |
| POST | `/api/v1/analytics/investigate` | Comparison, revenue and profit bridges, five independent rankings, trends, and catalog events. |

```powershell
$api = 'http://127.0.0.1:8000/api/v1/analytics'
Invoke-RestMethod "$api/kpis?start_date=2025-01-01&end_date=2025-12-31"
Invoke-RestMethod "$api/trends?start_date=2025-01-01&end_date=2025-12-31&grain=month&metric=revenue"
Invoke-RestMethod "$api/breakdown?start_date=2025-10-01&end_date=2025-12-31&previous_start_date=2024-10-01&previous_end_date=2024-12-31&dimension=region&metric=gross_profit&limit=10"
$body = @{
    current = @{ start_date = '2025-01-01'; end_date = '2025-12-31' }
    previous = @{ start_date = '2024-01-01'; end_date = '2024-12-31' }
    filters = @{ region = 'West' }
} | ConvertTo-Json -Depth 6
Invoke-RestMethod "$api/compare" -Method Post -ContentType 'application/json' -Body $body
Invoke-RestMethod "$api/investigate" -Method Post -ContentType 'application/json' -Body $body
```

### Metrics and comparisons

| Field | Calculation |
| --- | --- |
| `revenue`, `total_cost`, `gross_profit` | Sum the canonical completed-line amounts from `retail_sales`. Gross profit equals revenue minus cost. |
| `gross_profit_margin` | Gross profit divided by revenue, expressed as a fraction. |
| `average_order_value` | Matching line revenue divided by the count of distinct completed orders with matching lines. |
| `completed_order_count`, `unique_purchasing_customers` | Distinct matching order IDs and customer IDs. Groups can share orders and customers. |
| `units_sold` | Sum of quantities on matching lines. |
| `weighted_average_selling_price` | Matching revenue divided by units. This is the realized unit selling price after discounts. |
| `weighted_average_discount` | Sum of quantity times the order-line discount rate, divided by units. The result is a fraction weighted by units. |

Monetary values and ratios are JSON decimal strings. Currency KPIs are rounded to cents and ratios to six decimal places. A ratio with a zero denominator is `null`. Period change is `current − previous`. Percentage change is `100 × (current − previous) / abs(previous)`, rounded to four decimal places. A zero baseline leaves the percentage undefined. The absolute change in a rate is a change in its ratio units.

KPI coverage comes from the first and last source order dates. A covered range without matching completed sales has zero additive values. Outside the source range, KPI values and their changes are undefined. Partial ranges show recorded values with a coverage limitation. Comparisons report both period lengths and the number of shared dates. Totals stay on the original time basis when lengths differ. Monthly breakdown comparisons pair calendar months by their relative position in each period. Each dimension is interpreted on its own because the same sales appear in multiple dimensions.

### Financial decomposition

For shared products, let `q` be units, `p = revenue / q` the realized selling price, and `c = cost / q` the realized unit cost. Subscripts `0` and `1` refer to previous and current periods.

| Bridge | Shared-product component | Formula |
| --- | --- | --- |
| Revenue | Volume | `(q1 − q0) × p0` |
| Revenue | Selling price | `(p1 − p0) × q1` |
| Gross profit | Volume | `(q1 − q0) × (p0 − c0)` |
| Gross profit | Selling price | `(p1 − p0) × q1` |
| Gross profit | Unit cost | `(c0 − c1) × q1` |

A product with sales in only one period contributes its entire signed revenue and gross profit. A current-only product counts as launched if its catalog start falls after the previous period ends and by the current period end. A previous-only product counts as discontinued if its catalog retirement falls after the previous period start and by the current period end. Other sales absences are reported separately. Catalog events also list availability dates for products that sold in both or neither period. Region and segment filters affect sales only. Launch and retirement timing records availability and does not establish the cause of a sales change.

The selling-price detail splits the realized selling-price effect into list price and discount. Let `l = sum(quantity × unit_price) / q`, with the line price before discounts. The list-price effect is `(l1 − l0) × q1`. The realized discount effect is `−((l1 − p1) − (l0 − p0)) × q1`, which includes the effect of line-level revenue rounding. This nested detail reconciles to the selling-price effect. The separate accounting identity `gross profit change = revenue change − total cost change` also holds.

The bridges use exact rational arithmetic on PostgreSQL decimal totals. Exact effects are aggregated before rounding to cents. Each displayed bridge includes `rounding_residual` so its rounded components sum exactly to its control total. A product’s displayed unit price uses six decimals for inspection. The calculation uses the unrounded ratio. Ranked detail is capped at `limit` from 1 to 100. Control totals include all matching products.

### Anomalies, evidence, and execution limits

Trends return observed values, a rolling median expectation, deviation, median absolute deviation (MAD), and a modified z-score of `0.67449 × deviation / MAD`. Each point uses at most the prior `lookback` calendar buckets, with defaults of eight buckets and five eligible observations. A bucket must cover its full calendar interval, contain a source order, and have a defined metric to qualify. Later buckets never enter an earlier score. If history is insufficient or MAD is zero, the response gives the reason and leaves the score undefined. The default absolute score threshold is 3.5. These flags are descriptive screening signals without a calibrated probability, confidence interval, or seasonal adjustment. [NIST on robust outlier screening](https://www.itl.nist.gov/div898/handbook/eda/section3/eda35h.htm)

Each finding includes numerical evidence, periods, filters, method, limitations, and parameterized SQL provenance with bind values. Series observations share series provenance, and flagged anomalies carry their own baseline dates and statistics. All queries use a read-only repeatable-read snapshot, a fixed list of grouping expressions, and an eight-second per-statement timeout. Trends allow up to 400 output buckets. Invalid ranges, filters, and limits return `422`. An unavailable database or schema returns `503`, and statement timeouts return `504`.

### Analytics tests and latency benchmark

The default Pytest run includes pure analytics tests. Set `RETAIL_RUN_DB_TESTS=1` for integration tests in isolated schemas. For the full scenario evaluation, also set `RETAIL_RUN_SCENARIO_TESTS=1` after loading the default Phase 2 dataset. Only the evaluation test reads `.retail-private/scenario-metadata.json`, after deriving candidates from public analytics requests.

```powershell
$env:RETAIL_RUN_DB_TESTS = '1'
$env:RETAIL_RUN_SCENARIO_TESTS = '1'
.\.venv\Scripts\python.exe -m pytest backend -s
Remove-Item Env:RETAIL_RUN_DB_TESTS, Env:RETAIL_RUN_SCENARIO_TESTS

.\.venv\Scripts\python.exe backend\benchmark_analytics.py --base-url http://127.0.0.1:8000 --iterations 12
```

The benchmark makes sequential HTTP calls with one warm-up per endpoint and reports p50 and p95 for the full response transfer. By default it compares calendar 2025 with 2024. Change the date flags or base URL to measure another dataset or deployment.

## Dashboard workspace

The overview opens at `/`. Use the sidebar to reach `/revenue`, `/profit`, `/investigation`, `/anomalies`, `/analyst`, and `/health`. The dashboard labels the supplied dataset as synthetic demonstration data. The default current period is the latest calendar year in the source history, and the previous period uses the corresponding dates one year earlier.

Apply edited dates and sales filters to update analytics. The Investigation page starts a request when you select **Run investigation**. While it is running, **Cancel investigation** or editing its filters aborts the browser request. Query results are cached by applied filters, intervals, and metrics. Automatic refetch on window focus is disabled. The dashboard persists the theme preference locally.

Charts expose exact values in data tables and tooltips. Fixed-point currency formatting and waterfall reconciliation use integer cents in the frontend. Chart coordinates use browser numbers for plotting. The investigation shows both bridges, the nested discount split, and expandable evidence with bound SQL parameters. The anomaly monitor reports the baseline and statistical limitations. The AI Analyst page shows provider status, conversation history, observable tool activity, and verified evidence.

### Frontend tests and Chromium verification

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend test
npm.cmd --prefix frontend run build

$env:CHROMIUM_PATH = 'C:\Program Files\Google\Chrome\Application\chrome.exe'
npm.cmd --prefix frontend run test:browser
```

Run the browser test with a running frontend, backend, and seeded PostgreSQL instance. It uses `DASHBOARD_URL` when set and otherwise uses `http://127.0.0.1:5173`. Supply the path to an installed Chromium or Chrome browser through `CHROMIUM_PATH`. The script exercises desktop and mobile navigation, filters, both waterfalls, theme persistence, and system health. Screenshots are written to `.phase4-artifacts/`.

### Investigation query organization

The query profile showed repeated completed-sales scans and unnecessary distinct-count sorts. Investigation now scans both periods together and uses `GROUPING SETS` for the five rankings. Period totals retain their exact distinct counts, while ranked aggregations select the fields needed for the requested metric and financial bridge. Monthly investigations reuse the current month groups for trends. A local 16 MB sort allowance applies to the consolidated transaction. Overlapping dates continue to contribute to both periods. [PostgreSQL grouping sets](https://www.postgresql.org/docs/17/queries-table-expressions.html#QUERIES-GROUPING-SETS)

To reproduce the full-year investigation measurement with one warm-up and 20 HTTP samples, run this command on an idle native stack.

```powershell
.\.venv\Scripts\python.exe backend\benchmark_analytics.py --endpoint investigate --iterations 20
```

On the native Windows PostgreSQL 17.12 stack, the full-year investigation improved from **6.572 s p50 / 7.037 s p95** in Phase 3 to **1.510 s p50 / 1.623 s p95** in Phase 4. The comparison uses calendar 2025 versus calendar 2024 with one warm-up and 20 measured requests. The profiled investigation went from 18 SELECTs to six.

## AI analyst

The backend runs a bounded tool-calling loop. The selected provider proposes allowlisted calls and a structured answer plan, and server-side code validates every argument. The tools reuse the analytics service for all financial and statistical calculations. The final plan contains exact numerical fact references. The server verifies them against this turn’s observed evidence, retries validation once through the provider, and returns an error if references still fail. The server renders the summary, cards, chart points, and citations from verified facts and existing analytics results.

| Tool | Input and result |
| --- | --- |
| `get_data_context` | Observed order-date coverage, supported filters, summary counts, and provenance. |
| `get_kpis` | One inclusive period and optional filters. Returns canonical completed-sale KPIs. |
| `get_trends` and `detect_anomalies` | One period, optional filters, a metric and calendar grain, with optional baseline settings. Return actual values, observed baseline statistics, and evidence. |
| `compare_periods` | Two explicit periods and optional filters. Returns KPIs and exact changes. |
| `get_breakdown` | A period, dimension, metric, optional previous period and filters. Returns a bounded ranked group list. |
| `investigate_change` | Two periods and optional filters. Returns reconciled financial bridges and contributor breakdowns. |

In the browser, open `/analyst`. Provide explicit comparison dates, such as “Compare Q4 2025 with Q4 2024.” To anchor a relative question to this data, say “latest available month in the dataset.” The answer gives the recorded dataset reference date and the observed dates in evidence. The conversation sends recent messages with each request. The backend takes them as context, validates references only against fresh tool results, and does not maintain chat history on disk.

### Provider setup

| `AI_PROVIDER` | Settings and behavior |
| --- | --- |
| `disabled` | Repository default. Analytics and System Health remain available. |
| `mock` | A deterministic planner over the real retail data. It makes no model calls and has no model-token usage. |
| `groq` | Supply `AI_API_KEY` and set `AI_MODEL` to a supported tool-calling model such as `openai/gpt-oss-20b`. The default API base is `https://api.groq.com/openai/v1`. |
| `gemini` | Supply `AI_API_KEY` and set `AI_MODEL` to a tool-capable model available for your project, such as `gemini-3.1-flash-lite`. The default API base is `https://generativelanguage.googleapis.com/v1beta/openai`. |
| `openai` | Supply `AI_API_KEY` and set `AI_MODEL` for the hosted OpenAI-compatible API. The default base is `https://api.openai.com/v1`. |

Cloud providers are opt-in. Store the key in the backend environment or your deployment secret manager and restart FastAPI. Set `AI_ENDPOINT` only to override the default with a hosted HTTPS endpoint. Set `AI_TOKEN_PARAMETER=max_completion_tokens` for models that require it. With Docker, use a database hostname reachable from the backend container in `AI_DATABASE_URL`.

The configured provider receives the question, recent conversation context, tool schemas, and compact aggregate evidence. FastAPI retains the SQL provenance and includes it in the response to the dashboard.

For Groq's GPT-OSS models, the adapter requests low reasoning effort and sequential tool calls. [Groq model capabilities](https://console.groq.com/docs/tool-use/overview) · [Groq reasoning parameters](https://console.groq.com/docs/reasoning)

To enable Groq, set these entries in the backend environment or the ignored root `.env`. Supply the key through your secret store or local file editor. Restart FastAPI to load the settings.

```dotenv
AI_PROVIDER=groq
AI_MODEL=openai/gpt-oss-20b
AI_API_KEY=<your Groq key>
AI_TOKEN_PARAMETER=max_completion_tokens
```

`AI_TOKEN_PARAMETER` is optional and selects Groq's current completion cap field. Leave `AI_ENDPOINT` empty to use Groq's official endpoint. The Groq adapter sends compact function schemas and asks the model to select evidence IDs in a separate short prompt. The application resolves the selected IDs to exact values and can request another tool if the model identifies a gap. An explicit trend chart request can render the verified chart after the tool call, saving a second model turn.

For a free-tier trial, choose a tool-capable model and check the quota and billing settings for the provider account before enabling it. Groq documents model-specific tool support and quotas. Gemini publishes free-tier eligibility and pricing per model. The application uses pooled HTTPS connections, sends compact evidence to the model, and returns a clear error when a cloud quota is exhausted. A configured provider status indicates that settings are present. [Groq tool support](https://console.groq.com/docs/tool-use/overview) · [Groq rate limits](https://console.groq.com/docs/rate-limits) · [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing) · [Gemini compatibility](https://ai.google.dev/gemini-api/docs/openai)

Use a dedicated PostgreSQL login when possible. With Phase 2 migrations applied, run the provisioning command using an administrative connection. The password prompt hides input. An automation can inject `AI_READER_PASSWORD` for that command. Set `AI_DATABASE_URL` in the backend runtime to the reader’s connection string, and restart the API.

```powershell
.\.venv\Scripts\python.exe backend\configure_agent_reader.py
```

The reader can select `retail_sales` and the limited date and catalog columns needed by the tools. It has no grants for customer emails, base-table writes, or role administration. The backend runs tool queries in read-only transactions with statement and transaction time limits. Without a dedicated URL, the local mode uses the application connection with read-only transactions. Operator configuration determines the provider and destination. Chat input cannot set them, define tools, or execute SQL, filesystem operations, or shell commands. Private scenario metadata is outside the agent’s tool layer and client build.

### API and evaluation

`GET /api/v1/ai/status` reports the selected provider, configuration state, and reader mode. `POST /api/v1/ai/chat` accepts `question`, up to 10 optional `history` messages, optional date and filter `context`, and an optional `stream` flag. The JSON answer includes evidence, metrics, rankings, charts, follow-up suggestions, limitations, usage, and timing. `stream: true` returns newline-delimited JSON with `started`, `tool`, `heartbeat`, and final `answer` or `error` events. Tool events give observable execution states only. Cancelling the browser request closes the stream and cancels outstanding provider work. An active database statement can take until its configured timeout to finish.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/v1/ai/status
Invoke-RestMethod http://127.0.0.1:8000/api/v1/ai/chat -Method Post -ContentType 'application/json' -Body '{"question":"Compare Q4 2025 against Q4 2024"}'

$env:RETAIL_RUN_DB_TESTS = '1'
$env:RETAIL_RUN_SCENARIO_TESTS = '1'
.\.venv\Scripts\python.exe -m pytest backend
npm.cmd --prefix frontend test
.\.venv\Scripts\python.exe backend\evaluate_agent.py --provider mock --score
.\.venv\Scripts\python.exe backend\evaluate_agent.py --provider groq --model openai/gpt-oss-20b --score --timeout 90
```

`--score` checks the ten public questions against direct read-only analytics queries, including exact numerical citations, selected tools, and category coverage. The Groq evaluation paces provider calls below 7,500 tokens per minute by default. `--groq-tpm` can lower the ceiling for an account with a smaller quota. The JSON lines capture upstream status codes, provider-reported tokens, analysis time, and any quota wait within the request. [Groq quota definitions](https://console.groq.com/docs/rate-limits)

Chat requests are limited to 24 KiB and a 2,000-character question. Environment variables control provider and overall timeouts, tool-call limits, token accounting, request rates, and concurrency. Rate limits are per API process and connection address. For a shared deployment, put the API behind your access controls and edge quotas. Token accounting uses provider-reported totals when available and a serialized-size estimate when absent. The separate `usage_source` field distinguishes reported, estimated, and mock consumption. Observed contributions and anomaly flags describe the recorded data. They do not establish causation.

## Phase 6 · Validated Text-to-SQL

In the AI Analyst, **Automatic** keeps the deterministic KPI, comparison, trend, and investigation tools for standard questions. It sends questions about shares, repeat purchasers, weekdays, thresholds, and similar custom aggregates to the SQL engine. Select **Validated SQL** to request that route explicitly. A result includes exact values, a chart when the result has a suitable shape, and a disclosure with the executed SQL, bound parameters, and limitations.

Enable the feature with the existing Groq settings and a dedicated `AI_DATABASE_URL`. The default reader name matches `configure_agent_reader.py`. Restart the API after changing the configuration.

```dotenv
AI_SQL_ENABLED=true
AI_SQL_READER_ROLE=insightforge_ai_reader
AI_SQL_ROW_LIMIT=50
```

The model receives the question, structured date and filter context, and the approved catalog and metric definitions. The only exposed relation is `public.retail_sales`. Its published grain is one completed order line. The catalog documents rounded net revenue, line cost, gross profit, distinct counts, and the denominators used for ratios.

1. Groq proposes a PostgreSQL `SELECT`. SQLGlot parses exactly one statement and checks the statement, expressions, function types, columns and CTE scope against an allowlist. Each `SELECT` reads one approved relation. The validator rejects catalog access, raw internal IDs in results, wildcards other than `COUNT(*)`, writes, locks, joins, recursive CTEs, free-form functions and oversized expressions. The server qualifies the sales view, enforces typed filters at the source and sends filter literals as bound values. Correctable syntax or shape problems get one fresh proposal from Groq with fixed feedback.
2. The dedicated reader begins a read-only snapshot with `pg_catalog` first on its search path. The API checks the role identity and privileges, caps PostgreSQL work memory at 2 MB per operation, disables parallel gather and JIT, and uses a 2.5-second statement timeout, 400 ms lock timeout and 6.5-second transaction timeout. `EXPLAIN (FORMAT JSON)` screens estimated cost before the capped query runs. The default result limit is 50 rows with an extra row used to detect truncation, 12 result columns and 64 KiB of cell data.
3. The API builds the table, numerical claims and charts directly from database values. Rows use decimal strings to retain precision. The evidence includes the bound query and its limitations. SQL validation establishes the execution boundary. The independent evaluation checks whether the generated result answers the business question.

The SQL route supports aggregates and up to three forward-scoped CTEs over the sales view. It covers completed transactions and the approved dimensions. Catalog lifecycle, causal attribution and broader datasets remain outside this SQL route. Planner cost is an estimate, so read-only transactions, timeouts and result limits also apply.

Run the read-only evaluation and the PostgreSQL-backed safety tests from the workspace root. The evaluator uses 16 development questions and eight held-out questions, with reference queries against the base tables and independently written financial formulas. Provider calls are paced below the observed Groq quota.

```powershell
$env:RETAIL_RUN_DB_TESTS = '1'
$env:AI_SQL_RUN_DB_TESTS = '1'
$env:RETAIL_RUN_SCENARIO_TESTS = '0'
.\.venv\Scripts\python.exe -m pytest backend
npm.cmd --prefix frontend test
.\.venv\Scripts\python.exe backend\evaluate_textsql.py --split all
```

### Measured results on the synthetic dataset

The frozen Groq run executed 21 of 24 questions. Results matched the independent SQL answers on 19 of 24 questions, with 15 of 16 development cases and 4 of 8 held-out cases. Three questions returned safe validation errors. One month-start result used a timestamp where a date was requested. One repeat-customer order average weighted customers equally and differed from the order-weighted reference.

| Measure | Frozen Groq run |
| --- | --- |
| End-to-end median / p95 | 0.895 s / 2.255 s |
| PostgreSQL median / p95 for completed queries | 108 ms / 373 ms |
| Groq input / output tokens | 19,257 / 6,952 |
| Hosted HTTP failures | 0 of 28 calls |
| Adversarial SQL corpus | 32 of 32 proposals rejected |

Latency covers the chat request and any correction it performed. The benchmark paces the gap between questions at 7,500 tokens per minute. The held-out score above records the first run of the frozen version. Targeted replays after adjusting the SQL generation or validation are separate measurements.

The replay matched two of the five initial misses. It returned the unit-weighted weekend discount and the requested calendar dates. The customer overlap, category share, and repeat-customer order average returned validation errors. The order-weighting guard rejects an unweighted average of customer ratios for requests that specify average revenue per order. The replay used 6,391 input and 1,865 output tokens across eight successful hosted HTTP calls.

## Phase 7 · Semantic verification

The Analyst resolves a bounded business question to an independent contract for its reporting grain, measures, grouping, filters, date windows, thresholds, ranking, and precision. Groq can propose SQL. The server checks that proposal against the contract's canonical query and uses the canonical statement for execution. A mismatch gets one deterministic correction, with the replacement recorded in the result. Ambiguous scopes prompt a clarification. A detected unsupported condition or an unreconciled result produces an abstention with no numerical claims.

The compiler uses the same catalog and finance formulas across compatible questions. A repeat-customer average divides total revenue by total orders for eligible customers. A grouped share divides each group by the matching full-scope revenue before rounding. Period overlap uses a compiler-owned join between two CTEs that each produce one row per internal customer key. The AST validator checks both sides for uniqueness and the exact join key. The model-facing validator still rejects joins. The restricted reader, bound literals, query plan screening and PostgreSQL limits remain in force.

The response ties each numerical cell to its SQL evidence. Output checks cover exact numeric types, distinct dimension labels, the requested output grain, valid count values, and share reconciliation. Charts take their points from the verified result rows. The Analyst labels verified values separately from observations and displays hypotheses separately if a supported workflow supplies them. The SQL workflow reports descriptive results and abstains from causal or forecasting requests.

### Phase 6 failure analysis

| Original question | Recorded failure | Phase 7 change |
| --- | --- | --- |
| Customers active in two months | The operation guard rejected both proposals. The execution layer supported a single relation per SELECT. | Group each period by customer key and intersect through a checked one-to-one cohort join. |
| Unit-weighted weekend discount | The operation guard rejected the initial proposal. A replay succeeded using ISO weekday numbers and `SUM(quantity × discount) / SUM(quantity)`. | Compile the weekday filter, quantity weights, percent conversion, and requested scale from the contract. |
| Category share of regional revenue | PostgreSQL rejected the original expression. A replay produced a prohibited join. | Sum each category in a CTE and use the same scoped total as the denominator. Reconcile displayed shares to 100% within rounding tolerance. |
| Top month and region pairs | The revenue totals and ranking matched, but month start was a timestamp rather than the requested date. | Compile calendar grouping as `DATE` and check the returned type. |
| Revenue per order in a repeat-customer cohort | The proposal averaged per-customer ratios equally and returned $215.03. The order-weighted reference was $235.43. | Apply the eligibility threshold at customer grain, then divide total eligible revenue by the sum of their distinct order counts. |

The archived Phase 6 evaluation stores the rejection code for blocked queries and the SQL for executed statements. A separate replay on the Phase 6 workflow generated executable alternatives for the overlap and weekend discount questions. On category share it tried a join and then a subquery, both rejected by the original guard. The replay shows how generated plans varied while the archived records identify the original failure class.

### Reproduce the evaluation

The evaluation uses the original 24 questions plus 12 fresh questions frozen before development. Each reference calculation is written separately over the base tables and runs in a read-only transaction. The application receives one question at a time. The fresh reference SQL is confined to the evaluation harness. The evaluator reports correctness, executed-answer coverage, semantic verification, unsupported claims, hosted status codes, latency, and tokens.

```powershell
$env:RETAIL_RUN_DB_TESTS = '1'
$env:AI_SQL_RUN_DB_TESTS = '1'
$env:RETAIL_RUN_SCENARIO_TESTS = '0'
.\.venv\Scripts\python.exe -m pytest backend
npm.cmd --prefix frontend test
.\.venv\Scripts\python.exe backend\evaluate_textsql.py --split phase7 --limit 36
```

Supported SQL analyses use the approved retail vocabulary. New dimensions, arbitrary joins, compound exclusions, and unclear denominator choices require clarification or abstention. Compiled SQL is constrained to the verified contract. The measured accuracy is specific to the public evaluation sets.

### Measured Phase 7 results

| Measure | Original benchmark | Fresh holdout | Combined |
| --- | ---: | ---: | ---: |
| Correct answers | 24/24 | 12/12 | 36/36 |
| Answer coverage | 24/24 | 12/12 | 36/36 |
| Answers with unsupported claims | 0 | 0 | 0 |
| Median / p95 request latency | 0.726 s / 1.059 s | 0.848 s / 1.095 s | 0.757 s / 1.095 s |
| Groq input / output tokens | 10,572 / 3,121 | 5,280 / 2,279 | 15,852 / 5,400 |

The original baseline was 19 correct out of 24. All five original misses passed this run. Groq returned HTTP 200 on all 36 calls. The independent compiler replaced all 36 model proposals because none exactly matched the canonical query. The score measures the complete verified workflow. PostgreSQL time had a median of 108 ms and a p95 of 386 ms. Request latency excludes pacing between benchmark questions. The run used a 7,500-token-per-minute governor. The fresh-question file was frozen with SHA-256 `910b9705351a4bac9a9ea2d5538444d2c9a9826376431ac6ea1ab516be02a2e1`.

The live local API also handled an ambiguous denominator, an unsupported exclusion, and a protected-data request with zero provider calls and zero numerical claims. The latest regression run passed 109 backend and 13 frontend tests, with the private scenario test skipped. The database fingerprint matched the previous phases.

## Phase 8 · Comparative research evaluation

[EVALUATION.md](EVALUATION.md) documents the frozen 100-question benchmark, independent PostgreSQL references, live comparison, and ablations. The runner uses the existing Groq configuration and restricted reader. The conventional SQL and verified SQL arms share one hosted proposal on each eligible question. The deterministic comparator uses the existing predefined tools with the rule-based selector. The two ablations remove hosted generation or semantic verification while retaining SQL security checks.

```powershell
$env:PYTHONPATH = 'backend'
.\.venv\Scripts\python.exe -m pip install -r backend\requirements-research.txt
.\.venv\Scripts\python.exe -m research.runner --verify-references
.\.venv\Scripts\python.exe -m research.runner
.\.venv\Scripts\python.exe -m research.report
```

`--max-new-calls` limits each invocation. Rerunning the same command resumes the ignored SQLite checkpoint. Proposals and completed outcomes commit separately. The report labels incomplete runs, lists pending questions, and exports the CSV, JSON, and figures in `evaluation/phase8/`. The plotting dependency is research-only.

## Architecture and deployment configuration

See [the free-tier cloud deployment runbook](DEPLOYMENT.md) for the Vercel, Render, Neon, and Groq setup. It includes the Neon bootstrap command, exact environment variables, usage limits, and public smoke test.

The frontend and backend each have their own dependencies and Dockerfile. Nginx serves the compiled frontend and proxies `/api/` to FastAPI on the Compose network. This gives the browser one origin and exposes only the frontend port on loopback. The `postgres_data` volume keeps local data across container recreation. Database configuration is isolated from the health route, which keeps testing independent of the database process.

| Setting | Where it is read | Purpose |
| --- | --- | --- |
| `APP_PORT` | Compose | Local frontend port. Defaults to `8080`. |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | PostgreSQL, FastAPI | Initialize the local database and configure the fallback connection. |
| `POSTGRES_HOST`, `POSTGRES_PORT` | FastAPI | Native database address. Compose sets `db` and `5432` internally. |
| `DATABASE_URL` | FastAPI at runtime | Overrides `POSTGRES_*` for the application. Inject the PostgreSQL connection string through the hosting platform's secret settings. Include the TLS parameters required by the database provider. |
| `APP_ENV`, `LOG_LEVEL` | FastAPI at runtime | Set the application environment and application log level. `APP_ENV=production` disables the interactive API docs. |
| `CORS_ALLOWED_ORIGINS` | FastAPI at runtime | JSON array of exact frontend origins for separate hosting. The default is `[]`. |
| `VITE_API_BASE_URL` | Vite at build time | Public API origin, such as `https://api.example.com`. Leave it empty for same-origin `/api` routing. |

For same-origin cloud deployment, route `/api/` to FastAPI and serve the static frontend on the same origin. Configure the frontend host to serve `index.html` for client routes such as `/investigation`. The supplied Nginx configuration handles this fallback and caches fingerprinted assets. For separate hosting, provide `VITE_API_BASE_URL` at build time and set `CORS_ALLOWED_ORIGINS` to the frontend origin at backend runtime. Vite bundles `VITE_*` values into the public frontend assets. Put credentials in backend runtime secrets.
