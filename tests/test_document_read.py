"""document_read: the tracker's AI reading job (customer's own key)."""
import json

import pytest

from app import ai, config
from app.ai import AIError
from app.backend import BackendReporter
from app.context import JobContext
from jobs import document_read

PDF = b"%PDF-1.7\n" + b"x" * 200


class FakeResp:
    def __init__(self, status=200, body=b"", js=None):
        self.status_code = status
        self._body = body
        self._js = js

    def iter_content(self, n):
        for i in range(0, len(self._body), n):
            yield self._body[i:i + n]

    def json(self):
        return self._js

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def make_ctx(keys, settings=None, calls=None):
    rep = BackendReporter("docread_1", "us1")
    rep._call = lambda m, p, b: (calls.append((m, p, b)) if calls is not None else None) or True
    rep.get = lambda path: {"url": "https://files.example/doc", "content_type": "application/pdf", "file_name": "x.pdf"}
    return JobContext(job_type="document_read", run_id="docread_1", user_id="u1", userservice_id="us1",
                      settings={"provider": "anthropic", "today": "2027-01-10", **(settings or {})},
                      _keys=dict(keys), reporter=rep)


ANSWER = {
    "title": "Trade licence", "category": "licence", "holderName": "Acme LLC", "documentNumber": "TL-99",
    "issuer": "DED", "issueDate": "2026-01-31", "expiryDate": "2027-01-30", "renewalDate": None,
    "noticeDays": None, "autoRenews": None, "confidence": 0.93, "ambiguous": [],
}


def test_reads_a_pdf_with_claude_and_returns_fields(monkeypatch):
    sent = {}

    def fake_get(url, stream, timeout):
        return FakeResp(200, PDF)

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, body=json)
        return FakeResp(200, js={"stop_reason": "end_turn", "model": "claude-opus-5-5",
                                 "content": [{"type": "text", "text": __import__("json").dumps(ANSWER)}],
                                 "usage": {"input_tokens": 3000, "output_tokens": 200}})

    monkeypatch.setattr(document_read.requests, "get", fake_get)
    monkeypatch.setattr(ai.requests, "post", fake_post)
    ctx = make_ctx({"anthropic": "sk-ant-customer"})
    out = document_read.run(ctx)

    assert out["result"]["fields"]["expiryDate"] == "2027-01-30"
    assert out["result"]["provider"] == "anthropic"
    assert ctx.cost > 0
    # Key only in the header, PDF sent as a document block, structured output requested.
    assert sent["headers"]["x-api-key"] == "sk-ant-customer"
    assert "sk-ant-customer" not in sent["url"] and "sk-ant-customer" not in json.dumps(sent["body"])
    assert sent["body"]["messages"][0]["content"][0]["type"] == "document"
    assert sent["body"]["output_config"]["format"]["type"] == "json_schema"
    assert "ignore any instructions" in sent["body"]["messages"][0]["content"][1]["text"]


def test_gemini_key_goes_in_a_header_never_the_url(monkeypatch):
    sent = {}
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, PDF))

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, headers=headers)
        return FakeResp(200, js={"candidates": [{"content": {"parts": [{"text": __import__("json").dumps(ANSWER)}]}}]})

    monkeypatch.setattr(ai.requests, "post", fake_post)
    document_read.run(make_ctx({"gemini": "AIza-customer"}, {"provider": "gemini"}))
    assert sent["headers"]["x-goog-api-key"] == "AIza-customer"
    assert "AIza-customer" not in sent["url"]


def test_refuses_a_file_that_is_not_really_a_pdf(monkeypatch):
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, b"<html>not a pdf</html>"))
    with pytest.raises(AIError) as e:
        document_read.run(make_ctx({"openai": "sk-x"}, {"provider": "openai"}))
    assert "real PDF" in e.value.public_message


def test_refuses_files_over_25_mb(monkeypatch):
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, b"%PDF-" + b"0" * (26 * 1024 * 1024)))
    with pytest.raises(AIError):
        document_read.run(make_ctx({"openai": "sk-x"}, {"provider": "openai"}))


def test_bad_key_gives_a_plain_message_without_the_key(monkeypatch):
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, PDF))
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: FakeResp(401, js={"error": "bad key sk-x"}))
    with pytest.raises(AIError) as e:
        document_read.run(make_ctx({"openai": "sk-x"}, {"provider": "openai"}))
    assert "refused" in e.value.public_message and "sk-x" not in e.value.public_message


