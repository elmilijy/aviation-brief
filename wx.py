#!/usr/bin/env python3
"""Weather fetch + deterministic METAR/TAF decode. No model, no API key.

Primary feed: aviationweather.gov (NOAA) JSON API.
Cross-check feed: ogimet.com raw text.

The decode is pure template logic: every phrase the page shows comes from a
token in the raw report, so nothing is invented.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.parse
import urllib.request

STATIONS = [
    ("HECA", "القاهرة", "Cairo Intl"),
    ("HESH", "شرم الشيخ", "Sharm El Sheikh"),
    ("HEGN", "الغردقة", "Hurghada"),
    ("HEMA", "مرسى علم", "Marsa Alam"),
    ("HELX", "الأقصر", "Luxor"),
]
STATION_NAME = {s[0]: s[1] for s in STATIONS}

UA = {"User-Agent": "aviation-brief/1.0 (+github pages)"}
UTC = dt.timezone.utc

EN_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

WX_WORDS = {
    "SA": ("sand", "رمال"),
    "SS": ("sandstorm", "عاصفة رملية"),
    "DU": ("widespread dust", "أتربة"),
    "HZ": ("haze", "شبورة جافة"),
    "BR": ("mist", "شبورة خفيفة"),
    "FG": ("fog", "شبورة كثيفة"),
    "FU": ("smoke", "دخان"),
    "RA": ("rain", "مطر"),
    "SHRA": ("rain showers", "زخات مطر"),
    "DZ": ("drizzle", "رذاذ"),
    "TS": ("thunderstorm", "عاصفة رعدية"),
    "TSRA": ("thunderstorm with rain", "عاصفة رعدية مع مطر"),
    "GR": ("hail", "بَرَد"),
    "SN": ("snow", "ثلج"),
    "SQ": ("squalls", "هبات شديدة"),
    "PO": ("dust devils", "دوامات ترابية"),
    "DS": ("duststorm", "عاصفة ترابية"),
    "VC": ("in the vicinity", "في المحيط القريب"),
}

CLOUD_WORDS = {
    "FEW": ("few", "قليل"),
    "SCT": ("scattered", "متفرق"),
    "BKN": ("broken", "متكسر"),
    "OVC": ("overcast", "غطاء كامل"),
}

TREND_AR = {
    "NOSIG": ("no significant change expected", "مفيش تغيير مهم متوقع"),
}


# ---------------------------------------------------------------- time helpers
def cairo_offset(moment: dt.datetime) -> int:
    """Egypt: UTC+2, and UTC+3 under the DST window (last Fri of April to last Thu of October)."""
    y = moment.year
    # last Friday of April
    d = dt.date(y, 4, 30)
    while d.weekday() != 4:
        d -= dt.timedelta(days=1)
    start = dt.datetime(d.year, d.month, d.day, 0, tzinfo=UTC)
    # last Thursday of October, 24:00
    d2 = dt.date(y, 10, 31)
    while d2.weekday() != 3:
        d2 -= dt.timedelta(days=1)
    end = dt.datetime(d2.year, d2.month, d2.day, 0, tzinfo=UTC) + dt.timedelta(days=1)
    return 3 if start <= moment < end else 2


def to_local(moment: dt.datetime) -> dt.datetime:
    return moment + dt.timedelta(hours=cairo_offset(moment))


def fmt_local(moment: dt.datetime) -> str:
    loc = to_local(moment)
    return f"{loc:%H:%M}"


def fmt_local_day(moment: dt.datetime) -> str:
    loc = to_local(moment)
    return f"{loc.day} {AR_MONTHS[loc.month - 1]} {loc:%H:%M}"


def stamp_now() -> str:
    now = dt.datetime.now(UTC)
    loc = to_local(now)
    return f"{loc.day} {AR_MONTHS[loc.month - 1]} {loc.year}، {loc:%H:%M} القاهرة"


def resolve_ddhhmm(dd: int, hh: int, mm: int, ref: dt.datetime) -> dt.datetime:
    """A day-of-month + time in Z, anchored to the month of `ref`."""
    for shift in (-1, 0, 1):
        year, month = ref.year, ref.month + shift
        while month < 1:
            month += 12
            year -= 1
        while month > 12:
            month -= 12
            year += 1
        try:
            cand = dt.datetime(year, month, dd, hh, mm, tzinfo=UTC)
        except ValueError:
            continue
        if abs((cand - ref).total_seconds()) < 20 * 86400:
            return cand
    return ref


# ------------------------------------------------------------------- fetching
def _get(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def fetch_noaa(kind: str, ids: list[str]) -> dict:
    """kind = 'metar' | 'taf'. Returns {icao: {'raw': str, 'time': datetime}}."""
    url = f"https://aviationweather.gov/api/data/{kind}?ids={','.join(ids)}&format=json"
    if kind == "metar":
        url += "&hours=3"
    raw = _get(url)
    out: dict[str, dict] = {}
    for rec in json.loads(raw):
        icao = rec.get("icaoId")
        if icao not in ids:
            continue
        body = rec.get("rawOb") if kind == "metar" else rec.get("rawTAF")
        tstr = rec.get("reportTime") if kind == "metar" else rec.get("issueTime")
        if not body:
            continue
        try:
            when = dt.datetime.fromisoformat(tstr.replace("Z", "+00:00")) if tstr else None
        except ValueError:
            when = None
        prev = out.get(icao)
        if prev and prev["time"] and when and prev["time"] >= when:
            continue
        out[icao] = {"raw": " ".join(body.split()), "time": when}
    return out


def fetch_secondary(kind: str, icao: str) -> str | None:
    """Second, independent delivery path: NOAA's plain-text station files.

    Different host and pipeline from the JSON API, same authority. Returns the
    raw report text, or None when the file is unreachable.
    """
    path = "observations/metar" if kind == "metar" else "forecasts/taf"
    try:
        text = _get(f"https://tgftp.nws.noaa.gov/data/{path}/stations/{icao}.TXT", timeout=20)
    except Exception:
        return None
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    body = " ".join(lines[1:])
    body = " ".join(body.split())
    return body


# -------------------------------------------------------------------- decoding
def _wind(tok: str) -> tuple[str, str] | None:
    m = re.fullmatch(r"(\d{3}|VRB)(\d{2,3})(G(\d{2,3}))?(KT|MPS)", tok)
    if not m:
        return None
    unit = "kt" if m.group(5) == "KT" else "m/s"
    unit_ar = "عقدة" if unit == "kt" else "م/ث"
    speed = int(m.group(2))
    gust = int(m.group(4)) if m.group(4) else None
    if m.group(1) == "VRB":
        en = f"wind variable at {speed} {unit}"
        ar = f"ريح متغيرة الاتجاه بسرعة {speed} {unit_ar}"
    else:
        d = int(m.group(1))
        en = f"wind {d:03d}° at {speed} {unit}"
        ar = f"ريح من {d:03d}° بسرعة {speed} {unit_ar}"
    if gust:
        en += f", gusting {gust} {unit}"
        ar += f"، بهبات {gust} {unit_ar}"
    return en, ar


def _vis(tok: str) -> tuple[str, str] | None:
    if tok == "CAVOK":
        return ("CAVOK: 10 km or more, no cloud below 5,000 ft, no significant weather",
                "CAVOK: رؤية 10 كم أو أكتر، مفيش سحب تحت 5000 قدم، ومفيش طقس مهم")
    if tok == "9999":
        return ("visibility 10 km or more", "الرؤية 10 كم أو أكتر")
    if re.fullmatch(r"\d{4}", tok):
        v = int(tok)
        if v == 0:
            return ("visibility below 50 m", "الرؤية أقل من 50 متر")
        return (f"visibility {v:,} m", f"الرؤية {v:,} متر")
    return None


def _weather(tok: str) -> tuple[str, str] | None:
    m = re.fullmatch(r"(-|\+|VC)?((?:[A-Z]{2})+)", tok)
    if not m:
        return None
    body = m.group(2)
    codes = [body[i:i + 2] for i in range(0, len(body), 2)]
    if not any(c in WX_WORDS for c in codes):
        return None
    en_parts, ar_parts = [], []
    for c in codes:
        if c in WX_WORDS:
            en_parts.append(WX_WORDS[c][0])
            ar_parts.append(WX_WORDS[c][1])
    if not en_parts:
        return None
    en = " and ".join(en_parts)
    ar = " و".join(ar_parts)
    pre = m.group(1)
    if pre == "-":
        en, ar = "light " + en, ar + " خفيف"
    elif pre == "+":
        en, ar = "heavy " + en, ar + " كثيف"
    elif pre == "VC":
        en, ar = en + " in the vicinity", ar + " في المحيط القريب"
    return en, ar


def _cloud(tok: str) -> tuple[str, str] | None:
    m = re.fullmatch(r"(FEW|SCT|BKN|OVC)(\d{3})(CB|TCU)?", tok)
    if not m:
        return None
    en_c, ar_c = CLOUD_WORDS[m.group(1)]
    h = int(m.group(2)) * 100
    extra_en = " cumulonimbus" if m.group(3) == "CB" else (" towering cumulus" if m.group(3) == "TCU" else "")
    extra_ar = " من نوع CB" if m.group(3) == "CB" else (" من نوع TCU" if m.group(3) == "TCU" else "")
    return (f"{en_c} cloud at {h:,} ft{extra_en}", f"سحب {ar_c} على {h:,} قدم{extra_ar}")


def decode_metar(raw: str, ref: dt.datetime) -> dict:
    toks = raw.replace("=", "").split()
    if toks and toks[0] == "METAR":
        toks = toks[1:]
    if not toks:
        return {}
    icao = toks[0]
    out = {"icao": icao, "obs": None, "en": [], "ar": [], "wind": None, "vis": None,
           "clouds": [], "temp": None, "dew": None, "qnh": None, "trend": None}
    i = 1
    if i < len(toks) and re.fullmatch(r"\d{6}Z", toks[i]):
        t = toks[i]
        out["obs"] = resolve_ddhhmm(int(t[0:2]), int(t[2:4]), int(t[4:6]), ref)
        i += 1
    while i < len(toks):
        tok = toks[i]
        w = _wind(tok)
        if w:
            out["en"].append(w[0]); out["ar"].append(w[1]); out["wind"] = tok
            out["wind_en"], out["wind_ar"] = w
            i += 1; continue
        v = _vis(tok)
        if v:
            out["en"].append(v[0]); out["ar"].append(v[1]); out["vis"] = tok; i += 1; continue
        c = _cloud(tok)
        if c:
            out["en"].append(c[0]); out["ar"].append(c[1]); out["clouds"].append(tok); i += 1; continue
        if tok in ("NSC", "NCD", "SKC", "CLR"):
            out["en"].append("no significant cloud")
            out["ar"].append("مفيش سحب مهمة")
            i += 1; continue
        m = re.fullmatch(r"(M?\d{2})/(M?\d{2})", tok)
        if m:
            temp = int(m.group(1).replace("M", "-"))
            dew = int(m.group(2).replace("M", "-"))
            out["temp"], out["dew"] = temp, dew
            out["en"].append(f"temperature {temp}°C, dew point {dew}°C")
            out["ar"].append(f"درجة الحرارة {temp}°، نقطة الندى {dew}°")
            i += 1; continue
        m = re.fullmatch(r"Q(\d{3,4})", tok)
        if m:
            out["qnh"] = int(m.group(1))
            out["en"].append(f"QNH {out['qnh']} hPa")
            out["ar"].append(f"الضغط {out['qnh']} هيكتوباسكال")
            i += 1; continue
        if tok in TREND_AR:
            out["trend"] = tok
            out["en"].append(TREND_AR[tok][0]); out["ar"].append(TREND_AR[tok][1])
            i += 1; continue
        wx = _weather(tok)
        if wx:
            out["en"].append(wx[0]); out["ar"].append(wx[1]); i += 1; continue
        i += 1
    return out


def _span(dd1: int, hh1: int, dd2: int, hh2: int, ref: dt.datetime) -> tuple[str, str]:
    a = resolve_ddhhmm(dd1, hh1, 0, ref)
    b = resolve_ddhhmm(dd2, hh2, 0, ref)
    if b <= a:
        b += dt.timedelta(days=1)
    en = f"{a:%d} {EN_MONTHS[a.month-1]} {fmt_local(a)} to {b:%d} {EN_MONTHS[b.month-1]} {fmt_local(b)} local"
    ar = f"من {a.day} {AR_MONTHS[a.month-1]} الساعة {fmt_local(a)} لـ{b.day} {AR_MONTHS[b.month-1]} الساعة {fmt_local(b)} بالتوقيت المحلي"
    return en, ar


def decode_taf(raw: str, ref: dt.datetime) -> dict:
    toks = raw.replace("=", "").split()
    if toks and toks[0] == "TAF":
        toks = toks[1:]
    if toks and toks[0] in ("AMD", "COR"):
        toks = toks[1:]
    if not toks:
        return {}
    icao = toks[0]
    out = {"icao": icao, "issued": None, "valid_en": "", "valid_ar": "",
           "groups": [], "base_en": [], "base_ar": []}
    i = 1
    if i < len(toks) and re.fullmatch(r"\d{6}Z", toks[i]):
        t = toks[i]
        out["issued"] = resolve_ddhhmm(int(t[0:2]), int(t[2:4]), int(t[4:6]), ref)
        i += 1
    if i < len(toks) and re.fullmatch(r"\d{4}/\d{4}", toks[i]):
        a, b = toks[i].split("/")
        out["valid_en"], out["valid_ar"] = _span(int(a[:2]), int(a[2:]), int(b[:2]), int(b[2:]), ref)
        out["valid_from"] = resolve_ddhhmm(int(a[:2]), int(a[2:]), 0, ref)
        out["valid_to"] = resolve_ddhhmm(int(b[:2]), int(b[2:]), 0, ref)
        if out["valid_to"] <= out["valid_from"]:
            out["valid_to"] += dt.timedelta(days=1)
        i += 1
    out["groups"] = [{"label": "base", "en": [], "ar": []}]
    current = 0
    while i < len(toks):
        tok = toks[i]
        m = re.fullmatch(r"(PROB\d{2})?", tok)
        if tok in ("TEMPO", "BECMG") or re.fullmatch(r"PROB\d{2}", tok):
            label = tok
            i += 1
            if i < len(toks) and toks[i] in ("TEMPO", "BECMG"):
                label += " " + toks[i]
                i += 1
            span = None
            if i < len(toks) and re.fullmatch(r"\d{4}/\d{4}", toks[i]):
                a, b = toks[i].split("/")
                span = _span(int(a[:2]), int(a[2:]), int(b[:2]), int(b[2:]), ref)
                i += 1
            g = {"label": label, "span_en": span[0] if span else "", "span_ar": span[1] if span else "",
                 "en": [], "ar": []}
            out["groups"].append(g)
            current = len(out["groups"]) - 1
            continue
        if tok.startswith("FM") and re.fullmatch(r"FM\d{6}", tok):
            t = tok[2:]
            when = resolve_ddhhmm(int(t[0:2]), int(t[2:4]), int(t[4:6]), ref)
            g = {"label": "FM", "span_en": f"from {fmt_local(when)} local on {when.day} {AR_MONTHS[when.month-1]}",
                 "span_ar": f"من {fmt_local(when)} يوم {when.day} {AR_MONTHS[when.month-1]} بالتوقيت المحلي",
                 "en": [], "ar": []}
            out["groups"].append(g)
            current = len(out["groups"]) - 1
            i += 1
            continue
        w = _wind(tok)
        if w:
            out["groups"][current]["en"].append(w[0]); out["groups"][current]["ar"].append(w[1]); i += 1; continue
        v = _vis(tok)
        if v:
            out["groups"][current]["en"].append(v[0]); out["groups"][current]["ar"].append(v[1]); i += 1; continue
        c = _cloud(tok)
        if c:
            out["groups"][current]["en"].append(c[0]); out["groups"][current]["ar"].append(c[1]); i += 1; continue
        if tok in ("NSC", "NCD", "SKC"):
            out["groups"][current]["en"].append("no significant cloud")
            out["groups"][current]["ar"].append("مفيش سحب مهمة")
            i += 1; continue
        wx = _weather(tok)
        if wx:
            out["groups"][current]["en"].append(wx[0]); out["groups"][current]["ar"].append(wx[1]); i += 1; continue
        i += 1
    return out


# ------------------------------------------------------------ issuance timing
TAF_ISSUE_HOURS_Z = (5, 11, 17, 23)   # observed HECA TAF headers: 0500Z 1100Z 1700Z 2300Z


def latest_expected_issue(now: dt.datetime) -> dt.datetime:
    cands = []
    for day_shift in (-1, 0):
        base = (now + dt.timedelta(days=day_shift)).replace(minute=0, second=0, microsecond=0)
        for h in TAF_ISSUE_HOURS_Z:
            cands.append(base.replace(hour=h))
    past = [c for c in cands if c <= now]
    return max(past)


def next_expected_issue(now: dt.datetime) -> dt.datetime:
    cands = []
    for day_shift in (0, 1):
        base = (now + dt.timedelta(days=day_shift)).replace(minute=0, second=0, microsecond=0)
        for h in TAF_ISSUE_HOURS_Z:
            cands.append(base.replace(hour=h))
    future = [c for c in cands if c > now]
    return min(future)


def gather() -> dict:
    now = dt.datetime.now(UTC)
    ids = [s[0] for s in STATIONS]
    metars = fetch_noaa("metar", ids)
    tafs = fetch_noaa("taf", ids)
    out = {"fetched_at": now, "metars": {}, "tafs": {}, "checks": {}}
    for icao in ids:
        m = metars.get(icao)
        t = tafs.get(icao)
        out["metars"][icao] = m
        out["tafs"][icao] = t
        # cross-check against the second feed; a disagreement is shown, never hidden
        cross = fetch_secondary("metar", icao)
        agree = None
        if cross and m:
            norm = lambda s: re.sub(r"\s+", " ", re.sub(r"^(METAR|TAF)\s+", "", s.replace("=", "").strip()))
            agree = norm(cross) == norm(m["raw"])
        cross_taf = fetch_secondary("taf", icao)
        taf_agree = None
        if cross_taf and t:
            norm = lambda s: re.sub(r"\s+", " ", re.sub(r"^(METAR|TAF)\s+", "", s.replace("=", "").strip()))
            same_issue = norm(cross_taf).split()[2:3] == norm(t["raw"]).split()[2:3]
            taf_agree = norm(cross_taf) == norm(t["raw"]) if same_issue else None
        out["checks"][icao] = {"cross": cross, "agree": agree,
                               "cross_taf": cross_taf, "taf_agree": taf_agree}
    return out
