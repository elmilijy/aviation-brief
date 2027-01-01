#!/usr/bin/env python3
"""Deterministic news collector: feeds and public APIs only. No model, no key.

Returns items {section, source, title, date, url}. Every field comes straight
from the feed; nothing is summarised or paraphrased here.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import urllib.parse
import urllib.request

NOISE = re.compile(
    r"vacanc|recruit|procure|tender|job advert|career|internship|traineeship|"
    r"call for expression|expression of interest|consultancy|awarded contract|"
    r"\bwe are hiring\b|\bjob opportunity\b|\bjob title\b|\bstaff\b",
    re.I)

# Google News matches loosely: keep only titles that are actually about aviation.
AVIATION_WORDS = re.compile(
    r"crj|bombardier|embraer|\batr\b|regional jet|regional airline|aircraft|airplane|airline|"
    r"airliner|\bjet\b|flight|airport|runway|aviation|faa|easa|icao|cockpit|airworthiness|"
    r"fuselage|turboprop|widebody|narrowbody", re.I)

# Photo galleries, flight-tracker pages and stock quotes are not news.
JUNK = re.compile(r"flightradar24|flyteam|planespotters|jetphotos|airfleets|market cap|"
                  r"stock (price|quote)|\bstock\b|shares (rise|fall|jump|slide)|earnings call|"
                  r"livery|airplane art|photo (gallery|credit)|page \d+/\d+|"
                  r"father christmas|\bsanta\b", re.I)

# Arabic-language noise, for the Egyptian sources: vacancies, tenders, greetings.
NOISE_AR = re.compile(r"وظائف|توظيف|مطلوب للعمل|الوظائف|مناقصة|مزايدة|توريد|تهنئة|تعازي", re.I)

# Aviation بالعربي covers the Gulf too; the brief only carries what touches Egypt.
EGYPT_WORDS = re.compile(r"مصر|القاهرة|المصري|شرم الشيخ|الغردقة|الأقصر|أسوان|الإسكندرية|"
                         r"برج العرب|العلمين|الطيران المدني|ميناء القاهرة|ECAA")

UA = {"User-Agent": "Mozilla/5.0 (compatible; aviation-brief/1.0; +github pages)"}
# AvHerald serves the article list only to a browser-looking agent.
BROWSER_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0 Safari/537.36",
              "Accept": "text/html,application/xhtml+xml"}


def _get(url: str, timeout: int = 25, headers: dict | None = None) -> str:
    req = urllib.request.Request(url, headers=headers or UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _text(s: str) -> str:
    """Strip tags and decode entities, twice: feeds double-encode &amp;amp;."""
    t = re.sub(r"<[^>]+>", " ", s or "")
    for _ in range(2):
        t = html.unescape(t)
    return " ".join(t.replace("\xa0", " ").split())


def _feed(url: str, section: str, source: str, limit: int = 8) -> list[dict]:
    """RSS 2.0 or Atom, whichever the URL serves."""
    out: list[dict] = []
    try:
        xml = _get(url)
    except Exception:
        return out
    blocks = re.findall(r"<item[^>]*>(.*?)</item>", xml, re.S) or re.findall(r"<entry[^>]*>(.*?)</entry>", xml, re.S)
    for b in blocks[:limit]:
        t = re.search(r"<title[^>]*>(.*?)</title>", b, re.S)
        l = re.search(r"<link[^>]*href=\"([^\"]+)\"", b) or re.search(r"<link>(.*?)</link>", b, re.S)
        d = re.search(r"<pubDate>(.*?)</pubDate>", b, re.S) or re.search(r"<updated>(.*?)</updated>", b, re.S) \
            or re.search(r"<dc:date>(.*?)</dc:date>", b, re.S)
        desc = re.search(r"<description>(.*?)</description>", b, re.S) or re.search(r"<summary[^>]*>(.*?)</summary>", b, re.S)
        if not (t and l):
            continue
        out.append({
            "section": section,
            "source": source,
            "title": _text(t.group(1)),
            "url": l.group(1).strip(),
            "date": _text(d.group(1)) if d else "",
            "snippet": _text(desc.group(1))[:400] if desc else "",
        })
    return out


def easa_news() -> list[dict]:
    return _feed("https://www.easa.europa.eu/en/newsroom-and-events/news/rss.xml", "easa", "EASA")


def easa_ad() -> list[dict]:
    out = []
    try:
        home = _get("https://ad.easa.europa.eu/")
    except Exception:
        return out
    seen = []
    for href in re.findall(r'href="(https://ad\.easa\.europa\.eu/ad/[^"]+)"', home):
        if href in seen:
            continue
        seen.append(href)
    for url in seen[:6]:
        try:
            page = _get(url)
        except Exception:
            continue
        m = re.search(r"<h2[^>]*>(.*?)</h2>", page, re.S)
        if not m:
            continue
        out.append({"section": "easa", "source": "EASA AD", "title": _text(m.group(1)),
                    "url": url, "date": ""})
    return out


def faa_fr() -> list[dict]:
    out = []
    for term in ("airworthiness directive", "CRJ"):
        q = urllib.parse.urlencode([("conditions[term]", term), ("order", "newest"), ("per_page", "6"),
                                    ("fields[]", "title"), ("fields[]", "publication_date"),
                                    ("fields[]", "html_url"),
                                    ("fields[]", "abstract")])
        try:
            data = json.loads(_get(f"https://www.federalregister.gov/api/v1/documents.json?{q}"))
        except Exception:
            continue
        for r in data.get("results", []):
            title = r.get("title", "")
            if not re.search(r"airworthiness|aircraft|airplane|helicopter|engine|rotorcraft|CRJ|turbofan|propeller", title, re.I):
                continue
            out.append({"section": "faa", "source": "FAA · Federal Register", "title": title,
                        "url": r.get("html_url", ""), "date": r.get("publication_date", ""),
                        "snippet": _text(r.get("abstract") or "")[:400]})
    return out


def ecaa() -> list[dict]:
    out = []
    try:
        page = _get("https://www.civilaviation.gov.eg/ECAA/Legisation")
    except Exception:
        return out
    for href in re.findall(r'href="(/ECAA_GenDownloadRes\?[^"]+)"', page):
        href = html.unescape(href)
        if "en_" not in href:
            continue
        m = re.search(r"fileName=([^&]+)", href)
        d = re.search(r"(20\d{6})_", href)
        if not m:
            continue
        out.append({
            "section": "egypt",
            "source": "ECAA Egypt",
            "title": urllib.parse.unquote_plus(m.group(1)).replace("_", " · "),
            "url": "https://www.civilaviation.gov.eg" + href,
            "date": f"{d.group(1)[:4]}-{d.group(1)[4:6]}-{d.group(1)[6:8]}" if d else "",
        })
    return out[:8]


MONTHS = {m: i + 1 for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"])}


def moca_news(limit: int = 5) -> list[dict]:
    """The Ministry of Civil Aviation's own news page: the Arabic statements themselves.

    The listing truncates headlines, so the full title is read from the link's own
    title= parameter, and the date from the card just above it.
    """
    rows = []
    try:
        page = _get("https://www.civilaviation.gov.eg/Media")
    except Exception:
        return []
    seen = set()
    for m in re.finditer(r'href="/Media/NewsDetails\?NewsID=(\d+)(?:&amp;title=([^"]+))?"', page):
        nid, enc = m.group(1), m.group(2)
        if nid in seen:
            continue
        seen.add(nid)
        before = page[max(0, m.start() - 1500):m.start()]
        d = re.findall(r"(\d{4}-\d{2}-\d{2})", before)
        title = " ".join(urllib.parse.unquote_plus(enc or "").split())
        if len(title) < 15:
            heads = re.findall(r"<h5[^>]*>(.*?)</h5>", before, re.S)
            title = _text(heads[-1]) if heads else ""
        if len(title) < 15 or NOISE_AR.search(title):
            continue
        rows.append((d[-1] if d else "", int(nid), {
            "section": "egypt", "source": "وزارة الطيران المدني", "title": title,
            "url": "https://www.civilaviation.gov.eg/Media/NewsDetails?NewsID=" + nid,
            "date": d[-1] if d else "", "snippet": ""}))
    rows.sort(key=lambda r: (r[0], r[1]), reverse=True)
    return [r[2] for r in rows[:limit]]


def arb_aviation(limit: int = 4) -> list[dict]:
    """Aviation بالعربي: an Arabic trade site that writes up Egypt and the Gulf."""
    out = []
    for it in _feed("https://arbaviation.com/feed", "egypt", "Aviation بالعربي", limit=12):
        if NOISE_AR.search(it["title"]):
            continue
        if not EGYPT_WORDS.search(it["title"] + " " + (it.get("snippet") or "")):
            continue
        out.append(it)
    return out[:limit]


# Items asked for by hand, checked against the statement they come from, not the
# post that pointed at them. Each one drops itself after `until`, and `dedupe`
# removes a feed copy of the same story so the page never shows it twice.
CURATED = [
    {
        "section": "egypt", "source": "الوقائع المصرية · قرار 1040/2026",
        "title": "مقابل خدمة الراكب المغادر بمطار القاهرة: 30 دولاراً من 1 يناير 2027 حتى 2029، و35 دولاراً من 2030",
        "url": "https://www.masrawy.com/news/news_egypt/details/2026/12/22/3097858/",
        "date": "2026-12-22", "until": "2027-01-05",
        "dedupe": r"مقابل خدمة الراكب|الراكب المغادر|1040",
        "snippet": "قرار وزارة الطيران المدني رقم 1040 لسنة 2026، الصادر في 31 أغسطس 2026 والمنشور في الوقائع المصرية العدد 285 تابع (أ) بتاريخ 21 ديسمبر 2026: 30 دولاراً عن كل راكب مغادر من ميناء القاهرة الجوي على الرحلات المنتظمة والشارتر من 1 يناير 2027 حتى 31 ديسمبر 2029، ثم 35 دولاراً من 1 يناير 2030. بيان الوزارة: المبلغ داخل سعر التذكرة ومش بيتحصل في المطار، وهو زيادة 5 دولارات على 25 دولاراً مطبقة من 2014، والتنسيق مع شركات الطيران وIATA تم من أغسطس.",
    },
    {
        "section": "egypt", "source": "مصر للطيران · بيان إعلامي",
        "title": "مصر للطيران: بلاغ كاذب بعبوة ناسفة على رحلة A350-900 المتجهة لنيويورك، وهبطت بسلام بـ245 راكباً",
        "url": "https://www.youm7.com/story/2026/12/30/7674868",
        "date": "2026-12-30", "until": "2027-01-05",
        "dedupe": r"بلاغ كاذب|عبوة ناسفة|bomb threat",
        "snippet": "بيان مصر للطيران: ورد بلاغ كاذب للسلطات الأمريكية بمطار كينيدي بوجود عبوة ناسفة على متن طائرتها من طراز A350-900 المتجهة إلى نيويورك وعلى متنها 245 راكباً. الطائرة وصلت بسلام لوجهتها ونزل كل الركاب طبيعياً وفق الإجراءات، والسلطات الأمريكية طبقت بروتوكولات الطوارئ والتفتيش من غير أي تأثير على الركاب.",
    },
]


def curated() -> list[dict]:
    today = dt.datetime.now(dt.timezone.utc).date().isoformat()
    return [{k: v for k, v in it.items() if k not in ("until", "dedupe")}
            for it in CURATED if today <= it.get("until", today)]


def _avh_date(title: str):
    """AvHerald puts the event date in the headline: 'on Dec 27th 2026'."""
    m = re.search(r"on\s+([A-Z][a-z]{2})[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\s+(20\d{2})", title)
    if not m or m.group(1) not in MONTHS:
        return None
    return dt.date(int(m.group(3)), MONTHS[m.group(1)], int(m.group(2)))


def avherald() -> list[dict]:
    """The Aviation Herald has no usable feed: scrape its front page and the articles.

    The front page only serves the article list to a browser-looking agent, and it
    blocks known proxies, so this is a direct fetch with a browser UA.
    """
    out: list[dict] = []
    try:
        page = _get("https://avherald.com/", headers=BROWSER_UA)
    except Exception:
        return out
    seen = set()
    for href, inner in re.findall(r'href="(?:https?://avherald\.com)?(/h\?article=[0-9a-f]+[^"]*)"[^>]*>(.*?)</a>', page, re.S):
        title = _text(inner)
        if len(title) < 25 or href in seen:
            continue
        if re.search(r"lawsuit|explanation of this|subscribe|advertis", title, re.I):
            continue
        seen.add(href)
        url = "https://avherald.com" + href
        snippet = ""
        try:
            art = _get(url, headers=BROWSER_UA, timeout=20)
            art = re.sub(r"<script.*?</script>", " ", art, flags=re.S | re.I)
            art = re.sub(r"<style.*?</style>", " ", art, flags=re.S | re.I)
            text = _text(art)
            # the story sits after the headline repeated inside the article
            key = title[:40]
            i = text.find(key)
            body = text[i + len(key):] if i >= 0 else text
            for junk in ("List by:", "Filter:", "didna", "The Aviation Herald has", "subscribe"):
                j = body.find(junk)
                if 0 <= j < 400:
                    body = body[j + len(junk):]
            body = re.sub(r"didna\.[^;]*;", " ", body)
            m2 = re.search(r"(?:Incident|News|Crash|Accident):\s*", body)
            if m2:
                body = body[m2.end():]
            body = body.replace(title, " ", 1)
            body = re.sub(r"^\s*By [^,]+,\s*created[^Z]*Z(,\s*last updated[^Z]*Z)?", " ", body)
            snippet = " ".join(body.split())[:1200]
        except Exception:
            pass
        out.append({"section": "accidents", "source": "The Aviation Herald",
                    "title": title, "url": url, "date": "", "snippet": snippet})
        if len(out) >= 12:
            break
    # The front page is not in date order: keep the newest events, not the first six links.
    out.sort(key=lambda it: (_avh_date(it["title"]) or dt.date(1970, 1, 1)), reverse=True)
    return out[:6]


def google_news(query: str, section: str, source: str, limit: int = 3, must=None) -> list[dict]:
    """Google News RSS: a route to outlets that have no feed of their own.

    Google ranks by relevance, not by date, and matches loosely, so take the whole
    result set, drop anything that is not about aviation, then keep the newest.
    """
    import email.utils
    q = urllib.parse.urlencode({"q": query, "hl": "en-US", "gl": "US", "ceid": "US:en"})
    items = _feed("https://news.google.com/rss/search?" + q, section, source, limit=40)
    keep = [i for i in items
            if AVIATION_WORDS.search(i.get("title", ""))
            and not JUNK.search(i.get("title", ""))
            and (must is None or must.search(i.get("title", "")))]
    def when(it):
        try:
            return email.utils.parsedate_to_datetime(it.get("date", ""))
        except Exception:
            return dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
    keep.sort(key=when, reverse=True)
    return keep[:limit]


def boeing() -> list[dict]:
    return google_news("Boeing aircraft when:7d", "boeing", "Boeing · news")


def airbus() -> list[dict]:
    return google_news("Airbus aircraft when:7d", "airbus", "Airbus · news")


def icao() -> list[dict]:
    return google_news("ICAO standards safety when:14d", "icao", "ICAO · news",
                       must=re.compile(r"\bICAO\b|International Civil Aviation Organization", re.I))


def caa_uk() -> list[dict]:
    return google_news('"Civil Aviation Authority" (safety OR airworthiness OR regulation OR drone) UK when:21d',
                       "caa", "CAA UK · news")


def crj() -> list[dict]:
    return google_news("CRJ 900 OR CRJ900 when:14d", "regional", "CRJ · news")


def collect(verbose: bool = False):
    """Return (items, dropped) where dropped counts the notices filtered out."""
    hand = curated()
    raw: list[dict] = list(hand)
    for fn in (moca_news, arb_aviation, easa_news, easa_ad, faa_fr, ecaa, avherald,
               boeing, airbus, icao, caa_uk, crj):
        try:
            raw.extend(fn())
        except Exception:
            continue
    keep_urls = {it["url"] for it in hand}
    dupes = [re.compile(it["dedupe"], re.I) for it in CURATED
             if it.get("dedupe") and any(h["url"] == it["url"] for h in hand)]
    seen, out, dropped = set(), [], {}
    for it in raw:
        if not it.get("url") or it["url"] in seen or not it.get("title"):
            continue
        if it["url"] not in keep_urls and any(d.search(it["title"]) for d in dupes):
            dropped[it["source"]] = dropped.get(it["source"], 0) + 1
            continue
        if NOISE.search(it["title"]):
            dropped[it["source"]] = dropped.get(it["source"], 0) + 1
            continue
        seen.add(it["url"])
        out.append(it)
    if verbose:
        print("dropped:", dropped)
    return out, dropped


if __name__ == "__main__":
    got = collect()
    from collections import Counter
    print(Counter(i["source"] for i in got))
    print(len(got), "items")
