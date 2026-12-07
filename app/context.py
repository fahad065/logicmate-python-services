"""What a job receives: its settings, the customer's keys and a reporter."""
from typing import Optional
import os
import shutil
from dataclasses import dataclass, field

from app import config
from app.backend import BackendReporter


class MissingKeyError(Exception):
    """The customer hasn't added a key this job needs."""


class JobCancelled(Exception):
    """The service is shutting down; the job stops at its next step."""


@dataclass
class JobContext:
    job_type: str
    run_id: str
    user_id: str
    userservice_id: Optional[str]
    settings: dict
    _keys: dict = field(repr=False)  # never printed or logged
    reporter: BackendReporter = field(repr=False)
    cancelled: bool = False
    cost: float = 0.0

    def key(self, provider: str) -> str:
        value = self._keys.get(provider)
        if not value:
            raise MissingKeyError(f"Add your {provider} key under API Keys to run this.")
        return value

    def step(self, number: int, label: str) -> None:
        if self.cancelled:
            raise JobCancelled("Service restarted mid-run — please run it again")
        self.reporter.step(number, label)

    def log(self, message: str) -> None:
        self.reporter.log(message)

    def add_cost(self, amount: float) -> None:
        self.cost += amount

    @property
    def workdir(self) -> str:
        path = os.path.join(config.WORK_DIR, self.run_id)
        os.makedirs(path, exist_ok=True)
        return path

    def cleanup(self) -> None:
        shutil.rmtree(os.path.join(config.WORK_DIR, self.run_id), ignore_errors=True)
        self._keys.clear()
