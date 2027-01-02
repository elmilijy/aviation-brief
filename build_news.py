#!/usr/bin/env python3
"""Build news.html from real feeds. No key needed; the model is optional.

1. collect_news.py gathers items from feeds and public APIs (no key, no model).
2. If a free provider key is present, the model adds an Arabic summary and a
   takeaway per item. If no key, or every provider fails, the page publishes
   the collected items anyway and says the Arabic summaries are missing today.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import collect_news  # noqa: E402
import llm  # noqa: E402
import wx  # noqa: E402

ROOT = HERE
TPL = HERE / "template_news.html"

SECTIONS = [
    ("easa", "EASA", "#2f6f66", 1),
    ("faa", "FAA", "#2f6f66", 2),
    ("icao", "ICAO", "#2f6f66", 3),
    ("caa", "CAA (UK)", "#2f6f66", 4),
    ("egypt", "مصر · Egypt", "#3b5b8c", 5),
    ("boeing", "بوينغ · Boeing", "#4a6b3f", 6),
    ("airbus", "إيرباص · Airbus", "#4a6b3f", 7),
    ("regional", "إقليمي · CRJ / ATR / Embraer", "#7a5a2e", 8),
    ("accidents", "الحوادث · Accidents", "#8c3b3b", 9),
]

AR_SOURCE = {
    "EASA": "إيسا", "EASA AD": "إيسا · توجيه صلاحية جوية",
    "FAA · Federal Register": "الطيران المدني الأمريكي · السجل الفيدرالي",
    "ECAA Egypt": "سلطة الطيران المدني المصرية",
    "The Aviation Herald": "أفييشن هيرالد",
}

WORKER_URL = ""  # on-demand Arabic switch: set to the Worker URL once it is deployed
XLATE_BAR = ('<div class="brief-xlate" dir="rtl" style="display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:10px 0 14px">'
             '<button type="button" id="briefTranslateAll" class="brief-tick" style="cursor:pointer;padding:8px 14px">'
             'ترجم كل اللي معروض · Translate all</button>'
             '<span id="briefTranslateState" class="brief-sub" style="margin:0"></span></div>')

ENRICH_SYSTEM = """أنت محرر نشرة طيران مدني مصرية لطيار على CRJ 900.
هتجيلك بنود مرقّمة، كل بند في سطر بالشكل: الرقم | القسم | العنوان | مقتطف.
اكتب لكل رقم جاله سطر واحد بالشكل ده بالظبط، وبنفس الترتيب:
الرقم | جملة عربية واحدة قصيرة (12 لـ 25 كلمة) بالمصري المبسط | يعني إيه ليك: سطر عملي واحد | 0 أو 1 | حقول الحادث
- العمود الرابع 1 لو البند بيخص الطيار شخصيًا، والحالات دي بس: ترخيص الطيارين المصريين أو شهاداتهم، أي وثيقة أو لائحة أو منشور من ECAA، الـClass 1 medical، CRJ-900 أو محرك CF34، أي حاجة من UAE GCAA. غير كده 0.
- العمود الخامس للبنود اللي قسمها accidents بس، بالشكل: الدولة; الشركة; النوع; التاريخ; اللي حصل; الدرس — بالمصري، وأي خانة مش معروفة سيبها فاضية. لأي بند تاني اكتب -
ممنوع تخترع رقم AD أو تاريخ أو تفصيلة مش في العنوان. لو العنوان مش واضح، اكتب سطر عام عن نوع البند بس.
ممنوع أي كلام قبل السطور أو بعدها، وممنوع JSON أو ماركداون. سطر واحد لكل رقم، ومفيش سطر زيادة.
خانة الجملة العربية لازم تكون جملة كاملة بالمصري؛ ممنوع تحط شرطة (-) أو تسيبها فاضية في أي بند، حتى بنود الحوادث."""


MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def pretty_date(raw: str) -> str:
    """Feed dates arrive in several shapes; show one short readable form."""
    if not raw:
        return ""
    raw = raw.strip()
    import email.utils
    try:
        d = email.utils.parsedate_to_datetime(raw)
        if d:
            return f"{d.day} {MONTHS[d.month-1]} {d.year}"
    except Exception:
        pass
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            import datetime as _dt
            d = _dt.datetime.strptime(raw[:19], fmt[:len(raw[:19])] if fmt.startswith("%Y-%m-%dT") else fmt)
            return f"{d.day} {MONTHS[d.month-1]} {d.year}"
        except Exception:
            continue
    return raw[:16]


def esc(s: str) -> str:
    return html.escape(s or "", quote=False)


def ico(kind: str) -> str:
    paths = {
        "regulators": '<path d="M12 6h24M12 18h24M12 30h24"></path><circle cx="6" cy="6" r="2"></circle><circle cx="6" cy="18" r="2"></circle><circle cx="6" cy="30" r="2"></circle>',
        "egypt": '<path d="M10 34V16l14-8 14 8v18"></path><path d="M18 34V24h12v10"></path>',
        "accidents": '<path d="M24 8l16 30H8z"></path><path d="M24 20v10M24 34v1"></path>',
        "manufacturers": '<path d="M6 32h36"></path><path d="M12 32V18l12-8 12 8v14"></path>',
    }
    return f'<svg viewBox="0 0 48 48" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{paths.get(kind, paths["regulators"])}</g></svg>'


ACC_KEYS = ("country", "airline", "type", "date", "what", "lesson")


def parse_lines(reply: str) -> dict:
    """Read the model's line format: n | arabic | takeaway | badge | accident fields."""
    out = {}
    for raw in (reply or "").splitlines():
        line = raw.strip().strip("`").strip()
        if not line or "|" not in line:
            continue
        parts = [x.strip() for x in line.split("|")]
        if len(parts) < 2:
            continue
        num = re.match(r"^\**\s*(\d+)", parts[0])
        if not num:
            continue
        n = int(num.group(1))
        ar = parts[1].strip().strip('"').strip()
        # A dash is the model saying nothing, not a summary: treat it as missing so
        # the retry pass picks the item up, and drop it if it still comes back empty.
        if not ar or ar in ("-", "--", "—", "–", "N/A", "n/a", "لا يوجد"):
            continue
        take = parts[2].strip().strip('"') if len(parts) > 2 else ""
        if take.strip() in ("-", "--", "—", "–"):
            take = ""
        badge = len(parts) > 3 and parts[3].strip() in ("1", "true", "True", "نعم")
        acc = {}
        if len(parts) > 4:
            bits = [x.strip() for x in parts[4].split(";")]
            if len(bits) >= 3:
                acc = {k: (bits[i] if i < len(bits) else "") for i, k in enumerate(ACC_KEYS)}
        out[n] = {"ar": ar, "takeaway_ar": take, "badge": badge, "acc": acc}
    return out


