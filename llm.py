#!/usr/bin/env python3
"""One model call, JSON back. Reads the key from the environment only."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

API = "https://api.anthropic.com/v1/messages"
DEFAULT_MODEL = "claude-sonnet-4-5"
FALLBACK_MODELS = ["claude-sonnet-4-5", "claude-sonnet-4-20250514", "claude-3-7-sonnet-latest"]


def key() -> str | None:
    for name in ("ANTHROPIC_API_KEY", "NEWS_API_KEY"):
        v = os.environ.get(name, "").strip()
        if v:
            return v
    return None


def _call(model: str, system: str, user: str, k: str, max_tokens: int = 8000) -> tuple[int, str]:
    body = json.dumps({
        "model": model,
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }).encode()
    req = urllib.request.Request(API, data=body, headers={
        "x-api-key": k,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            data = json.loads(r.read().decode())
        text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        return 200, text
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # network
        return 0, str(e)


def complete(system: str, user: str) -> str:
    k = key()
    if not k:
        raise RuntimeError("no API key in the environment")
    models = [os.environ.get("NEWS_MODEL", "").strip()] + FALLBACK_MODELS
    seen, last = set(), ""
    for m in models:
        if not m or m in seen:
            continue
        seen.add(m)
        code, text = _call(m, system, user, k)
        if code == 200:
            print(f"model {m} answered")
            return text
        last = f"{m}: HTTP {code} {text[:300]}"
        print("model failed:", last)
        if code in (401, 403):
            break
    raise RuntimeError(f"no model answered: {last}")


def extract_json(text: str) -> dict:
    """Pull the first JSON object out of a reply that may carry prose or fences."""
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object in the reply")
    return json.loads(text[start:end + 1])
