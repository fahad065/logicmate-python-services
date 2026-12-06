"""Service settings. There are NO AI provider keys here: every key comes from
the customer's own account (bring-your-own-key), sent by the backend with
each job and kept in memory for that job only."""
import os

from dotenv import load_dotenv

load_dotenv()

# The NestJS API this service reports progress to, e.g. https://api.example.com/api/v1
BACKEND_API_URL = (os.getenv("BACKEND_API_URL") or "http://localhost:4000/api/v1").rstrip("/")

# Shared with the backend (same value on both). Sent as `x-pipeline-secret`
# in both directions. If it isn't set, the service refuses all jobs.
PIPELINE_SECRET = os.getenv("PIPELINE_SECRET", "")

# How many jobs one instance runs at the same time; more wait in the queue.
MAX_CONCURRENT_JOBS = int(os.getenv("MAX_CONCURRENT_JOBS", "3"))

# Scratch space for a job's files. Each run gets its own folder, deleted when
# the job ends. Anything to keep is uploaded (Cloudflare R2) by the job.
WORK_DIR = os.getenv("WORK_DIR", "/tmp/logicmate-jobs")

# Which model each AI provider uses for document reading (the customer's own
# key pays for it). Override only to follow a provider's model change.
AI_MODELS = {
    "anthropic": os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5"),
    "openai": os.getenv("OPENAI_MODEL", "gpt-5-mini"),
    "gemini": os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
}

# Tests only: send every AI call to a local fake instead of the provider.
# Ignored unless APP_ENV=test, so it can never redirect customer keys in
# production by mistake.
AI_TEST_BASE_URL = os.getenv("AI_TEST_BASE_URL", "") if os.getenv("APP_ENV") == "test" else ""
