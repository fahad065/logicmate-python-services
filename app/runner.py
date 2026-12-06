"""Runs jobs on a bounded thread pool and reports the outcome."""
import logging
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor

import sentry_sdk

from app import config
from app.ai import AIError
from app.context import JobCancelled, JobContext, MissingKeyError
from app.registry import JobSpec

log = logging.getLogger("runner")


class Runner:
    def __init__(self, workers: int = config.MAX_CONCURRENT_JOBS):
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        self._lock = threading.Lock()
        self._inflight: dict[str, JobContext] = {}
        self.shutting_down = False

    @property
    def inflight(self) -> int:
        with self._lock:
            return len(self._inflight)

    def submit(self, spec: JobSpec, ctx: JobContext) -> None:
        with self._lock:
            self._inflight[ctx.run_id] = ctx
        self._pool.submit(self._execute, spec, ctx)

    def _execute(self, spec: JobSpec, ctx: JobContext) -> None:
        try:
            result = spec.run(ctx) or {}
            ctx.reporter.complete(title=str(result.get("title", "")), cost=ctx.cost,
                                  result=result.get("result") if isinstance(result.get("result"), dict) else None)
        except (MissingKeyError, JobCancelled) as e:
            ctx.reporter.fail(str(e))
        except AIError as e:  # expected (bad key, no credit, unreadable file): no Sentry noise
            ctx.reporter.fail(e.public_message)
        except Exception as e:  # report every failure; never crash the worker
            log.error("job %s (%s) failed: %s\n%s", ctx.run_id, spec.job_type, e, traceback.format_exc())
            with sentry_sdk.new_scope() as scope:
                scope.set_tag("tenantUserId", ctx.user_id)
                scope.set_tag("jobType", spec.job_type)
                scope.set_tag("runId", ctx.run_id)
                sentry_sdk.capture_exception(e)
            # Never echo raw exception text to the customer (it can carry
            # URLs or provider responses); the full error goes to Sentry/logs.
            ctx.reporter.fail(getattr(e, "public_message", None) or "Something went wrong — please try again.")
        finally:
            ctx.cleanup()
            with self._lock:
                self._inflight.pop(ctx.run_id, None)

    def shutdown(self) -> None:
        """Deploy/restart: stop new work, tell running jobs to stop at their
        next step, and mark them failed so nothing is left 'running'."""
        self.shutting_down = True
        with self._lock:
            running = list(self._inflight.values())
        for ctx in running:
            ctx.cancelled = True
            ctx.reporter.fail("Service restarted mid-run — please run it again")
        self._pool.shutdown(wait=False, cancel_futures=True)
