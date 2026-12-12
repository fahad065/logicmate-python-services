"""Calls an AI provider with the CUSTOMER'S own key (bring-your-own-key) to
read one document (PDF or photo) into structured JSON.

Keys are always sent in request headers — never in a URL, a log line or an
error message. Provider errors are turned into short, safe messages.

Model choice is automatic: the configured model is tried first; if the
customer's account can't use it (model not found / no access), we ask the
provider which models this key CAN use, pick the best one that reads
documents, and remember that choice (per key hash, in memory) so the next
file goes straight to it.
"""
import base64
import hashlib
import json
import logging
import re
import time
from typing import Dict, List, Optional, Tuple

import requests

from app import config

log = logging.getLogger("ai")

NAMES = {"openai": "OpenAI", "anthropic": "Claude", "gemini": "Gemini"}


class AIError(Exception):
    """A provider call failed; `public_message` is safe to show the customer."""

    def __init__(self, public_message: str, status: int = 0, model_unavailable: bool = False):
        super().__init__(public_message)
        self.public_message = public_message
        self.status = status
        self.model_unavailable = model_unavailable


# Preferred models per provider, best first. Used to rank what the key can use,
# and as the list to try when the provider's model list can't be fetched.
PREFERRED = {
    "openai": ["gpt-5-mini", "gpt-5", "gpt-4.1-mini", "gpt-4.1", "gpt-4o-mini", "gpt-4o"],
    "anthropic": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-opus-5", "claude-sonnet-5", "claude-haiku-5-5",
                  "claude-opus-4-8", "claude-opus-4-7", "claude-sonnet-4-6", "claude-opus-4-6", "claude-sonnet-4-5",
                  "claude-haiku-4-5", "claude-opus-4-1", "claude-sonnet-4-0", "claude-3-7-sonnet-latest",
                  "claude-3-5-sonnet-latest", "claude-3-5-haiku-latest"],
    "gemini": ["gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash", "gemini-1.5-flash", "gemini-1.5-pro"],
}
# Model ids that can't read a PDF/photo into text (audio, image generation, embeddings, …).
_NOT_FOR_DOCUMENTS = re.compile(
    r"(audio|realtime|transcribe|tts|whisper|dall-e|image|embedding|moderation|search|computer-use|codex|"
    r"instruct|babbage|davinci|aqa|live|veo|imagen|learnlm|gemma|thinking-exp)", re.I)
_FAMILY = {"openai": re.compile(r"^(gpt-|o\d)"), "anthropic": re.compile(r"^claude-"), "gemini": re.compile(r"^gemini-")}

# Approximate list prices (USD per 1M tokens) to report the customer's cost.
# Exact ids first; otherwise the longest matching prefix.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus": (5.0, 25.0),
    "claude-sonnet": (3.0, 15.0),
    "claude-haiku": (1.0, 5.0),
    "claude-3-5-haiku": (0.80, 4.0),
    "gpt-5-mini": (0.25, 2.0),
    "gpt-5-nano": (0.05, 0.40),
    "gpt-5": (1.25, 10.0),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "gpt-4.1": (2.0, 8.0),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.0),
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-pro": (1.25, 10.0),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-1.5-flash": (0.075, 0.30),
    "gemini-1.5-pro": (1.25, 5.0),
}

# The model that worked for a key, remembered for an hour (key hash only — never the key).
_CACHE_TTL = 3600
_working: Dict[str, Tuple[str, float]] = {}


def _price(model: str) -> Tuple[float, float]:
    if model in PRICES:
        return PRICES[model]
    best = ""
    for prefix in PRICES:
        if model.startswith(prefix) and len(prefix) > len(best):
            best = prefix
    return PRICES.get(best, (0.0, 0.0))


def _cost(model: str, tokens_in: int, tokens_out: int) -> float:
    p_in, p_out = _price(model)
    return (tokens_in * p_in + tokens_out * p_out) / 1_000_000


def _key_id(provider: str, key: str) -> str:
    return provider + ":" + hashlib.sha256(key.encode()).hexdigest()[:24]