def enrich(items: list[dict]) -> tuple[bool, str]:
    """Optional Arabic layer. One request, index-keyed, no URLs in the prompt."""
    if not llm.available():
        print("no provider key: publishing without Arabic summaries")
        return False, "مفيش مفتاح في الريبو، فمفيش تعريب النهاردة.", 0.0

    def line_for(n, it):
        sn = (it.get("snippet") or "").strip().replace("\n", " ")[:90]
        return f"{n} | {it['section']} | {it['title']} | {sn}"

    # One request for everything. Index numbers instead of URLs keep the payload
    # small enough that every item makes it into the same call.
    budget, chosen, lines = 12000, [], []
    for n, it in enumerate(items, 1):
        ln = line_for(n, it)
        if sum(len(x) + 1 for x in lines) + len(ln) > budget:
            continue
        lines.append(ln)
        chosen.append((n, it))
    listing = "\n".join(lines)
    skipped = len(items) - len(chosen)
    print(f"arabic pass: {len(chosen)} items, {len(listing)} chars, {skipped} not sent")
    try:
        reply = llm.complete(ENRICH_SYSTEM, "البنود:\n" + listing)
    except Exception as e:
        print(f"model layer skipped: {e}")
        return False, "الموديل فشل: " + str(e)[:160], 0.0
    print(f"reply head: {reply[:160]!r}")
    by_i = parse_lines(reply)
    if not by_i:
        # The model sometimes answers in JSON anyway; salvage what is there.
        try:
            data = llm.extract_json(reply)
            for d in data.get("items", []):
                if d.get("i") is not None:
                    ar_sal = (d.get("ar") or "").strip()
                    if not ar_sal or ar_sal in ("-", "--", "—", "–", "N/A", "n/a"):
                        continue
                    by_i[int(str(d["i"]).strip())] = {
                        "ar": ar_sal, "takeaway_ar": d.get("takeaway_ar", ""),
                        "badge": d.get("badge") is True, "acc": d.get("acc") if isinstance(d.get("acc"), dict) else {}}
        except Exception as e:
            print(f"json salvage failed too: {e}")
    added = 0
    for n, it in chosen:
        d = by_i.get(n)
        if d and d.get("ar"):
            it["ar"] = d["ar"]
            if d.get("badge") is True:
                it["badge"] = True
            if d.get("takeaway_ar"):
                it["takeaway_ar"] = d["takeaway_ar"]
            if d.get("acc"):
                it["acc"] = d["acc"]
            added += 1
    if not by_i:
        print(f"model reply unusable ({len(reply)} chars): {reply[:300]!r}")
    missing = [it for _, it in chosen if not it.get("ar")]
    # One retry, still a single batched request, for the items that came back empty.
    if missing and WORKER_URL == "":
        retry_lines = []
        retry_map = []
        for n, it in enumerate(missing, 1):
            sn = (it.get("snippet") or "").strip().replace("\n", " ")[:90]
            retry_lines.append(f"{n} | {it['section']} | {it['title']} | {sn}")
            retry_map.append((n, it))
        try:
            reply2 = llm.complete(ENRICH_SYSTEM, "البنود:\n" + "\n".join(retry_lines))
            got2 = parse_lines(reply2)
            fixed = 0
            for n, it in retry_map:
                d2 = got2.get(n)
                if d2 and d2.get("ar"):
                    it["ar"] = d2["ar"]
                    if d2.get("takeaway_ar"):
                        it["takeaway_ar"] = d2["takeaway_ar"]
                    if d2.get("badge") is True:
                        it["badge"] = True
                    fixed += 1
            print(f"retry pass: {fixed}/{len(missing)} recovered")
            added += fixed
            missing = [it for _, it in chosen if not it.get("ar")]
        except Exception as e:
            print(f"retry pass failed: {e}")

    # Nothing goes on the page without Arabic while the Worker is off.
    if not WORKER_URL:
        items[:] = [it for _, it in chosen if it.get("ar")]
    else:
        items[:] = [it for _, it in chosen]
    print(f"arabic: {added}/{len(chosen)} returned; dropped {len(missing)} without Arabic and {skipped} that did not fit")
    note = ""
    if skipped or missing:
        note = f" · اتشال {skipped + len(missing)} بند: {skipped} مش داخلين طلب التعريب، و{len(missing)} الموديل مرجعش لهم جملة"
    coverage = added / max(1, len(items) + skipped)
    return added > 0, f"الموديل عرّب {added} بند من {len(chosen)} · {(llm.LAST.get('provider','') + ' / ' + llm.LAST.get('model','')).strip(' / ')} · استدعاء واحد{note}.", coverage


