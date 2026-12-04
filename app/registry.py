"""Every job (agent or heavy automation step) registers itself here."""
from dataclasses import dataclass
from typing import Callable

from app.context import JobContext


@dataclass(frozen=True)
class JobSpec:
    job_type: str            # matches the service's pipeline type in the catalog
    title: str
    kind: str                # "agent" | "automation"
    required_keys: tuple[str, ...]
    run: Callable[[JobContext], dict]   # returns {"title": ..., ...}


JOBS: dict[str, JobSpec] = {}


def register(spec: JobSpec) -> JobSpec:
    if spec.job_type in JOBS:
        raise ValueError(f"Duplicate job type {spec.job_type}")
    JOBS[spec.job_type] = spec
    return spec
