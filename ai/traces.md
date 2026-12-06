# Traces — running log

Newest entry first. Append, don't rewrite.

---

## 2026-12-06 — `document_read` job (Document Expiry & Renewal Tracker)

New job `document_read` (`jobs/document_read.py`) reads one tracked document
(PDF or photo) with the customer's own key — `any_of_keys` openai/anthropic/
gemini (new `JobSpec` field: the job needs one of them; only those reach the
job). The file comes from a fresh 5-minute link the backend gives on
`GET /document-tracker/internal/runs/:runId/file` (so a queued job never holds
an expired link), streamed with a 25 MB cap, magic bytes checked, kept in
memory only. `app/ai.py` calls the provider (keys in headers only; structured
JSON; refusals and 401/403/429 turned into safe customer messages via
`AIError`, which the runner reports without Sentry). The result goes back on
`complete(..., result=…)`. Models in `config.AI_MODELS` (env overridable).
`AI_TEST_BASE_URL` (fake provider for the backend e2e) works only with
`APP_ENV=test`. 14 pytest tests.

---

## 2026-12-04 — Rebuilt as a job service; YouTube and Instagram removed

Owner decision: build new agents/automations from scratch. Removed the YouTube
and Instagram pipelines, `core/`, `cron_runner.py` and `get_youtube_token.py`
(they read `OPENAI_API_KEY`/`ATLAS_API_KEY` from the environment, the YouTube
uploader logged in to the backend as the admin, and the Instagram pipeline
imported functions that no longer existed). New layout (`app/`, `jobs/`,
`tests/`) and contract `POST /jobs/run` described in `CLAUDE.md`: one shared
`PIPELINE_SECRET` both ways, customer keys sent per job, bounded pool,
graceful shutdown. Only job so far: `selftest`. 7 pytest tests.

---

## 2026-11-07 — `ai/` folder created, no work started (correctly — not this service's phase yet)

`fahad-development` branch created from `main` and pushed. This `ai/`
folder written alongside the fuller one in the backend repo. No code
changes made here — this service's only phase (Phase 7, agents/automations)
hasn't been reached. Check
`ai-agents-automations-backend/ai/traces.md` for current phase status
before starting anything here related to this migration.
