# Traces — running log

Newest entry first. Append, don't rewrite.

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
