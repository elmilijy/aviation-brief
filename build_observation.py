#!/usr/bin/env python3
"""Build observation.html from live METAR/TAF. No model, no API key.

Run: python3 scripts/build_observation.py [--out observation.html]

Every sentence on the page comes from a token in the raw report through the
decoder in scripts/wx.py, so the page cannot invent weather.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import wx  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent
TEMPLATE = ROOT / "template_observation.html"

GLOSSARY = [
    ("METAR", "Meteorological Aerodrome Report", "تقرير الطقس المرصود في المطار، بيتنشر كل نص ساعة."),
    ("TAF", "Terminal Aerodrome Forecast", "توقع الطقس للمطار، بيصدر كل 6 ساعات وبيغطي 24-30 ساعة."),
    ("CAVOK", "Ceiling And Visibility OK", "رؤية 10 كم أو أكتر، مفيش سحب تحت 5000 قدم، ومفيش طقس مهم."),
    ("TEMPO", "Temporary", "تغيير مؤقت في التوقع، مش دائم."),
    ("BECMG", "Becoming", "تغيير دائم بيبدأ في النافذة المكتوبة ويثبت بعدها."),
    ("FM", "From", "بداية فترة جديدة في التوقع بوقت محدد، وكل اللي بعدها بيلغي اللي قبله."),
    ("PROB30 / PROB40", "Probability 30% / 40%", "احتمال حدوث التغيير اللي بعده، مش تأكيد."),
    ("KT", "Knots", "عقدة، وحدة سرعة الريح، والعقدة = ميل بحري في الساعة."),
    ("G (in G26KT)", "Gust", "هبة، أقصى سرعة لحظية للريح فوق المتوسط."),
    ("QNH", "Altimeter setting (Q)", "الضغط الجوي المصحح لمستوى البحر، وبيه بيتظبط الaltimeter."),
    ("NSC", "No Significant Cloud", "مفيش سحب مؤثرة على الطيران."),
    ("SA", "Sand", "رمال متشالة في الهوا، وبتنزل الرؤية بسرعة مع الهبات."),
    ("HZ", "Haze", "عوالق وشبورة جافة، بتحتاج فلتر رؤية أوضح."),
    ("VRB", "Variable", "اتجاه الريح متغير ومفيش اتجاه ثابت."),
]


def esc(s: str) -> str:
    return html.escape(s, quote=False)


def ltr(s: str) -> str:
    return f'<span class="ltr">{esc(s)}</span>'


def iso(ts: dt.datetime | None) -> str:
    return ts.strftime("%Y-%m-%dT%H:%M:%SZ") if ts else ""


def zulu(ts: dt.datetime | None) -> str:
    return f"{ts:%d %b %H:%MZ}" if ts else "—"


def clock_local(ts: dt.datetime | None) -> str:
    return wx.fmt_local(ts) if ts else "—"


def short_span_ar(g: dict) -> str:
    """Arabic change-window without the repeated local-time tail."""
    return (g.get("span_ar", "")
            .replace("بالتوقيت المحلي", "")
            .replace(" الساعة", "")
            .strip(" ،"))


def hazard_of(group: dict) -> tuple[str, str] | None:
    """Return (en, ar) hazard words from a decoded TAF group, if any."""
    joined = " ".join(group["en"])
    ar_joined = " ".join(group["ar"])
    for key, (en_w, ar_w) in wx.WX_WORDS.items():
        if en_w in joined:
            return en_w, ar_w
    if "thunderstorm" in joined:
        return "thunderstorm", "عاصفة رعدية"
    return None


def vis_of(group: dict) -> int | None:
    for token in group["en"]:
        m = re.search(r"visibility ([\d,]+) m", token)
        if m:
            return int(m.group(1).replace(",", ""))
    if any("CAVOK" in t or "10 km or more" in t for t in group["en"]):
        return 9999
    return None


def gust_of(group: dict) -> int | None:
    for token in group["en"]:
        m = re.search(r"gusting (\d+)", token)
        if m:
            return int(m.group(1))
    return None


def headline(icao: str, met: dict, taf: dict) -> tuple[str, str]:
    name = wx.STATION_NAME.get(icao, icao)
    name_en = dict((s[0], s[2]) for s in wx.STATIONS).get(icao, icao)
    # a hazard carried by the forecast wins over the current snapshot
    for g in taf.get("groups", [])[1:]:
        hz = hazard_of(g)
        if hz and g.get("span_en"):
            gst = gust_of(g)
            gust_en = f" and {gst} kt gusts" if gst else ""
            gust_ar = f" وهبات {gst} عقد" if gst else ""
            span = g["span_en"].split(" local")[0]
            span_ar = short_span_ar(g)
            return (f"{name_en}: {hz[0]}{gust_en} in the forecast, {span}",
                    f"{wx.STATION_NAME.get(icao, icao)}: {hz[1]}{gust_ar} في التوقع، {span_ar}")
    vis = None
    for token in met.get("en", []):
        m = re.search(r"visibility ([\d,]+) m", token)
        if m:
            vis = int(m.group(1).replace(",", ""))
    if vis is not None and vis < 8000:
        return (f"{name_en}: {vis:,} m visibility now",
                f"{wx.STATION_NAME.get(icao, icao)}: الرؤية {vis:,} متر دلوقتي")
    if any("CAVOK" in t for t in met.get("en", [])):
        return f"{name_en}: CAVOK now", f"{wx.STATION_NAME.get(icao, icao)}: CAVOK دلوقتي"
    return f"{name_en}: current observation", f"{wx.STATION_NAME.get(icao, icao)}: الرصد الحالي"


def takeaway(icao: str, met: dict, taf: dict) -> tuple[str, str]:
    max_gust = 0
    worst_vis = 9999
    hazard = None
    for g in taf.get("groups", []):
        gst = gust_of(g)
        if gst:
            max_gust = max(max_gust, gst)
        v = vis_of(g)
        if v is not None:
            worst_vis = min(worst_vis, v)
        hz = hazard_of(g)
        if hz:
            hazard = hz
    bits_en, bits_ar = [], []
    if hazard and hazard[0] in ("sand", "widespread dust", "duststorm", "sandstorm"):
        bits_en.append("dust in the forecast is a visibility and engine-intake problem, not just a view")
        bits_ar.append("الغبار في التوقع مش مشكلة منظر بس: بيأثر على الرؤية وعلى سحب الهوا للمحرك")
    if max_gust >= 20:
        bits_en.append(f"a {max_gust} kt gust is a crosswind question at every runway in the forecast")
        bits_ar.append(f"هبة {max_gust} عقد معناها سؤال crosswind على كل مدرج في التوقع")
    if worst_vis <= 3000:
        bits_en.append(f"visibility down to {worst_vis:,} m puts the approach on instruments")
        bits_ar.append(f"الرؤية لـ{worst_vis:,} متر بتنزّل الاقتراب على الأجهزة")
    if hazard and hazard[0] == "thunderstorm":
        bits_en.append("a thunderstorm in the TAF means cells on the route, not only over the field")
        bits_ar.append("عاصفة رعدية في التوقع معناها خلايا على المسار، مش على المطار بس")
    if not bits_en:
        bits_en.append("nothing significant in this forecast: standard briefing and a look at the actual observation is enough")
        bits_ar.append("مفيش حاجة مهمة في التوقع: إحاطة عادية ونظرة على الرصد الفعلي كفاية")
    return ("<b>Takeaway:</b> " + "; ".join(bits_en) + ".", "<b>الخلاصة:</b> " + "؛ ".join(bits_ar) + ".")


def station_article(icao: str, met: dict, taf: dict, fetched: dt.datetime, check: dict, badge: bool) -> str:
    name_en = dict((s[0], s[2]) for s in wx.STATIONS).get(icao, icao)
    title_en, title_ar = headline(icao, met, taf)
    badge_html = '<span class="brief-badge">تخصك</span>' if badge else ""
    raw_met = esc(met["raw"]) if met else ""
    raw_taf = esc(taf["raw"]) if taf else ""

    en_points: list[str] = []
    ar_points: list[str] = []
    if met:
        en_points.append(
            f"<b>METAR {zulu(met['time'])}</b> ({clock_local(met['time'])} local): "
            + "; ".join(met.get("en", [])) + "."
        )
        ar_points.append(
            f"<b>METAR {zulu(met['time'])}</b> ({clock_local(met['time'])} محلي): "
            + "؛ ".join(met.get("ar", [])) + "."
        )
    if taf:
        base = taf["groups"][0]
        en_points.append(
            f"<b>TAF issued {zulu(taf['issued'])}</b> ({clock_local(taf['issued'])} local), valid {taf['valid_en']}: "
            + ("; ".join(base["en"]) if base["en"] else "no conditions decoded") + "."
        )
        ar_points.append(
            f"<b>TAF صادر {zulu(taf['issued'])}</b> ({clock_local(taf['issued'])} محلي)، صالح {taf['valid_ar']}: "
            + ("؛ ".join(base["ar"]) if base["ar"] else "مفيش شروط اتقرأت") + "."
        )
        for g in taf["groups"][1:]:
            label = g["label"]
            span_en = g.get("span_en", "")
            span_ar = g.get("span_ar", "")
            cond_en = "; ".join(g["en"]) if g["en"] else "no change decoded"
            cond_ar = "؛ ".join(g["ar"]) if g["ar"] else "مفيش تغيير اتقرأ"
            en_points.append(f"<b>{esc(label)}</b> {esc(span_en)}: {cond_en}.")
            ar_points.append(f"<b>{esc(label)}</b> {esc(span_ar)}: {cond_ar}.")
    t_en, t_ar = takeaway(icao, met, taf)
    en_points.append(t_en)
    ar_points.append(t_ar)

    if check.get("taf_agree") is False:
        en_points.insert(0, "<b>The two TAF feeds disagree on this issue.</b> Both are shown as they arrived and no decoded figure is trusted here.")
        ar_points.insert(0, "<b>مصدرين التوقع مختلفين على الإصدار ده.</b> النصين معروضين زي ما وصلوا ومفيش رقم مشروح بيتعتمد هنا.")
    if check.get("agree") is False:
        en_points.insert(0, "<b>Feeds disagree on this report.</b> The two sources do not match word for word, so both are shown as they arrived and no decoded figure is trusted here.")
        ar_points.insert(0, "<b>المصدرين مختلفين على الرصد ده.</b> النصين مش متطابقين حرف بحرف، فالاتنين معروضين زي ما وصلوا ومفيش رقم مشروح بيتعتمد هنا.")

    src = f"https://aviationweather.gov/api/data/{'metar' if met else 'taf'}?ids={icao}&format=raw"
    return f"""<article class="brief-item"><div class="brief-thumb"><span class="brief-ico"><svg viewBox="0 0 48 48" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M8 30h32M12 30V18l12-7 12 7v12"></path><path d="M18 30v6M30 30v6"></path></g></svg></span></div><div class="brief-body"><h3 class="brief-h3">{esc(title_en)}{badge_html}</h3><p class="brief-title-ar" dir="rtl">{esc(title_ar)}</p><p class="brief-sub">{icao} · {name_en} · fetched {fetched:%H:%M}Z</p><div class="brief-raw"><span class="brief-raw-label">METAR</span><pre class="brief-code">{raw_met}</pre></div><div class="brief-raw"><span class="brief-raw-label">TAF</span><pre class="brief-code">{raw_taf}</pre></div><button type="button" class="brief-langbtn" data-lang-toggle="1">العربية</button><div class="brief-lang brief-lang-en"><ul class="brief-points">{''.join(f'<li>{p}</li>' for p in en_points)}</ul></div><div class="brief-lang brief-lang-ar" dir="rtl"><ul class="brief-points">{''.join(f'<li>{p}</li>' for p in ar_points)}</ul></div><a class="brief-link" href="{src}">Raw report from aviationweather.gov</a><button type="button" class="brief-tick" aria-pressed="false"><span class="brief-tick-box" aria-hidden="true"></span>علّمه لما تفهمه</button></div></article>"""