def summary_of(it: dict) -> str:
    """A short, honest summary taken from the feed's own description."""
    sn = (it.get("snippet") or "").strip()
    if not sn:
        # No description in the feed: build one from the item's own fields only.
        src, title = it.get("source", ""), (it.get("title") or "").strip()
        if src == "EASA AD" and ":" in title:
            num, rest = title.split(":", 1)
            return f"EASA airworthiness directive {num.strip()}: {rest.strip().replace(' – ', ' — ')}."
        if src == "ECAA Egypt" and title:
            return f"ECAA legislation: {title}."
        return ""
    sn = sn.replace("  ", " ")
    if len(sn) > 260:
        cut = sn[:260]
        dot = cut.rfind(". ")
        sn = (cut[:dot + 1] if dot > 80 else cut.rsplit(" ", 1)[0] + "…")
    return sn


ACC_LABELS = [("country", "الدولة · Country"), ("airline", "الشركة · Airline"),
              ("type", "النوع · Type"), ("date", "التاريخ · Date"),
              ("what", "اللي حصل · What happened"), ("lesson", "الدرس · Lesson")]


def acc_block(it: dict) -> str:
    """Fixed bullet order for accident items: country, airline, type, date, what, lesson."""
    acc = it.get("acc") or {}
    def real(v):
        v = (v or "").strip()
        return "" if v in ("-", "—", "–", "غير معروف", "مش معروف", "N/A", "n/a") else v
    rows = "".join(
        f'<dt>{esc(lbl)}</dt><dd>{esc(real(acc.get(k)))}</dd>'
        for k, lbl in ACC_LABELS if real(acc.get(k))
    )
    if not rows:
        return ""
    return ('<dl class="brief-acc" dir="rtl" style="display:grid;grid-template-columns:max-content 1fr;'
            'gap:3px 12px;margin:8px 0 10px;font-size:14px">' + rows + "</dl>")


