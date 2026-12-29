#!/usr/bin/env python3
"""Rebuild app.html from app-src.html with the run's stamp.

The app reads news.html and observation.html at open, so it always shows their
content; this step keeps the file itself freshly built by the same scheduled job.
"""
from __future__ import annotations

import datetime as dt
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent
SRC = ROOT / "app-src.html"
OUT = ROOT / "app.html"


def main() -> int:
    now = dt.datetime.now(dt.timezone.utc)
    src = SRC.read_text(encoding="utf-8")
    page = src.replace("{{BUILD_ISO}}", f"{now:%Y-%m-%dT%H:%M:%SZ}")
    OUT.write_text(page, encoding="utf-8")
    print(f"wrote app.html ({len(page):,} bytes) build={now:%Y-%m-%dT%H:%M:%SZ}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