def issue_status(data: dict, now: dt.datetime) -> str:
    tafs = [t for t in data["tafs"].values() if t and t.get("time")]
    newest = max((t["time"] for t in tafs), default=None)
    expected = wx.latest_expected_issue(now)
    upcoming = wx.next_expected_issue(now)
    rows = []
    rows.append(
        f'<div class="brief-fresh-row"><span>أحدث TAF في الصفحة</span><b>{newest:%d %b %H:%M}Z · {clock_local(newest)} القاهرة</b></div>'
        if newest else '<div class="brief-fresh-row"><span>أحدث TAF في الصفحة</span><b>مفيش</b></div>'
    )
    rows.append(
        f'<div class="brief-fresh-row"><span>الإصدار المتوقع اللي فات</span><b>{expected:%H:%M}Z · {clock_local(expected)} القاهرة</b></div>'
    )
    rows.append(
        f'<div class="brief-fresh-row"><span>الإصدار الجاي</span><b>{upcoming:%H:%M}Z · {clock_local(upcoming)} القاهرة</b></div>'
    )
    rows.append(
        f'<div class="brief-fresh-row"><span>الصفحة اتبنت</span><b>{now:%H:%M}Z · {clock_local(now)} القاهرة</b></div>'
    )
    warn = ""
    if newest and (expected - newest) > dt.timedelta(minutes=90):
        warn = (
            '<p class="brief-warn">⚠️ إصدار التوقع متأخر أو ناقص: المفروض يكون في إصدار '
            f'{expected:%H:%M}Z، وآخر إصدار في المصدر {newest:%H:%M}Z. الصفحة بتعرض اللي موجود فعلاً، '
            'مش بتدّعي إنها اتحدثت.</p>'
        )
    missing = [icao for icao, t in data["tafs"].items() if not t]
    if missing:
        warn += (
            '<p class="brief-warn">⚠️ مفيش TAF وصل للمحطات دي: ' + esc(" / ".join(missing)) + '</p>'
        )
    return (
        '<section class="brief-sec brief-quick" style="--tint:#2f6f66"><div class="brief-sec-head"><h2>حالة الإصدار</h2></div>'
        f'<div class="brief-fresh">{"".join(rows)}</div>{warn}</section>'
    )