def render_item(it: dict, force_badge: bool = False) -> str:
    ar = it.get("ar") or ""
    if ar:
        ar_block = (f'<button type="button" class="brief-langbtn" data-lang-toggle="1">العربية</button>'
                    f'<div class="brief-lang brief-lang-ar" dir="rtl"><p class="brief-title-ar">{esc(ar)}</p>'
                    + (f'<p class="brief-sub"><b>يعني إيه ليك:</b> {esc(it["takeaway_ar"].replace("يعني إيه ليك:", "").strip())}</p>' if it.get("takeaway_ar") else "")
                    + '</div>')
    else:
        ar_block = ('<span class="brief-wait" data-wait="1" dir="rtl" style="display:inline-block;margin:0 0 6px;'
                    'padding:2px 9px;border-radius:999px;background:#f6e7c8;color:#6b4a12;font-size:12.5px;font-weight:700">'
                    'التعريب لسه · awaiting translation</span>'
                    '<button type="button" class="brief-langbtn" data-lang-toggle="1" data-needs="1">العربية</button>'
                    '<div class="brief-lang brief-lang-ar" dir="rtl"><p class="brief-sub">التعريب لسه مش جاهز للبند ده. دوس العربية وهو بيجيبها.</p></div>')

    if force_badge or it.get("badge"):
        ar_block = '<span class="brief-badge">تخصك</span>' + ar_block
    src_ar = AR_SOURCE.get(it["source"], it["source"])
    sub = " · ".join(x for x in [src_ar, pretty_date(it.get("date", ""))] if x)
    attrs = (f'data-i="{it.get("idx", 0)}" data-section="{esc(it["section"])}" '
             f'data-title="{html.escape((it.get("title") or "")[:220], quote=True)}" '
             f'data-snippet="{html.escape((it.get("snippet") or "").replace(chr(10), " ")[:120], quote=True)}"')
    return (
        f'<article class="brief-item" {attrs}><div class="brief-thumb"><span class="brief-ico">{ico(it["section"])}</span></div>'
        f'<div class="brief-body"><h3 class="brief-h3" dir="auto">{esc(it["title"])}</h3>'
        + (f'<p class="brief-p brief-p-tight" dir="auto">{esc(summary_of(it))}</p>' if summary_of(it) else "")
        + acc_block(it)
        + f'{ar_block}'
        f'<p class="brief-sub">{esc(sub)}</p>'
        f'<a class="brief-link" href="{esc(it["url"])}">المصدر · {esc(it["source"])}</a>'
        f'<button type="button" class="brief-tick" aria-pressed="false"><span class="brief-tick-box" aria-hidden="true"></span>علّمه لما تفهمه</button>'
        f'</div></article>'
    )


