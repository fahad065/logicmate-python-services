"""Calls an AI provider with the CUSTOMER'S own key (bring-your-own-key) to
read one document (PDF or photo) into structured JSON.

Keys are always sent in request headers — never in a URL, a log line or an
error message. Provider errors are turned into short, safe messages.
"""
import base64
import json
import logging

import requests

from app import config

log = logging.getLogger("ai")


class AIError(Exception):
    """A provider call failed; `public_message` is safe to show the customer."""

    def __init__(self, public_message: str):
        super().__init__(public_message)
        self.public_message = public_message


# Approximate list prices (USD per 1M tokens) to report the customer's cost.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "gpt-5-mini": (0.25, 2.0),
    "gemini-2.5-flash": (0.30, 2.50),
}


def _cost(model: str, tokens_in: int, tokens_out: int) -> float:
    p_in, p_out = PRICES.get(model, (0.0, 0.0))
    return (tokens_in * p_in + tokens_out * p_out) / 1_000_000


def _base(provider: str, default: str) -> str:
    return f"{config.AI_TEST_BASE_URL.rstrip('/')}/{provider}" if config.AI_TEST_BASE_URL else default


def _post(url: str, headers: dict, body: dict, provider: str) -> dict:
    try:
        r = requests.post(url, headers=headers, json=body, timeout=120)
    except requests.RequestException:
        raise AIError(f"Couldn't reach {provider} — please try again.")
    if r.status_code in (401, 403):
        raise AIError(f"Your {provider} key was refused — check it under API Keys.")
    if r.status_code == 429:
        raise AIError(f"Your {provider} account is out of credit or rate-limited — check it, then read the file again.")
    if r.status_code >= 400:
        log.warning("%s returned %s", provider, r.status_code)
        raise AIError(f"{provider} couldn't read this file (error {r.status_code}).")
    try:
        return r.json()
    except ValueError:
        raise AIError(f"{provider} sent an unreadable answer.")


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[-1]
    try:
        data = json.loads(text)
    except ValueError:
        raise AIError("The AI answer wasn't in the expected format — try reading the file again.")
    if not isinstance(data, dict):
        raise AIError("The AI answer wasn't in the expected format — try reading the file again.")
    return data


def read_document(provider: str, key: str, data: bytes, content_type: str,
                  prompt: str, schema: dict) -> tuple[dict, str, float]:
    """Returns (parsed JSON, model, approximate cost in USD)."""
    b64 = base64.standard_b64encode(data).decode("ascii")
    model = config.AI_MODELS.get(provider, "")
    is_pdf = content_type == "application/pdf"

    if provider == "anthropic":
        block = ({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}}
                 if is_pdf else
                 {"type": "image", "source": {"type": "base64", "media_type": content_type, "data": b64}})
        res = _post(
            _base("anthropic", "https://api.anthropic.com") + "/v1/messages",
            {"x-api-key": key, "anthropic-version": "2023-06-01",
             "anthropic-beta": "server-side-fallback-2026-07-01", "content-type": "application/json"},
            {
                "model": model, "max_tokens": 4000,
                # Extraction needs little reasoning; structured output guarantees the JSON shape.
                "output_config": {"effort": "low", "format": {"type": "json_schema", "schema": schema}},
                "fallbacks": "default",
                "messages": [{"role": "user", "content": [block, {"type": "text", "text": prompt}]}],
            },
            "Claude",
        )
        if res.get("stop_reason") == "refusal":
            raise AIError("Claude declined to read this file — enter the details by hand.")
        text = "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text")
        usage = res.get("usage") or {}
        used = res.get("model") or model
        return _parse_json(text), used, _cost(model, usage.get("input_tokens", 0), usage.get("output_tokens", 0))

    if provider == "openai":
        part = ({"type": "file", "file": {"filename": "document.pdf", "file_data": f"data:application/pdf;base64,{b64}"}}
                if is_pdf else
                {"type": "image_url", "image_url": {"url": f"data:{content_type};base64,{b64}"}})
        res = _post(
            _base("openai", "https://api.openai.com") + "/v1/chat/completions",
            {"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            {
                "model": model,
                "response_format": {"type": "json_schema", "json_schema": {"name": "document", "strict": True, "schema": schema}},
                "messages": [{"role": "user", "content": [part, {"type": "text", "text": prompt}]}],
            },
            "OpenAI",
        )
        choice = (res.get("choices") or [{}])[0].get("message") or {}
        if choice.get("refusal"):
            raise AIError("OpenAI declined to read this file — enter the details by hand.")
        usage = res.get("usage") or {}
        return _parse_json(choice.get("content", "")), model, _cost(model, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))

    if provider == "gemini":
        res = _post(
            _base("gemini", "https://generativelanguage.googleapis.com") + f"/v1beta/models/{model}:generateContent",
            {"x-goog-api-key": key, "Content-Type": "application/json"},
            {
                "contents": [{"role": "user", "parts": [
                    {"inline_data": {"mime_type": content_type, "data": b64}},
                    {"text": prompt + "\n\nAnswer with JSON matching this schema:\n" + json.dumps(schema)},
                ]}],
                "generationConfig": {"responseMimeType": "application/json"},
            },
            "Gemini",
        )
        parts = ((res.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        usage = res.get("usageMetadata") or {}
        return (_parse_json("".join(p.get("text", "") for p in parts)), model,
                _cost(model, usage.get("promptTokenCount", 0), usage.get("candidatesTokenCount", 0)))

    raise AIError("Unsupported AI provider.")
