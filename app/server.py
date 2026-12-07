"""HTTP API the backend calls. All job endpoints need `x-pipeline-secret`."""
from typing import Optional
import logging
import os
from contextlib import asynccontextmanager

import sentry_sdk
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

import jobs  # noqa: F401  (registers every job)
from app.backend import BackendReporter
from app.context import JobContext
from app.registry import JOBS
from app.runner import Runner
from app.security import require_pipeline_secret

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
if os.getenv("SENTRY_DSN"):
    sentry_sdk.init(dsn=os.getenv("SENTRY_DSN"), traces_sample_rate=0.0, send_default_pii=False)

@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.runner = Runner()  # fresh pool each start
    yield
    app.state.runner.shutdown()


app = FastAPI(title="LogicMate jobs", lifespan=lifespan, docs_url=None, redoc_url=None)


class JobRequest(BaseModel):
    job_type: str
    run_id: str = Field(min_length=1, max_length=200)
    user_id: str
    userservice_id: Optional[str] = None
    settings: dict = Field(default_factory=dict)
    # The customer's own provider keys for this job only (provider -> key).
    keys: dict[str, str] = Field(default_factory=dict)


@app.get("/health")
def health():
    runner: Runner = app.state.runner
    if runner.shutting_down:
        return JSONResponse(status_code=503, content={"status": "shutting_down"})
    return {"status": "ok", "inflight": runner.inflight}


@app.get("/jobs", dependencies=[Depends(require_pipeline_secret)])
def list_jobs():
    return [
        {"job_type": s.job_type, "title": s.title, "kind": s.kind, "required_keys": list(s.required_keys)}
        for s in JOBS.values()
    ]


@app.post("/jobs/run", status_code=202, dependencies=[Depends(require_pipeline_secret)])
def run_job(req: JobRequest):
    runner: Runner = app.state.runner
    if runner.shutting_down:
        raise HTTPException(status_code=503, detail="Service is restarting — try again in a minute")
    spec = JOBS.get(req.job_type)
    if not spec:
        raise HTTPException(status_code=400, detail=f"Unknown job type: {req.job_type}")
    missing = [k for k in spec.required_keys if not req.keys.get(k)]
    if missing:
        raise HTTPException(status_code=400, detail=f"Missing keys: {', '.join(missing)}")
    if spec.any_of_keys and not any(req.keys.get(k) for k in spec.any_of_keys):
        raise HTTPException(status_code=400, detail=f"Needs one of these keys: {', '.join(spec.any_of_keys)}")
    allowed = set(spec.required_keys) | set(spec.any_of_keys)
    ctx = JobContext(
        job_type=req.job_type, run_id=req.run_id, user_id=req.user_id,
        userservice_id=req.userservice_id, settings=req.settings,
        _keys={k: v for k, v in req.keys.items() if k in allowed and v},
        reporter=BackendReporter(req.run_id, req.userservice_id),
    )
    runner.submit(spec, ctx)
    return {"status": "accepted", "run_id": req.run_id}
