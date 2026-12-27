#!/usr/bin/env python3
"""Candidate items for the news page. Plain HTTP, no model, no key.

Each source returns dicts: {source, title, url, date, snippet}. A source that
fails is skipped: the page never claims a source it could not read.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import urllib.parse
import urllib.request

UA = {"User-Agent": "Mozilla/5.0 (compatible; aviation-brief/1.0; +github pages)"}


def _get(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _text(s: str) -> str:
    s = re.sub(r"<[^>]+>", " ", s)
    return " ".join(html.unescape(s).split())


def faa_fr() -> list[dict]:
    out = []
    for term in ("airworthiness directive", "CRJ 900"):
        q = urllib.parse.urlencode([
            ("conditions[term]", term),
            ("order", "newest"),
            ("per_page", "8"),
            ("fields[]", "title"),
            ("fields[]", "publication_date"),
            ("fields[]", "html_url"),
            ("fields[]", "abstract"),
        ])
        try:
            data = json.loads(_get(f"https://www.federalregister.gov/api/v1/documents.json?{q}"))
        except Exception:
            continue
        for r in data.get("results", []):
            out.append({
                "source": "FAA · Federal Register",
                "title": r.get("title", ""),
                "url": r.get("html_url", ""),
                "date": r.get("publication_date", ""),
                "snippet": _text(r.get("abstract") or "")[:400],
            })
    return out


def easa_ad() -> list[dict]:
    out = []
    try:
        home = _get("https://ad.easa.europa.eu/")
    except Exception:
        return out
    seen, links = set(), []
    for href in re.findall(r'href="(https://ad\.easa\.europa\.eu/ad/[^"]+)"', home):
        if href not in seen:
            seen.add(href)
            links.append(href)
    for url in links[:6]:
        title, date, snippet = "", "", ""
        try:
            page = _get(url)
            m = re.search(r"<h2[^>]*>(.*?)</h2>", page, re.S)
            title = _text(m.group(1)) if m else ""
            m = re.search(r'itemprop="datePublished"[^>]*content="([^"]+)"', page)
            date = m.group(1) if m else ""
            m = re.search(r'<div class="[^"]*teaser[^"]*"[^>]*>(.*?)</div>', page, re.S)
            snippet = _text(m.group(1))[:400] if m else ""
        except Exception:
            continue
        out.append({"source": "EASA AD", "title": title, "url": url, "date": date, "snippet": snippet})
    return out


def ecaa() -> list[dict]:
    out = []
    try:
        page = _get("https://www.civilaviation.gov.eg/ECAA/Legisation")
    except Exception:
        return out
    for href in re.findall(r'href="(/ECAA_GenDownloadRes\?[^"]+)"', page):
        href = html.unescape(href)
        m = re.search(r"fileName=([^&]+)", href)
        if not m:
            continue
        name = urllib.parse.unquote_plus(m.group(1))
        if "_en_" not in urllib.parse.unquote(href) and "en_" not in href:
            continue  # the Arabic twin of the same document
        d = re.search(r"(20\d{6})_", href)
        when = f"{d.group(1)[:4]}-{d.group(1)[4:6]}-{d.group(1)[6:8]}" if d else ""
        out.append({
            "source": "ECAA Egypt · legislation",
            "title": name.replace("_", " · "),
            "url": "https://www.civilaviation.gov.eg" + href,
            "date": when,
            "snippet": "",
        })
    return out[:20]


def avherald() -> list[dict]:
    out = []
    try:
        page = _get("https://avherald.com/h?rss=1")
    except Exception:
        return out
    for item in re.findall(r"<item>(.*?)</item>", page, re.S)[:15]:
        m = re.search(r"<title>(.*?)</title>", item, re.S)
        l = re.search(r"<link>(.*?)</link>", item, re.S)
        d = re.search(r"<pubDate>(.*?)</pubDate>", item, re.S)
        if not (m and l):
            continue
        out.append({
            "source": "The Aviation Herald",
            "title": _text(m.group(1)),
            "url": l.group(1).strip(),
            "date": _text(d.group(1)) if d else "",
            "snippet": "",
        })
    return out


def collect() -> list[dict]:
    items: list[dict] = []
    for fn in (easa_ad, faa_fr, ecaa, avherald):
        try:
            items.extend(fn())
        except Exception:
            continue
    # de-duplicate on url
    seen, out = set(), []
    for it in items:
        if not it.get("url") or it["url"] in seen:
            continue
        seen.add(it["url"])
        out.append(it)
    return out


if __name__ == "__main__":
    got = collect()
    print(f"{len(got)} candidates")
    for it in got[:40]:
        print(f"- [{it['source']}] {it['title'][:90]} | {it['url'][:60]}")
