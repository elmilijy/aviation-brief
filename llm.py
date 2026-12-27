#!/usr/bin/env python3
"""One model call, JSON back. Free providers only, tried in order.

Order: Groq, then OpenRouter, then Gemini. The first one whose key exists and
whose call succeeds wins. No key at all -> caller leaves the page untouched.
Keys are read from the environment only; nothing is stored in the repo.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

TIMEOUT = 180
LAST = {"provider": "", "model": ""}


def _post(url: str, body: dict, headers: dict) -> tuple[int, str]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
        "content-type": "application/json",
        # Cloudflare in front of api.groq.com rejects the default urllib agent with a 403 / 1010.
        "user-agent": "aviation-brief/1.0 (+https://github.com/elmilijy/aviation-brief)",
        "accept": "application/json",
        **headers})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return 200, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


def _openai_style(base: str, key: str, model: str, system: str, user: str) -> tuple[int, str]:
    code, text = _post(base, {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": 0.2,
        "max_tokens": 8000,
    }, {"authorization": f"Bearer {key}"})
    if code != 200:
        return code, text
    try:
        data = json.loads(text)
        return 200, data["choices"][0]["message"]["content"]
    except Exception as e:
        return 0, f"unreadable reply: {e}: {text[:200]}"


def _groq_models(key: str) -> list[str]:
    """Ask Groq which models this account can use, so a renamed model never breaks the job."""
    req = urllib.request.Request("https://api.groq.com/openai/v1/models", headers={
        "authorization": f"Bearer {key}",
        "user-agent": "aviation-brief/1.0 (+https://github.com/elmilijy/aviation-brief)",
        "accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode())
    except Exception:
        return []
    ids = [m.get("id", "") for m in data.get("data", [])]
    skip = ("whisper", "tts", "guard", "embed", "prompt-guard", "vision-preview")
    chat = [i for i in ids if i and not any(s2 in i.lower() for s2 in skip)]
    def rank(mid: str) -> tuple:
        m = mid.lower()
        big = 0 if ("120b" in m or "70b" in m or "32b" in m or "27b" in m) else 1
        fam = 0 if ("qwen" in m or "llama" in m or "gpt-oss" in m) else 1
        return (big, fam, len(mid))
    chat.sort(key=rank)
    return chat


def _groq(system: str, user: str) -> tuple[int, str]:
    key = os.environ.get("GROQ_API_KEY", "").strip()
    if not key:
        return 0, "no GROQ_API_KEY"
    models = [os.environ.get("GROQ_MODEL", "").strip()]
    models += _groq_models(key)[:3]
    seen, last = set(), (0, "no model tried")
    for model in models:
        if not model or model in seen:
            continue
        seen.add(model)
        code, text = _openai_style("https://api.groq.com/openai/v1/chat/completions", key, model, system, user)
        if code == 200:
            LAST.update(provider="groq", model=model)
            print(f"groq model: {model}")
            return code, text
        last = (code, f"{model}: {text[:160]}")
        if code in (401, 403):
            return last
    return last


def _openrouter(system: str, user: str) -> tuple[int, str]:
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key:
        return 0, "no OPENROUTER_API_KEY"
    model = os.environ.get("OPENROUTER_MODEL", "").strip() or "meta-llama/llama-3.3-70b-instruct:free"
    return _openai_style("https://openrouter.ai/api/v1/chat/completions", key, model, system, user)


def _gemini(system: str, user: str) -> tuple[int, str]:
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        return 0, "no GEMINI_API_KEY"
    model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.0-flash"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={key}"
    code, text = _post(url, {
        "systemInstruction": {"parts": [{"text": system}]},
        "contents": [{"role": "user", "parts": [{"text": user}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 8192},
    }, {})
    if code != 200:
        return code, text
    try:
        data = json.loads(text)
        parts = data["candidates"][0]["content"]["parts"]
        return 200, "".join(p.get("text", "") for p in parts)
    except Exception as e:
        return 0, f"unreadable reply: {e}: {text[:200]}"


PROVIDERS = [("groq", _groq), ("openrouter", _openrouter), ("gemini", _gemini)]


def available() -> list[str]:
    return [name for name, _ in PROVIDERS if _has_key(name)]


def _has_key(name: str) -> bool:
    env = {"groq": "GROQ_API_KEY", "openrouter": "OPENROUTER_API_KEY", "gemini": "GEMINI_API_KEY"}[name]
    return bool(os.environ.get(env, "").strip())


def complete(system: str, user: str) -> str:
    """Try each provider that has a key. Returns the first usable reply."""
    tried = []
    for name, fn in PROVIDERS:
        if not _has_key(name):
            continue
        code, text = fn(system, user)
        if code == 200 and text.strip():
            if not LAST["provider"]:
                LAST["provider"] = name
            print(f"provider {name} answered ({len(text)} chars)")
            return text
        tried.append(f"{name}: {code} {text[:200]}")
        print(f"provider {name} failed: {code} {text[:200]}")
    if not tried:
        raise RuntimeError("no provider key in the environment")
    raise RuntimeError("every provider failed: " + " | ".join(tried))


def _objects(text: str):
    """Yield every balanced {...} block starting at each opening brace.

    Nested items are yielded too, so a broken outer object still gives us the
    good items inside it.
    """
    for start in (i for i, ch in enumerate(text) if ch == "{"):
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    yield text[start:i + 1]
                    break


def extract_json(text: str) -> dict:
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        raise ValueError("no JSON object in the reply")
    try:
        return json.loads(text[start:end + 1])
    except Exception:
        pass
    # Salvage: parse the outer object, and where a piece is malformed, keep the good items.
    items, seen = [], set()
    for blk in _objects(text):
        try:
            obj = json.loads(blk)
        except Exception:
            continue
        if isinstance(obj, dict) and obj.get("ar") and (obj.get("i") is not None or obj.get("url")):
            key = obj.get("i") if obj.get("i") is not None else obj.get("url")
            if key not in seen:
                seen.add(key)
                items.append(obj)
        elif isinstance(obj, dict) and ("quick" in obj or "items" in obj):
            return obj
    if items:
        return {"items": items, "quick": [], "glossary": []}
    raise ValueError("no parsable JSON in the reply")