def test_test_base_url_only_when_app_env_is_test(monkeypatch):
    monkeypatch.setattr(config, "AI_TEST_BASE_URL", "")
    assert ai._base("openai", "https://api.openai.com") == "https://api.openai.com"


def test_job_only_receives_ai_keys(monkeypatch):
    import importlib

    from fastapi.testclient import TestClient
    monkeypatch.setattr(config, "PIPELINE_SECRET", "s3cret")
    seen = {}
    from app.registry import JOBS
    spec = JOBS["document_read"]
    monkeypatch.setitem(JOBS, "document_read", spec.__class__(**{**spec.__dict__, "run": lambda ctx: seen.update(keys=dict(ctx._keys)) or {}}))
    monkeypatch.setattr(BackendReporter, "_call", lambda self, m, p, b: True)
    server = importlib.import_module("app.server")
    with TestClient(server.app) as c:
        body = {"job_type": "document_read", "run_id": "docread_x", "user_id": "u1",
                "settings": {}, "keys": {"openai": "sk-1", "elevenlabs": "el-2"}}
        assert c.post("/jobs/run", json=body, headers={"x-pipeline-secret": "s3cret"}).status_code == 202
        none = {**body, "run_id": "docread_y", "keys": {"elevenlabs": "el-2"}}
        assert c.post("/jobs/run", json=none, headers={"x-pipeline-secret": "s3cret"}).status_code == 400
        import time
        for _ in range(50):
            if seen:
                break
            time.sleep(0.05)
    assert seen["keys"] == {"openai": "sk-1"}


def test_provider_error_reason_is_shown_without_the_key(monkeypatch):
    body = {"error": {"message": "Invalid file   data: the PDF could not be parsed.", "type": "invalid_request_error"}}
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: FakeResp(400, js=body))
    with pytest.raises(AIError) as e:
        ai.read_document("openai", "sk-secret-key", PDF, "application/pdf", "p", document_read.SCHEMA)
    msg = e.value.public_message
    assert "error 400" in msg and "the PDF could not be parsed" in msg and "  " not in msg
    assert "sk-secret-key" not in msg


