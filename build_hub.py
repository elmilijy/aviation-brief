#!/usr/bin/env python3
"""Rebuild the hub (index.html) with the two pages' own build stamps."""
from __future__ import annotations
import pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent
TPL = ROOT / "template_hub.html"
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import wx  # noqa: E402


def stamp_of(name: str) -> str:
    p = ROOT / name
    if not p.exists():
        return "—"
    m = re.search(r'class="brief-updated">آخر تحديث: ([^<]+)<', p.read_text(encoding="utf-8"))
    return m.group(1).strip() if m else "—"


def main() -> int:
    news = stamp_of("news.html")
    obs = stamp_of("observation.html")
    page = (TPL.read_text(encoding="utf-8")
            .replace("{{UPDATED}}", wx.stamp_now())
            .replace("{{NEWS_STAMP}}", news)
            .replace("{{OBS_STAMP}}", obs))
    (ROOT / "index.html").write_text(page, encoding="utf-8")
    print(f"hub: news={news} obs={obs}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