def _base(provider: str, default: str) -> str:
    return f"{config.AI_TEST_BASE_URL.rstrip('/')}/{provider}" if config.AI_TEST_BASE_URL else default


_MODEL_PROBLEM = re.compile(
    r"model.*(not found|does not exist|not exist|not supported|unsupported|no access|not have access|"
    r"invalid|unknown|deprecated|retired|not available|unavailable)|"
    r"(not found|does not exist|no access|not have access|unknown|invalid).*model", re.I)


def _post(url: str, headers: dict, body: dict, provider: str) -> dict:
    try:
        r = requests.post(url, headers=headers, json=body, timeout=120)
    except requests.RequestException:
        raise AIError(f"Couldn't reach {provider} — please try again.")
    reason = _provider_reason(r) if r.status_code >= 400 else ""
    if r.status_code == 401 or (r.status_code == 403 and not _MODEL_PROBLEM.search(reason)):
        raise AIError(f"Your {provider} key was refused — check it under API Keys.", r.status_code)
    if r.status_code == 429:
        raise AIError(f"Your {provider} account is out of credit or rate-limited — check it, then read the file again.", 429)
    if r.status_code >= 400:
        log.warning("%s returned %s: %s", provider, r.status_code, reason)
        unavailable = r.status_code == 404 or bool(_MODEL_PROBLEM.search(reason))
        raise AIError(f"{provider} couldn't read this file (error {r.status_code})" + (f": {reason}" if reason else "."),
                      r.status_code, unavailable)
    try:
        return r.json()
    except ValueError:
        raise AIError(f"{provider} sent an unreadable answer.")


def _provider_reason(r) -> str:
    """The provider's own short error message (never contains the key), cut to 200 characters."""
    try:
        body = r.json()
    except ValueError:
        return ""
    err = body.get("error") if isinstance(body, dict) else None
    msg = err.get("message") if isinstance(err, dict) else (err if isinstance(err, str) else "")
    msg = " ".join(str(msg or "").split())
    # Belt and braces: never pass on anything that looks like a key.
    msg = re.sub(r"(sk-[A-Za-z0-9_\-]{4,}|AIza[0-9A-Za-z_\-]{10,}|[A-Za-z0-9_\-]{32,})", "[hidden]", msg)
    return msg[:200]


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = text.strip("`").split("\n", 1)[-1]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    try:
        data = json.loads(text)
    except ValueError:
        raise AIError("The AI answer wasn't in the expected format — try reading the file again.")
    if not isinstance(data, dict):
        raise AIError("The AI answer wasn't in the expected format — try reading the file again.")
    return data


# ── Which models can this key use? ───────────────────────────────────────
def _list_models(provider: str, key: str) -> List[str]:
    """Model ids this key can use, newest/listing order as the provider returns them. [] if unknown."""
    try:
        if provider == "openai":
            r = requests.get(_base("openai", "https://api.openai.com") + "/v1/models",
                             headers={"Authorization": f"Bearer {key}"}, timeout=20)
            ids = [m.get("id", "") for m in (r.json() or {}).get("data", [])] if r.ok else []
        elif provider == "anthropic":
            r = requests.get(_base("anthropic", "https://api.anthropic.com") + "/v1/models?limit=100",
                             headers={"x-api-key": key, "anthropic-version": "2023-06-01"}, timeout=20)
            ids = [m.get("id", "") for m in (r.json() or {}).get("data", [])] if r.ok else []
        elif provider == "gemini":
            r = requests.get(_base("gemini", "https://generativelanguage.googleapis.com") + "/v1beta/models?pageSize=200",
                             headers={"x-goog-api-key": key}, timeout=20)
            ids = [m.get("name", "").split("/")[-1] for m in (r.json() or {}).get("models", [])
                   if "generateContent" in (m.get("supportedGenerationMethods") or [])] if r.ok else []
        else:
            ids = []
    except (requests.RequestException, ValueError, AttributeError):
        return []
    fam = _FAMILY.get(provider)
    return [i for i in ids if i and (fam is None or fam.search(i)) and not _NOT_FOR_DOCUMENTS.search(i)]


