"""A job that does no AI work: proves the backend → Python → backend round
trip (shared secret, run record, steps, logs, completion) works end to end."""
import time

from app.context import JobContext
from app.registry import JobSpec, register


def run(ctx: JobContext) -> dict:
    ctx.step(1, "Connected to the job service")
    ctx.log("Received the job from the backend.")
    time.sleep(float(ctx.settings.get("delay_seconds", 0)))
    ctx.step(2, "Reported back to the backend")
    ctx.log("Progress updates reached the backend.")
    return {"title": "Self-test passed"}


register(JobSpec(job_type="selftest", title="Self-test", kind="agent", required_keys=(), run=run))