def quick_block(data: dict, metars: dict, tafs: dict, now: dt.datetime) -> str:
    bullets = []
    heca = metars.get("HECA")
    if heca:
        vis = "—"
        for token in heca.get("en", []):
            m = re.search(r"visibility ([\d,]+) m", token)
            if m:
                vis = f"{int(m.group(1).replace(',', '')):,} متر"
        wind_ar = heca.get("wind_ar", "")
        bullets.append(f"القاهرة: الرؤية {vis}، و{esc(wind_ar)}." if wind_ar else f"القاهرة: الرؤية {vis}.")
    taf_heca = tafs.get("HECA")
    if taf_heca:
        hz = [g for g in taf_heca.get("groups", [])[1:] if hazard_of(g)]
        if hz:
            g = hz[0]
            span = short_span_ar(g)
            bullets.append(f"توقع القاهرة فيه {hazard_of(g)[1]}: {esc(span)}.")
        else:
            bullets.append("توقع القاهرة مفيش فيه ظاهرة مهمة في الفترة الجاية.")
    red_sea = [i for i in ("HESH", "HEGN", "HEMA", "HELX") if metars.get(i)]
    if red_sea:
        cavok = [i for i in red_sea if any("CAVOK" in t for t in metars[i].get("en", []))]
        bullets.append(
            f"{' و'.join(wx.STATION_NAME[i] for i in red_sea)}: " +
            (f"{len(cavok)} من {len(red_sea)} فيهم CAVOK." if cavok else "فيها رؤية أقل من CAVOK.")
        )
    agrees = [c["agree"] for c in data["checks"].values() if c.get("agree") is not None]
    if agrees and all(agrees):
        bullets.append(f"كل الأرقام من aviationweather.gov، والرصد طابق حرف بحرف ملف NOAA النصي التاني لـ{len(agrees)} محطة.")
    elif agrees:
        bad = [i for i, c in data["checks"].items() if c.get("agree") is False]
        bullets.append(f"{len(agrees) - sum(1 for a in agrees if not a)} من {len(agrees)} محطة طابقت المصدر التاني، و{esc(' / '.join(bad))} مش متطابقة.")
    else:
        bullets.append("الأرقام من aviationweather.gov، والمصدر التاني مش رجع بيانات في البناء ده.")
    return (
        '<section class="brief-sec brief-quick" style="--tint:#2f6f66"><div class="brief-sec-head"><h2>Quick</h2></div>'
        '<ul class="brief-quick-list">' + "".join(f"<li>{b}</li>" for b in bullets) + "</ul></section>"
    )