GLOSSARY_AR = [
    ("AD", "Airworthiness Directive", "توجيه صلاحية جوية: وثيقة إلزامية من السلطة بتفرض إجراء على نوع طائرة أو محرك أو معدة. بتحدد الطائرات المتأثرة، والإجراء المطلوب، والوقت المسموح للتنفيذ. الطيران بطائرة مش منفذة للتوجيه مش مسموح، والمسؤولية على المشغل إنه يتابع التوجيهات اللي بتخص أسطوله ويوثق التنفيذ."),
    ("SB", "Service Bulletin", "نشرة خدمة من المصنّع، بتوصف تعديل أو فحص بيحسّن أو يصحح حاجة في الطائرة. مش إلزامية بنفسها، لكن لما سلطة الطيران بتصدر AD بيسندها على النشرة بتبقى إلزامية. الفرق بينهم مهم على الخط: النشرة توصية المصنّع، والـAD أمر السلطة."),
    ("PAD", "Proposed Airworthiness Directive", "توجيه مقترح لسه في فترة التعليقات. مش نافذ، لكنه بيقولك إيه اللي جاي. المفيد إنك تقراه بدري وتعرف هل هيأثر على جدول الصيانة أو على وزن أو أداء الطائرة قبل ما يصدر نهائي."),
    ("ICAO", "International Civil Aviation Organization", "منظمة الطيران المدني الدولي، بتصدر المعايير في 19 ملحق (Annex). الدول بتتبنى معاييرها منه، والملحق 6 هو اللي بيحكم تشغيل الطائرات. مش منظمة تنفيذ: كل دولة بتطبق عبر سلطتها."),
    ("EASA", "European Union Aviation Safety Agency", "وكالة سلامة الطيران الأوروبية، بتصدر التوجيهات (AD) وتقييمات السلامة للطائرات المسجلة في أوروبا. توجيهاتها بتتنقل عند كتير من السلطات التانية، ومصر عندها اتفاق تعاون معاها من 10 مايو 2019، والاتفاق ده تعاون مش تبني لقواعدها."),
    ("FAA", "Federal Aviation Administration", "هيئة الطيران المدني الأمريكية. بتصدر AD وNPRM في السجل الفيدرالي، وأي توجيه بيخص نوع طائرة موجود في أسطولنا بيستحق قراءة كاملة: التطبيق، والوقت، والبديل المسموح."),
    ("ECAA", "Egyptian Civil Aviation Authority", "سلطة الطيران المدني المصرية، مسؤولة عن تسجيل الطائرات المصرية وإصدار التشريعات المحلية. أي منشور أو تشريع جديد منها بيخص الشغل اليومي، ومتابعته أولوية قبل أي رحلة."),
    ("AFM", "Aircraft Flight Manual", "دليل الطائرة المعتمد، فيه الحدود والإجراءات والأداء. أي حاجة مكتوبة فيه هي المرجع القانوني للطيار، وأي AD بيغير إجراء بيعدل فيه أو بيلحق ملحق."),
    ("MMEL", "Master Minimum Equipment List", "قائمة الحد الأدنى للمعدات اللي ممكن الطيران بيها وهي عاطلة، بشرط استيفاء شروط. كل مشغل بيعمل MEL خاص بيه مبني عليها، والكابتن مش بيطير بمعدة عاطلة غير لو الـMEL بيسمح."),
    ("METAR", "Meteorological Aerodrome Report", "رصد الطقس الفعلي في المطار، بيتنشر كل نص ساعة أو ساعة. بيتقرأ بالترتيب: الريح، الرؤية، الطقس المهم، السحب، الحرارة والندى، الضغط."),
    ("TAF", "Terminal Aerodrome Forecast", "توقع الطقس للمطار، بيصدر غالبًا كل 6 ساعات وبيغطي 24 لـ30 ساعة. مجموعات TEMPO وBECMG فيه هي اللي بتفرق في التخطيط، لأنها بتقول إمتى التغيير بيبدأ وبيخلص."),
    ("CAVOK", "Ceiling And Visibility OK", "اختصار معناه: رؤية 10 كم أو أكتر، مفيش سحب تحت 5000 قدم، ومفيش طقس مهم. وجوده في الرصد معناه إن أهم حاجتين للاقتراب في الحدود الآمنة."),
    ("NOTAM", "Notice to Air Missions", "إخطار رسمي عن تغيير أو حالة مؤقتة في مطار أو مسار أو إجراء، زي إغلاق مدرج أو تغيير في الاقتراب. بيتقرأ قبل كل رحلة، وأي NOTAM بيخص مطار الوصول بياخد أولوية."),
    ("MEL", "Minimum Equipment List", "نسخة المشغل من الـMMEL، بتحدد لكل طائرة إيه اللي ممكن يطير عاطل وشروط الطيران بيه. المرجع العملي للكابتن على الأرض لما يحصل عطل قبل الإقلاع."),
]