def _rank(provider: str, available: List[str]) -> List[str]:
    """Preferred models first (in our order), then everything else the key has, in the provider's order."""
    pref = PREFERRED.get(provider, [])
    ordered = [m for m in pref if m in available]
    # Dated/snapshot ids of a preferred model (e.g. gpt-4.1-mini-2025-04-14) count as that model.
    for p in pref:
        for m in available:
            if m not in ordered and m.startswith(p + "-"):
                ordered.append(m)
    ordered += [m for m in available if m not in ordered and not re.search(r"(preview|exp|latest-dev)", m)]
    return ordered


def _candidates(provider: str, key: str, skip: List[str]) -> List[str]:
    available = _list_models(provider, key)
    ranked = _rank(provider, available) if available else PREFERRED.get(provider, [])
    return [m for m in ranked if m not in skip][:6]


# ── One call to one model ────────────────────────────────────────────────
def _call(provider: str, model: str, key: str, b64: str, content_type: str,
          prompt: str, schema: dict) -> Tuple[dict, str, float]:
    is_pdf = content_type == "application/pdf"

    if provider == "anthropic":
        block = ({"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": b64}}
                 if is_pdf else
                 {"type": "image", "source": {"type": "base64", "media_type": content_type, "data": b64}})
        url = _base("anthropic", "https://api.anthropic.com") + "/v1/messages"
        try:
            res = _post(
                url,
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
        except AIError as e:
            # Older Claude models don't take effort / structured output: ask for plain JSON instead.
            if e.model_unavailable or e.status != 400:
                raise
            res = _post(
                url,
                {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                {
                    "model": model, "max_tokens": 4000,
                    "messages": [{"role": "user", "content": [block, {"type": "text", "text":
                                  prompt + "\n\nAnswer with JSON only, matching this schema:\n" + json.dumps(schema)}]}],
                },
                "Claude",
            )
        if res.get("stop_reason") == "refusal":
            raise AIError("Claude declined to read this file — enter the details by hand.")
        text = "".join(b.get("text", "") for b in res.get("content", []) if b.get("type") == "text")
        usage = res.get("usage") or {}
        used = res.get("model") or model
        return _parse_json(text), used, _cost(used, usage.get("input_tokens", 0), usage.get("output_tokens", 0))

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
        used = res.get("model") or model
        return _parse_json(choice.get("content", "")), used, _cost(used, usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0))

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


def read_document(provider: str, key: str, data: bytes, content_type: str,
                  prompt: str, schema: dict) -> Tuple[dict, str, float]:
    """Returns (parsed JSON, model actually used, approximate cost in USD)."""
    if provider not in NAMES:
        raise AIError("Unsupported AI provider.")
    b64 = base64.standard_b64encode(data).decode("ascii")
    kid = _key_id(provider, key)
    remembered: Optional[Tuple[str, float]] = _working.get(kid)
    first = remembered[0] if remembered and remembered[1] > time.time() else (config.AI_MODELS.get(provider) or PREFERRED[provider][0])

    tried = [first]
    try:
        out = _call(provider, first, key, b64, content_type, prompt, schema)
        _working[kid] = (first, time.time() + _CACHE_TTL)
        return out
    except AIError as e:
        if not e.model_unavailable:
            raise
        log.warning("%s model %s not available for this key; looking for another", provider, first)

    for m in _candidates(provider, key, tried):
        tried.append(m)
        try:
            out = _call(provider, m, key, b64, content_type, prompt, schema)
            _working[kid] = (m, time.time() + _CACHE_TTL)
            log.info("%s: using %s for this key", provider, m)
            return out
        except AIError as e:
            if not e.model_unavailable:
                raise
    _working.pop(kid, None)
    raise AIError(f"Your {NAMES[provider]} account can't use any model that reads documents (tried {', '.join(tried)}). "
                  "Check your plan and billing with them, or choose another AI key on the Overview tab.", 404, True)