AIRPORTS = [
    ("HEBA", "الإسكندرية · برج العرب", "Alexandria Borg el Arab"),
    ("HEAX", "الإسكندرية · النزهة", "Alexandria Nozha"),
    ("HEMM", "مرسى مطروح", "Marsa Matruh"),
    ("HEAL", "العلمين", "El Alamein"),
    ("HEAR", "العريش", "El Arish"),
    ("HEPS", "بورسعيد", "Port Said"),
    ("HESC", "سانت كاترين", "St Catherine"),
    ("HETB", "طابا", "Taba"),
    ("HETR", "الطور", "El Tor"),
    ("HEAT", "أسيوط", "Assiut"),
    ("HESG", "سوهاج", "Sohag"),
    ("HESN", "أسوان", "Aswan"),
    ("HEBL", "أبو سمبل", "Abu Simbel"),
]

TAF_PAGE = "https://aviationweather.gov/data/taf/?ids="


def airports_html() -> str:
    """The rest of Egypt's civil airports: names only, each a real TAF page link."""
    items = "".join(
        f'<li style="padding:5px 0;border-bottom:1px solid rgba(128,128,128,.18)">'
        f'<a href="{TAF_PAGE}{icao}" target="_blank" rel="noopener" '
        f'style="display:inline-flex;gap:8px;align-items:baseline;text-decoration:none">'
        f'<span>{esc(ar)}</span><span class="ltr" style="opacity:.7;font-size:13px">{icao}</span></a></li>'
        for icao, ar, _en in AIRPORTS
    )
    return ('<section class="brief-sec" style="--tint:#3b5b8c"><div class="brief-sec-head"><span class="brief-num">3</span>'
            '<h2>باقي مطارات مصر · TAF links</h2></div>'
            '<p class="brief-p brief-p-tight">دوس على اسم المطار يفتح صفحة التوقع (TAF) بتاعته على aviationweather.gov، '
            'فتشوف التوقع الكامل لأي مطار من غير ما نضيفه هنا.</p>'
            '<ul class="brief-airports" dir="rtl" style="display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));'
            'gap:0 18px;list-style:none;padding:0;margin:10px 0 0">'
            + items + "</ul></section>")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "observation.html"))
    args = ap.parse_args()

    now = dt.datetime.now(wx.UTC)
    data = wx.gather()

    metars = {k: wx.decode_metar(v["raw"], now) if v else {} for k, v in data["metars"].items()}
    tafs = {k: wx.decode_taf(v["raw"], now) if v else {} for k, v in data["tafs"].items()}

    stations_html = []
    for icao, _, _ in wx.STATIONS:
        met = dict(metars.get(icao) or {})
        if data["metars"].get(icao):
            met["raw"] = data["metars"][icao]["raw"]
            met["time"] = data["metars"][icao]["time"]
        taf = dict(tafs.get(icao) or {})
        if data["tafs"].get(icao):
            taf["raw"] = data["tafs"][icao]["raw"]
        if not met and not taf:
            continue
        stations_html.append(
            station_article(icao, met, taf, now, data["checks"].get(icao, {}), badge=(icao == "HECA"))
        )

    for_you = ""
    if "HECA" in metars:
        met = dict(metars["HECA"]); met["raw"] = data["metars"]["HECA"]["raw"]; met["time"] = data["metars"]["HECA"]["time"]
        taf = dict(tafs.get("HECA") or {})
        if data["tafs"].get("HECA"):
            taf["raw"] = data["tafs"]["HECA"]["raw"]
        for_you = (
            '<section class="brief-sec" style="--tint:#c62828"><div class="brief-sec-head"><span class="brief-num">★</span><h2>For you</h2><span class="brief-sec-ar" dir="rtl">تخصك</span></div>'
            + station_article("HECA", met, taf, now, data["checks"].get("HECA", {}), badge=True)
            + "</section>"
        )

    glossary = "".join(
        f'<div class="brief-gloss-row"><dt>{esc(a)}</dt><dd class="gloss-en">{esc(b)}</dd><dd>{esc(c)}</dd></div>'
        for a, b, c in GLOSSARY
    )
    gloss_html = (
        '<section class="brief-sec" style="--tint:#7a6f63"><div class="brief-sec-head"><span class="brief-num">2</span><h2>مصطلحات في سطر</h2></div>'
        '<p class="brief-p brief-p-tight">أي اختصار جه في الصفحة، معناه هنا في سطر واحد.</p>'
        f'<dl class="brief-gloss">{glossary}</dl></section>'
    )

    tpl = TEMPLATE.read_text(encoding="utf-8")
    today = wx.to_local(now)
    page = (tpl
            .replace("{{TITLE_PLAIN}}", f"الرصد الجوي · Observation, {today.day} {wx.AR_MONTHS[today.month-1]} {today.year}")
            .replace("{{BUILT_ISO}}", str(int(now.timestamp() * 1000))).replace("{{UPDATED_ISO}}", f"{now:%Y-%m-%dT%H:%M:%SZ}").replace("{{UPDATED}}", wx.stamp_now())
            .replace("{{TITLE}}", f"الرصد الجوي · Observation, {today.day} {wx.AR_MONTHS[today.month-1]} {today.year}")
            .replace("{{INTRO}}", "الطقس في مطارات مصر: METAR وTAF خام، والشرح بالإنجليزي والعربي تحت كل محطة. الصفحة بتجيب الرصد الحالي وقت ما تفتحها أو تدوس تحديث، واللي تحت آخر نسخة محفوظة ووقتها مكتوب عليها.")
            .replace("{{ISSUE_STATUS}}", issue_status(data, now))
            .replace("{{QUICK}}", quick_block(data, metars, tafs, now))
            .replace("{{FOR_YOU}}", for_you)
            .replace("{{STATIONS}}",
                     '<section class="brief-sec" style="--tint:#2f6f66"><div class="brief-sec-head"><span class="brief-num">1</span><h2>الطقس · Weather</h2></div>'
                     + "".join(stations_html) + "</section>")
            .replace("{{GLOSSARY}}", gloss_html)
            .replace("{{AIRPORTS}}", airports_html())
            .replace("{{NOTE}}", "للاستخدام المعلوماتي فقط. الصفحة مش بديل عن إحاطة طقس تشغيلية، والـ METAR لقطة لحظة معينة. المحطات الخمس تحت هي آخر نسخة محفوظة، والتحديث الحقيقي بيحصل وقت الفتح أو الضغط على تحديث.")
            )
    pathlib.Path(args.out).write_text(page, encoding="utf-8")
    print(f"wrote {args.out} ({len(page):,} bytes) stations={len(stations_html)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
