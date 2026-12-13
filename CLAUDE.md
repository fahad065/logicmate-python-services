# LogicMate — Python job service

> **Owner rule (2026-12-06):** every new chatbot, agent or automation is reviewed as security, privacy/compliance (GDPR/UK GDPR, UAE PDPL, Kenya DPA), finance (plan limits vs. infrastructure cost) and architecture — see the checklist in the backend CLAUDE.md ("Every new service: review checklist").

The heavy-work service for LogicMate's **agents and automations**. The NestJS
backend decides *what* runs and *for whom*; this service only does the work
and reports back. Rebuilt from scratch on 2026-12-04: the old YouTube and
Instagram pipelines were removed (they used platform AI keys and logged in to
the backend as an admin) — new agents/automations are built as jobs here.

## Repos
- Frontend: https://github.com/fahad065/ai-agents-automations-frontend.git
- Backend (NestJS): https://github.com/fahad065/ai-agents-automations-backend.git
- This repo: https://github.com/fahad065/logicmate-python-services.git

Branches: work on `main`, push `main` and `main:fahad-development`.

## Rules
1. **Bring your own key — no platform AI keys, ever.** No `OPENAI_API_KEY` or any
   provider key in this service's environment. The backend decrypts the
   customer's own keys and sends only the ones a job declares in
   `required_keys`; `ctx.key("openai")` is the only way to read one. Keys live
   in memory for that job and are cleared when it ends; never log them.
2. **The backend owns the data.** Run records, notifications, billing and
   schedules are in the backend. This service never logs in as a user or
   admin and never touches the database.
3. **One shared secret.** Every call either way carries `x-pipeline-secret:
   <PIPELINE_SECRET>` (same value on both services). Unset → this service
   refuses every job.
4. **Nothing kept on local disk.** A job's files go in `ctx.workdir`
   (deleted afterwards). Output to keep is uploaded to Cloudflare R2.
5. **Quick event-driven automation steps (reminders, replies, alerts) run in
   the backend.** Jobs here are the slow or heavy ones: AI media (video,
   audio, images), document reading/OCR, long multi-step AI work.

## How a run works
```
Customer clicks Run / schedule is due (backend)
  → backend checks subscription + plan, creates a pipeline-runs record,
    decrypts the customer's keys the job needs
  → POST /jobs/run  {job_type, run_id, user_id, userservice_id, settings, keys}
       (x-pipeline-secret)            ← returns 202 at once
  → this service runs the job on a bounded pool (MAX_CONCURRENT_JOBS)
       ctx.step(n, label) / ctx.log(msg) → PATCH /pipeline-runs/:runId/status|log
       ctx.add_cost(x)
  → success: PATCH .../status {completed, title, totalCost}
             PATCH /userservices/:id/record-run {cost}
    failure:  PATCH .../status {failed, errorMessage}  (+ Sentry, tagged by tenant)
  → workdir deleted, keys cleared
```
Deploy/restart: `/health` returns 503, new jobs are refused, running jobs are
marked failed ("Service restarted mid-run — please run it again") and stop at
their next `ctx.step()`.

## Layout
```
main.py              uvicorn entry (main:app)
app/config.py        settings (no AI keys)
app/security.py      x-pipeline-secret check (constant-time)
app/server.py        GET /health · GET /jobs · POST /jobs/run
app/runner.py        bounded thread pool, in-flight tracking, shutdown
app/context.py       JobContext: settings, ctx.key(), step/log/cost, workdir
app/backend.py       progress reports to the backend
app/registry.py      JobSpec + register() (required_keys, any_of_keys)
app/ai.py            AI provider calls with the customer's key (Claude/OpenAI/Gemini), safe errors
jobs/                one module per job; imported in jobs/__init__.py
  selftest.py        no-AI round-trip check
  invoice_read.py    Invoice & Payment Reminders: read one invoice (party, number, amount, currency, issue/due date — due from payment terms when only "Net 30" is printed — and the customer's email); file from GET /payment-reminders/internal/runs/:runId/file; same key fallback as document_read (shared fetch_file / read_with_fallback)
  document_read.py   Document tracker: read one PDF/photo's dates (fresh 5-min file link from the backend); tries the owner's keys in `settings.providers` order (chosen first) and moves to the next key if one fails
tests/               pytest (pip install -r requirements-dev.txt; pytest)
```

## Adding a job
1. `jobs/<job_type>.py`: `def run(ctx) -> dict` using `ctx.key(...)`,
   `ctx.step(...)`, `ctx.log(...)`, `ctx.add_cost(...)`, `ctx.workdir`; then
   `register(JobSpec(job_type=..., title=..., kind="agent"|"automation",
   required_keys=("openai", ...), run=run))`.
2. Import it in `jobs/__init__.py`.
3. In the admin Service Catalog the service's Pipeline Type = `job_type` and
   Required API Keys = the same providers (the backend sends those keys).
4. Tests in `tests/`.

## Environment (`.env.example`)
`BACKEND_API_URL` (the backend's `/api/v1` URL), `PIPELINE_SECRET`,
`MAX_CONCURRENT_JOBS` (default 3), `WORK_DIR`, `SENTRY_DSN` (optional),
`ANTHROPIC_MODEL` / `OPENAI_MODEL` / `GEMINI_MODEL` (optional — the model tried first). **Automatic model choice** (`app/ai.py`, every provider): if the customer's key can't use that model (404, or a 400/403 saying the model doesn't exist / no access), we list the models the key can use (OpenAI `/v1/models`, Anthropic `/v1/models`, Gemini `/v1beta/models`), drop ones that can't read documents (audio, image generation, embeddings…), rank by `PREFERRED`, try up to 6, and remember the one that worked per key hash for an hour (`_working`, in memory — never the key). Older Claude models that reject structured output are asked for plain JSON. A refused key, rate limit or bad file is never retried on other models. Provider error reasons are shown to the customer, with anything key-like hidden. Costs use `PRICES` (exact id, else longest prefix, e.g. `gpt-4o`) — a model family missing from `PRICES` reports $0 cost; the backend shows these costs on each service's Overview).
Test only: `APP_ENV=test` + `AI_TEST_BASE_URL` point AI calls at the backend
e2e's fake provider — ignored unless `APP_ENV=test`.

## Running
```bash
./run-local.sh        # local: picks Python 3.12/3.11/…/3.9, creates .venv, installs requirements, serves :8001
pip install -r requirements-dev.txt && pytest
```
Local runs pair with a local backend: backend `.env` `PYTHON_SERVICE_URL=http://localhost:8001`; this `.env` `BACKEND_API_URL=http://localhost:4000/api/v1`; same `PIPELINE_SECRET` in both.

**Python versions (owner runs every agent/automation locally on a Mac):** production is 3.11 (Docker); the code must also run on **3.9**, the Mac system Python. `tests/test_python_compat.py` fails on 3.10+-only syntax anywhere in `app/` or `jobs/` (`X | None` in type hints → `Optional[...]`, `match` statements), so every new job is checked automatically. `main.py` refuses to start below 3.9 with a clear message. A new dependency must support 3.9 too (check its `requires-python`).
Docker: `Dockerfile` (Python 3.11 + ffmpeg), listens on `$PORT`. Code must also run on Python 3.9 (the Mac system Python): write `Optional[...]`, not `X | None`.
