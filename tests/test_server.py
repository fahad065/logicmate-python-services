import importlib
import time

import pytest
from fastapi.testclient import TestClient

from app import config


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(config, "PIPELINE_SECRET", "s3cret")
    calls = []
    import app.backend as backend

    def fake_call(self, method, path, body):
        calls.append((method, path, body))
        return True

    monkeypatch.setattr(backend.BackendReporter, "_call", fake_call)
    server = importlib.import_module("app.server")
    with TestClient(server.app) as c:
        c.calls = calls
        yield c


H = {"x-pipeline-secret": "s3cret"}
JOB = {"job_type": "selftest", "run_id": "run1", "user_id": "u1", "userservice_id": "us1"}


def test_health_is_public(client):
    assert client.get("/health").json()["status"] == "ok"


def test_rejects_wrong_or_missing_secret(client):
    assert client.post("/jobs/run", json=JOB).status_code == 401
    assert client.post("/jobs/run", json=JOB, headers={"x-pipeline-secret": "nope"}).status_code == 401


def test_refuses_everything_when_secret_not_set(client, monkeypatch):
    monkeypatch.setattr(config, "PIPELINE_SECRET", "")
    assert client.post("/jobs/run", json=JOB, headers={"x-pipeline-secret": ""}).status_code == 503


def test_unknown_job(client):
    r = client.post("/jobs/run", json={**JOB, "job_type": "no_such_job"}, headers=H)
    assert r.status_code == 400 and "Unknown job type" in r.json()["detail"]


def test_missing_required_key(client, monkeypatch):
    from app.registry import JOBS, JobSpec
    monkeypatch.setitem(JOBS, "needs_openai", JobSpec("needs_openai", "x", "agent", ("openai",), lambda ctx: {}))
    r = client.post("/jobs/run", json={**JOB, "job_type": "needs_openai"}, headers=H)
    assert r.status_code == 400 and "openai" in r.json()["detail"]


def test_selftest_runs_and_reports(client):
    r = client.post("/jobs/run", json=JOB, headers=H)
    assert r.status_code == 202
    for _ in range(50):
        if any(b.get("status") == "completed" for _, _, b in client.calls):
            break
        time.sleep(0.05)
    paths = [(m, p) for m, p, _ in client.calls]
    assert ("PATCH", "/pipeline-runs/run1/status") in paths
    assert ("PATCH", "/pipeline-runs/run1/log") in paths
    assert ("PATCH", "/userservices/us1/record-run") in paths
    assert any(b.get("status") == "completed" for _, _, b in client.calls)


def test_job_never_sees_keys_it_did_not_ask_for(client, monkeypatch):
    from app.registry import JOBS, JobSpec
    seen = {}

    def run(ctx):
        seen["openai"] = ctx.key("openai")
        seen["has_other"] = "anthropic" in ctx._keys
        return {}

    monkeypatch.setitem(JOBS, "k", JobSpec("k", "x", "agent", ("openai",), run))
    client.post("/jobs/run", json={**JOB, "job_type": "k", "keys": {"openai": "sk-1", "anthropic": "a"}}, headers=H)
    for _ in range(50):
        if seen:
            break
        time.sleep(0.05)
    assert seen == {"openai": "sk-1", "has_other": False}