def glossary_html() -> str:
    rows = "".join(
        f'<div class="brief-gloss-row"><dt>{esc(a)}</dt><dd class="gloss-en">{esc(b)}</dd>'
        f'<dd class="gloss-ar" dir="rtl">{esc(c)}</dd></div>'
        for a, b, c in GLOSSARY_AR
    )
    return ('<section class="brief-sec" style="--tint:#7a6f63"><div class="brief-sec-head"><span class="brief-num">5</span><h2>الاختصارات · Abbreviations</h2></div>'
            '<p class="brief-p brief-p-tight">كل اختصار جه في النهاردة، وتحته شرح عربي كامل مش سطر واحد.</p>'
            f'<dl class="brief-gloss">{rows}</dl></section>')


def for_you_block(items: list[dict]) -> str:
    """His section, first, with the red badge."""
    mine = [it for it in items if it.get("badge")]
    if not mine:
        return ('<section class="brief-sec" style="--tint:#c62828"><div class="brief-sec-head"><span class="brief-num">★</span>'
                '<h2>For you</h2><span class="brief-sec-ar" dir="rtl">تخصك</span></div>'
                '<p class="brief-p brief-p-tight" dir="rtl">مفيش بند النهاردة بيخصك بشكل مباشر: مفيش تشريع مصري جديد، ولا حاجة على CRJ 900 أو CF34، ولا حاجة من GCAA.</p></section>')
    return ('<section class="brief-sec" style="--tint:#c62828"><div class="brief-sec-head"><span class="brief-num">★</span>'
            '<h2>For you</h2><span class="brief-sec-ar" dir="rtl">تخصك</span></div>'
            + "".join(render_item(it, force_badge=True) for it in mine) + "</section>")


