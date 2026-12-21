"""Tiny Ollama client. Every call returns or raises LLMError; callers decide the fallback."""
import json

import httpx

from .config import settings


class LLMError(Exception):
    pass


def _chat(messages, model=None, json_mode=False, options=None, keep_alive="30m"):
    payload = {
        "model": model or settings.ollama_model,
        "messages": messages,
        "stream": False,
        "keep_alive": keep_alive,
        "options": {"temperature": 0.2, "num_ctx": 4096, **(options or {})},
    }
    if json_mode:
        payload["format"] = "json"
    try:
        r = httpx.post(
            settings.ollama_url.rstrip("/") + "/api/chat",
            json=payload,
            timeout=settings.ollama_timeout_seconds,
        )
        r.raise_for_status()
        content = r.json()["message"]["content"]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise LLMError(f"{type(exc).__name__}: {exc}") from exc
    if not isinstance(content, str) or not content.strip():
        raise LLMError("empty model response")
    return content


def chat_text(messages, model=None, options=None) -> str:
    return _chat(messages, model=model, options=options).strip()


def chat_json(system: str, user: str, model=None, options=None) -> dict:
    content = _chat(
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        model=model, json_mode=True, options=options,
    )
    try:
        data = json.loads(content)
    except ValueError as exc:
        raise LLMError(f"model did not return JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LLMError("model returned JSON that is not an object")
    return data