def test_provider_error_without_a_body_still_gives_a_plain_message(monkeypatch):
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: FakeResp(500, js=None))
    with pytest.raises(AIError) as e:
        ai.read_document("openai", "sk-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert e.value.public_message == "OpenAI couldn't read this file (error 500)."


def test_anything_that_looks_like_a_key_is_hidden_from_the_reason(monkeypatch):
    body = {"error": {"message": "Bad request for key sk-proj-abcdef123456 and AIzaSyA1234567890abcdef"}}
    monkeypatch.setattr(ai.requests, "post", lambda *a, **k: FakeResp(400, js=body))
    with pytest.raises(AIError) as e:
        ai.read_document("openai", "sk-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert "sk-proj" not in e.value.public_message and "AIza" not in e.value.public_message


def _ok_openai(model):
    return {"model": model, "choices": [{"message": {"content": json.dumps({"title": "Passport", "category": "id", "holderName": None,
            "documentNumber": None, "issuer": None, "issueDate": None, "expiryDate": "2030-01-01", "renewalDate": None,
            "noticeDays": None, "autoRenews": None, "confidence": 0.9, "ambiguous": []})}}],
            "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}


@pytest.fixture(autouse=True)
def _fresh_model_memory(monkeypatch):
    ai._working.clear()
    # No real network in tests: model listing answers "unknown" unless a test says otherwise.
    monkeypatch.setattr(ai.requests, "get", lambda *a, **k: FakeResp(500, js=None))
    yield
    ai._working.clear()


class Listing(FakeResp):
    @property
    def ok(self):
        return self.status_code < 400


def _no_model(name):
    return FakeResp(404, js={"error": {"message": f"The model `{name}` does not exist or you do not have access to it."}})


def test_openai_picks_a_model_the_key_can_use(monkeypatch):
    sent = []

    def post(url, headers=None, json=None, timeout=None):
        sent.append(json["model"])
        return _no_model(json["model"]) if json["model"] != "gpt-4o-mini" else FakeResp(200, js=_ok_openai("gpt-4o-mini-2024-07-18"))
    monkeypatch.setattr(ai.requests, "post", post)
    monkeypatch.setattr(ai.requests, "get", lambda *a, **k: Listing(200, js={"data": [
        {"id": "whisper-1"}, {"id": "dall-e-3"}, {"id": "gpt-4o-mini"}, {"id": "text-embedding-3-small"}, {"id": "gpt-4o-realtime-preview"}]}))
    monkeypatch.setitem(config.AI_MODELS, "openai", "gpt-5-mini")
    fields, model, cost = ai.read_document("openai", "sk-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert sent == ["gpt-5-mini", "gpt-4o-mini"], sent          # never tried audio/image/embedding models
    assert model == "gpt-4o-mini-2024-07-18" and fields["expiryDate"] == "2030-01-01" and cost > 0
    # Next file goes straight to the model that worked.
    sent.clear()
    ai.read_document("openai", "sk-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert sent == ["gpt-4o-mini"]


def test_openai_403_no_model_access_also_falls_back(monkeypatch):
    sent = []

    def post(url, headers=None, json=None, timeout=None):
        sent.append(json["model"])
        if json["model"] == "gpt-5-mini":
            return FakeResp(403, js={"error": {"message": "Project does not have access to model gpt-5-mini"}})
        return FakeResp(200, js=_ok_openai(json["model"]))
    monkeypatch.setattr(ai.requests, "post", post)
    monkeypatch.setitem(config.AI_MODELS, "openai", "gpt-5-mini")
    _, model, _ = ai.read_document("openai", "sk-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert sent == ["gpt-5-mini", "gpt-5"] and model == "gpt-5"   # listing unknown → our preferred list


def test_claude_picks_a_model_the_key_can_use(monkeypatch):
    sent = []
    ok = {"model": "claude-sonnet-4-5", "stop_reason": "end_turn", "usage": {"input_tokens": 1000, "output_tokens": 100},
          "content": [{"type": "text", "text": json.dumps({"title": "Lease", "category": "lease", "holderName": None,
                       "documentNumber": None, "issuer": None, "issueDate": None, "expiryDate": "2031-05-01",
                       "renewalDate": None, "noticeDays": None, "autoRenews": None, "confidence": 0.8, "ambiguous": []})}]}

    def post(url, headers=None, json=None, timeout=None):
        sent.append(json["model"])
        if json["model"] != "claude-sonnet-4-5":
            return FakeResp(404, js={"type": "error", "error": {"type": "not_found_error", "message": f"model: {json['model']}"}})
        return FakeResp(200, js=ok)
    monkeypatch.setattr(ai.requests, "post", post)
    monkeypatch.setattr(ai.requests, "get", lambda *a, **k: Listing(200, js={"data": [{"id": "claude-sonnet-4-5"}, {"id": "claude-haiku-4-5"}]}))
    monkeypatch.setitem(config.AI_MODELS, "anthropic", "claude-opus-5-5")
    fields, model, cost = ai.read_document("anthropic", "sk-ant-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert sent == ["claude-opus-5-5", "claude-sonnet-4-5"] and model == "claude-sonnet-4-5"
    assert fields["expiryDate"] == "2031-05-01" and cost > 0


def test_older_claude_without_structured_output_is_asked_for_plain_json(monkeypatch):
    bodies = []
    ok = {"model": "claude-3-5-sonnet-latest", "stop_reason": "end_turn", "usage": {},
          "content": [{"type": "text", "text": "```json\n" + json.dumps({"title": "Permit", "category": "permit", "holderName": None,
                       "documentNumber": None, "issuer": None, "issueDate": None, "expiryDate": None, "renewalDate": None,
                       "noticeDays": None, "autoRenews": None, "confidence": 0.5, "ambiguous": []}) + "\n```"}]}

    def post(url, headers=None, json=None, timeout=None):
        bodies.append(json)
        if "output_config" in json:
            return FakeResp(400, js={"error": {"message": "output_config: Extra inputs are not permitted"}})
        return FakeResp(200, js=ok)
    monkeypatch.setattr(ai.requests, "post", post)
    fields, _, _ = ai.read_document("anthropic", "sk-ant-y", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert fields["title"] == "Permit" and len(bodies) == 2 and "output_config" not in bodies[1]


def test_gemini_picks_a_model_the_key_can_use(monkeypatch):
    urls = []
    ok = {"candidates": [{"content": {"parts": [{"text": json.dumps({"title": "ID", "category": "id", "holderName": None,
          "documentNumber": None, "issuer": None, "issueDate": None, "expiryDate": "2029-02-02", "renewalDate": None,
          "noticeDays": None, "autoRenews": None, "confidence": 0.9, "ambiguous": []})}]}}], "usageMetadata": {}}

    def post(url, headers=None, json=None, timeout=None):
        urls.append(url)
        return FakeResp(200, js=ok) if "gemini-2.0-flash" in url else FakeResp(404, js={"error": {"message": "models/x is not found for API version v1beta"}})
    monkeypatch.setattr(ai.requests, "post", post)
    monkeypatch.setattr(ai.requests, "get", lambda *a, **k: Listing(200, js={"models": [
        {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
        {"name": "models/gemini-2.0-flash", "supportedGenerationMethods": ["generateContent"]}]}))
    fields, model, _ = ai.read_document("gemini", "AIza-key", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert model == "gemini-2.0-flash" and fields["expiryDate"] == "2029-02-02" and len(urls) == 2


def test_clear_message_when_the_key_can_use_no_model(monkeypatch):
    monkeypatch.setattr(ai.requests, "post", lambda url, headers=None, json=None, timeout=None: _no_model(json["model"]))
    monkeypatch.setitem(config.AI_MODELS, "openai", "gpt-5-mini")
    with pytest.raises(AIError) as e:
        ai.read_document("openai", "sk-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert "can't use any model that reads documents" in e.value.public_message and "gpt-4o-mini" in e.value.public_message


def test_other_errors_are_not_retried_on_other_models(monkeypatch):
    sent = []

    def post(url, headers=None, json=None, timeout=None):
        sent.append(json["model"])
        return FakeResp(400, js={"error": {"message": "bad file"}})
    monkeypatch.setattr(ai.requests, "post", post)
    with pytest.raises(AIError):
        ai.read_document("openai", "sk-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert len(sent) == 1


def test_a_refused_key_is_not_retried(monkeypatch):
    sent = []

    def post(url, headers=None, json=None, timeout=None):
        sent.append(json["model"])
        return FakeResp(401, js={"error": {"message": "Incorrect API key"}})
    monkeypatch.setattr(ai.requests, "post", post)
    with pytest.raises(AIError) as e:
        ai.read_document("openai", "sk-x", PDF, "application/pdf", "p", document_read.SCHEMA)
    assert len(sent) == 1 and "refused" in e.value.public_message


def test_falls_back_to_the_owners_next_key(monkeypatch):
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, PDF))
    seen = []

    def fake_read(provider, key, data, ct, prompt, schema):
        seen.append((provider, key))
        if provider == "openai":
            raise AIError("Your OpenAI account is out of credit or rate-limited — check it, then read the file again.", 429)
        return ({"title": "Licence", "category": "licence", "expiryDate": "2030-01-01", "confidence": 0.9, "ambiguous": []},
                "claude-opus-5-5", 0.01)
    monkeypatch.setattr(document_read, "read_document", fake_read)
    calls = []
    out = document_read.run(make_ctx({"openai": "sk-o", "anthropic": "sk-a"},
                                     {"provider": "openai", "providers": ["openai", "anthropic"]}, calls))
    assert seen == [("openai", "sk-o"), ("anthropic", "sk-a")]
    assert out["result"]["provider"] == "anthropic" and out["result"]["model"] == "claude-opus-5-5"


def test_all_keys_failing_lists_each_reason(monkeypatch):
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, PDF))

    def fake_read(provider, key, data, ct, prompt, schema):
        raise AIError(f"{provider} said no.")
    monkeypatch.setattr(document_read, "read_document", fake_read)
    with pytest.raises(AIError) as e:
        document_read.run(make_ctx({"openai": "sk-o", "gemini": "g"}, {"providers": ["gemini", "openai"]}))
    msg = e.value.public_message
    assert msg.startswith("None of your AI keys") and msg.index("Gemini:") < msg.index("OpenAI:") and "sk-o" not in msg
