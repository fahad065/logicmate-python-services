"""Reports a run's progress to the backend (the backend owns run records,
notifications and billing; this service only does the work)."""
import logging

import requests

from app import config

log = logging.getLogger("backend")


class BackendReporter:
    def __init__(self, run_id: str, userservice_id: str | None):
        self.run_id = run_id
        self.userservice_id = userservice_id

    def _call(self, method: str, path: str, body: dict) -> bool:
        try:
            r = requests.request(
                method,
                f"{config.BACKEND_API_URL}{path}",
                json=body,
                headers={"x-pipeline-secret": config.PIPELINE_SECRET},
                timeout=10,
            )
            if r.status_code >= 400:
                log.warning("%s %s -> %s", method, path, r.status_code)
                return False
            return True
        except requests.RequestException as e:  # never let reporting crash a job
            log.warning("%s %s failed: %s", method, path, e)
            return False

    def step(self, number: int, label: str) -> None:
        self._call("PATCH", f"/pipeline-runs/{self.run_id}/status",
                   {"status": "running", "currentStep": number, "stepLabel": label})

    def log(self, message: str) -> None:
        self._call("PATCH", f"/pipeline-runs/{self.run_id}/log", {"message": message[:2000]})

    def complete(self, title: str = "", cost: float = 0.0) -> None:
        self._call("PATCH", f"/pipeline-runs/{self.run_id}/status",
                   {"status": "completed", "title": title, "totalCost": round(cost, 4)})
        if self.userservice_id:
            self._call("PATCH", f"/userservices/{self.userservice_id}/record-run", {"cost": round(cost, 4)})

    def fail(self, error: str) -> bool:
        return self._call("PATCH", f"/pipeline-runs/{self.run_id}/status",
                          {"status": "failed", "errorMessage": error[:1000]})