def main() -> int:
    now = dt.datetime.now(wx.UTC)
    items, dropped = collect_news.collect()
    if not items:
        print("no items from any feed: news.html left untouched")
        return 1
    with_ar, model_status, coverage = enrich(items)
    # A thin pass is a failed pass while the Worker is off: keep yesterday's page.
    if coverage < 0.6 and not WORKER_URL:
        print(f"arabic coverage {coverage:.0%} ({model_status}): keeping the previous news.html")
        return 1

    # His rule, applied without asking the model: these are his by definition.
    for it in items:
        if it.get("source", "").startswith("ECAA") or it.get("section") in ("regional",):
            it["badge"] = True

    # Adel's rule: no bare titles. An item without a summary does not go on the page.
    kept, no_summary = [], []
    for it in items:
        if summary_of(it) or it.get("ar"):
            kept.append(it)
        else:
            no_summary.append(it)
    items = kept
    if no_summary:
        print(f"dropped {len(no_summary)} items with no summary available")

    for n, it in enumerate(items):
        it["idx"] = n + 1
    grouped = []
    for key, title, tint, num in SECTIONS:
        group = [i for i in items if i["section"] == key]
        if not group:
            continue
        grouped.append(
            f'<section class="brief-sec" style="--tint:{tint}"><div class="brief-sec-head"><span class="brief-num">{num}</span><h2>{esc(title)}</h2></div>'
            + "".join(render_item(i) for i in group) + "</section>"
        )

    counts = {}
    for i in items:
        counts[i["source"]] = counts.get(i["source"], 0) + 1
    quick = [f"{n} بند من {AR_SOURCE.get(s, s)}." for s, n in counts.items()]
    if dropped:
        parts = [f"{n} من {AR_SOURCE.get(s, s)}" for s, n in dropped.items()]
        quick.append("اتفلتر " + " و".join(parts) + " لأنها إعلانات وظائف أو مناقصات، مش تنظيم أو سلامة.")
    if not with_ar:
        quick.append("الملخص العربي مش موجود النهاردة: مفيش مفتاح للموديل. البنود والمصادر واللينكات زي ما هي.")
    quick.append("حالة الموديل: " + model_status)
    quick_html = ('<section class="brief-sec brief-quick" style="--tint:#2f6f66"><div class="brief-sec-head"><h2>Quick</h2></div>'
                  '<ul class="brief-quick-list">' + "".join(f"<li>{esc(q)}</li>" for q in quick) + "</ul></section>")

    banner = ""
    if not with_ar:
        banner = ('<p class="brief-warn" dir="rtl">الملخصات العربية مش موجودة النهاردة، لأن مفيش مفتاح موديل متاح. '
                  'الصفحة فيها البنود الحقيقية من المصادر بلينكاتها، ومفيش حاجة متألفة.</p>')

    local = wx.to_local(now)
    title = f"نشرة الطيران · {local.day} {wx.AR_MONTHS[local.month-1]} {local.year}"
    page = (TPL.read_text(encoding="utf-8")
            .replace("{{TITLE_PLAIN}}", title)
            .replace("{{UPDATED_ISO}}", f"{now:%Y-%m-%dT%H:%M:%SZ}")
            .replace("{{PAGE_DATE}}", f"{local:%Y-%m-%d}").replace("{{UPDATED}}", wx.stamp_now())
            .replace("{{TITLE}}", title)
            .replace("{{INTRO}}", "أهم اللي نزل من المصادر الرسمية: EASA وتوجيهاتها، السجل الفيدرالي الأمريكي، سلطة الطيران المدني المصرية، وأفييشن هيرالد. البنود من الفيدات نفسها، واللينك تحت كل بند.")
            .replace("{{WORKER_URL}}", WORKER_URL)
            .replace("{{XLATE_BAR}}", XLATE_BAR if WORKER_URL else "")
            .replace("{{QUICK}}", quick_html + banner)
            .replace("{{FOR_YOU}}", for_you_block(items))
            .replace("{{SECTIONS}}", "".join(grouped))
            .replace("{{GLOSSARY}}", glossary_html())
            .replace("{{NOTE}}", "للاستخدام المعلوماتي فقط. العنوان زي ما المصدر نشره، والتفاصيل الرسمية في الوثيقة الأصلية.")
            )
    (ROOT / "news.html").write_text(page, encoding="utf-8")
    with_sum = sum(1 for i in items if summary_of(i) or i.get("ar"))
    print(f"wrote news.html items={len(items)} with_summary={with_sum} arabic={with_ar} dropped_no_summary={len(no_summary)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
