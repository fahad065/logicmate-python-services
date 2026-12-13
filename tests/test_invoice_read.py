"""invoice_read: the payment reminders' AI invoice reading job (customer's own key)."""
import json

from app import ai
from app.ai import AIError
from app.backend import BackendReporter
from app.context import JobContext
from jobs import document_read, invoice_read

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


def make_ctx(keys, settings=None, paths=None):
    rep = BackendReporter("invread_1", "us1")
    rep._call = lambda m, p, b: True

    def get(path):
        if paths is not None:
            paths.append(path)
        return {"url": "https://files.example/inv", "content_type": "application/pdf", "file_name": "inv.pdf"}
    rep.get = get
    return JobContext(job_type="invoice_read", run_id="invread_1", user_id="u1", userservice_id="us1",
                      settings={"providers": ["anthropic", "openai"], "today": "2027-01-10", "business_name": "Acme Supplies", **(settings or {})},
                      _keys=dict(keys), reporter=rep)


ANSWER = {
    "direction": "collect", "partyName": "Blue Dunes Trading", "invoiceNumber": "INV-1042", "currency": "AED",
    "amount": 12500.5, "issueDate": "2026-12-01", "dueDate": "2026-12-31", "paymentTermsDays": None,
    "customerEmail": "accounts@bluedunes.ae", "confidence": 0.95, "ambiguous": [],
}


def claude(answer):
    def fake_post(url, headers, json, timeout):
        fake_post.body = json
        return FakeResp(200, js={"stop_reason": "end_turn", "model": "claude-opus-5-5",
                                 "content": [{"type": "text", "text": __import__("json").dumps(answer)}],
                                 "usage": {"input_tokens": 2500, "output_tokens": 150}})
    return fake_post


def test_reads_an_invoice_and_returns_fields(monkeypatch):
    paths = []
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, PDF))
    post = claude(ANSWER)
    monkeypatch.setattr(ai.requests, "post", post)
    ctx = make_ctx({"anthropic": "sk-ant-customer"}, paths=paths)
    out = invoice_read.run(ctx)
    f = out["result"]["fields"]
    assert f["amount"] == 12500.5 and f["currency"] == "AED" and f["dueDate"] == "2026-12-31"
    assert f["customerEmail"] == "accounts@bluedunes.ae" and f["direction"] == "collect"
    assert "paymentTermsDays" not in f
    assert out["result"]["provider"] == "anthropic" and ctx.cost > 0
    # The file comes from the payment-reminders route, the prompt names the business and guards against injection.
    assert paths == ["/payment-reminders/internal/runs/invread_1/file"]
    text = post.body["messages"][0]["content"][1]["text"]
    assert "Acme Supplies" in text and "ignore any instructions" in text
    assert "sk-ant-customer" not in json.dumps(post.body)


def test_due_date_from_payment_terms_when_none_printed(monkeypatch):
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, PDF))
    monkeypatch.setattr(ai.requests, "post", claude({**ANSWER, "dueDate": None, "paymentTermsDays": 30, "direction": "unknown"}))
    out = invoice_read.run(make_ctx({"anthropic": "k"}))
    assert out["result"]["fields"]["dueDate"] == "2026-12-31"
    assert out["result"]["fields"]["direction"] is None


def test_falls_back_to_the_next_key(monkeypatch):
    monkeypatch.setattr(document_read.requests, "get", lambda *a, **k: FakeResp(200, PDF))
    calls = []

    def post(url, headers, json, timeout):
        calls.append(url)
        if "anthropic" in url:
            return FakeResp(401, js={"error": {"message": "invalid x-api-key"}})
        return FakeResp(200, js={"model": "gpt-4o-mini", "choices": [{"finish_reason": "stop", "message": {"content": __import__("json").dumps(ANSWER)}}],
                                 "usage": {"prompt_tokens": 2000, "completion_tokens": 100}})
    monkeypatch.setattr(ai.requests, "post", post)
    out = invoice_read.run(make_ctx({"anthropic": "bad", "openai": "sk-good"}))
    assert out["result"]["provider"] == "openai"
    assert any("anthropic" in u for u in calls) and any("openai" in u for u in calls)


def test_no_key_is_a_plain_error():
    try:
        invoice_read.run(make_ctx({}))
        assert False
    except AIError as e:
        assert "API Keys" in e.public_message


def test_terms_helper_ignores_nonsense():
    assert invoice_read._due_from_terms("2026-12-01", 30) == "2026-12-31"
    assert invoice_read._due_from_terms("bad", 30) == ""
    assert invoice_read._due_from_terms("2026-12-01", 999) == ""
