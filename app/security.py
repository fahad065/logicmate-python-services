"""Backend ↔ Python authentication: one shared secret, `x-pipeline-secret`."""
from typing import Optional
import hmac

from fastapi import Header, HTTPException

from app import config


def secret_matches(value: Optional[str]) -> bool:
    expected = config.PIPELINE_SECRET
    return bool(expected) and hmac.compare_digest((value or "").encode(), expected.encode())


def require_pipeline_secret(x_pipeline_secret: Optional[str] = Header(default=None)) -> None:
    """FastAPI dependency for every endpoint the backend calls."""
    if not config.PIPELINE_SECRET:
        raise HTTPException(status_code=503, detail="PIPELINE_SECRET is not set on this service")
    if not secret_matches(x_pipeline_secret):
        raise HTTPException(status_code=401, detail="Invalid pipeline secret")
