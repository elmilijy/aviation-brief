#!/usr/bin/env python3
"""Build news.html: gather sources, ask the model to write the brief, render.

Needs one of GROQ_API_KEY / OPENROUTER_API_KEY / GEMINI_API_KEY in the environment (repo secret). Without a key the
script exits 0 without touching news.html, so the workflow can run safely
before the secret is filled.

  python3 scripts/build_news.py            # live
  python3 scripts/build_news.py --fixture f.json   # render from a saved reply
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import llm  # noqa: E402
import sources  # noqa: E402
import wx  # noqa: E402

ROOT = HERE
TPL = HERE / "template_news.html"
LEDGER = ROOT / "state" / "news-ledger.json"

SECTIONS = [
    ("regulators", "ICAO / EASA / FAA", "#2f6f66", 1),
    ("egypt", "مصر · Egypt", "#3b5b8c", 2),
    ("accidents", "الحوادث · Accidents", "#8c3b3b", 3),
    ("manufacturers", "إيرباص وبوينج · Airbus & Boeing", "#4a6b3f", 4),
    ("fleet", "CRJ 900", "#7a5a2e", 5),
]

BASE_GLOSSARY = [
    ("AD", "Airworthiness Directive", "توجيه صلاحية جوية: إجراء إلزامي على الطائرة أو المحرك أو المعدة."),
    ("SB", "Service Bulletin", "نشرة خدمة من المصنّع، مش إلزامية بنفسها لكن الـAD بيسندها."),
    ("PAD", "Proposed Airworthiness Directive", "توجيه مقترح، لسه في فترة التعليقات قبل ما يصدر نهائي."),
    ("ICAO", "International Civil Aviation Organization", "منظمة الطيران المدني الدولي، اللي بتصدر المعايير والملاحق."),
    ("EASA", "European Union Aviation Safety Agency", "وكالة سلامة الطيران الأوروبية."),
    ("FAA", "Federal Aviation Administration", "هيئة الطيران المدني الأمريكية."),
    ("ECAA", "Egyptian Civil Aviation Authority", "سلطة الطيران المدني المصرية."),
    ("AFM", "Aircraft Flight Manual", "دليل الطائرة، فيه الحدود والإجراءات المعتمدة."),
    ("MMEL", "Master Minimum Equipment List", "قائمة الحد الأدنى للمعدات المسموح طيرانها معطلة."),
]

SYSTEM = """أنت محرر نشرة طيران مدني مصرية. تكتب بالمصري المبسّط مع المصطلح الإنجليزي في مكانه، زي ما مهندس طيران مصري بيكتب لزميله.

قواعد صارمة:
1. استخدم البنود اللي جاية في القائمة بس. ممنوع تخترع رقم AD، أو تاريخ، أو رقم مرجعي، أو تفصيلة مش موجودة في العنوان أو المقتطف أو اللينك. لو البند مش واضح، سيب تفاصيله عامة أو ما تحطهوش.
2. كل بند لازم يكون له url من القائمة بالحرف. ممنوع تألف لينكات.
3. ممنوع تكرار أي لينك جه في قائمة "اتنشر قبل كده".
4. لو المصادر مش كفاية، رجّع بنود أقل. مفيش حشو.
5. كل بند: عنوان إنجليزي قصير، وعنوان عربي، و3-5 نقط إنجليزي، ونفس النقط بالعربي. النقط لازم تضيف معلومة، مش تعيد العنوان.
6. badge = true فقط لو البند بيخص CRJ 700/900/1000 أو محرك CF34-8C بالتحديد. غير كده false.
7. ممنوع تقول إن مصر بتطبق قواعد EASA. أقصى حاجة: اتفاق تعاون EASA-ECAA من 10 مايو 2019.
8. الإخراج JSON صافي بس، من غير أي كلام قبله أو بعده."""

USER_TEMPLATE = """التاريخ: {today} (القاهرة).

البنود المرشحة (المصدر، العنوان، اللينك، التاريخ، المقتطف):
{candidates}

لينكات اتنشرت قبل كده (ممنوع تكرارها):
{seen}

رجّع JSON بالشكل ده بالظبط:
{{
 "quick": ["3 نقط قصيرة: أهم حاجة النهاردة، وأهم حاجة مصرية، وحاجة تخص CRJ لو موجودة"],
 "items": [
   {{"section": "regulators|egypt|accidents|manufacturers|fleet",
     "title_en": "...", "title_ar": "...", "badge": false,
     "sub": "المصدر والتاريخ",
     "points_en": ["...", "...", "..."],
     "points_ar": ["...", "...", "..."],
     "url": "https://...",
     "source": "ICAO|EASA|FAA|ECAA|AvHerald|...",
     "takeaway_ar": "سطر واحد: يعني إيه للطيار أو للمهندس على الخط"}}
 ],
 "glossary": [{{"abbr": "AD", "en": "...", "ar": "..."}}]
}}

من 8 لـ14 بند. glossary: اختصارين جديدين على الأقل غير اللي في القاعدة."""


def clean_candidates(items: list[dict]) -> list[dict]:
    """Drop clearly off-topic Federal Register hits and anything without a url."""
    keep = []
    for it in items:
        if not it.get("url"):
            continue
        if it["source"].startswith("FAA"):
            if not re.search(r"airworthiness|aircraft|airplane|helicopter|engine|aviation|rotorcraft|CRJ|turbofan|propeller", it["title"], re.I):
                continue
        keep.append(it)
    return keep


def load_ledger() -> list[str]:
    if LEDGER.exists():
        try:
            return json.loads(LEDGER.read_text(encoding="utf-8")).get("urls", [])
        except Exception:
            return []
    return []


def save_ledger(urls: list[str]) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps({"urls": urls[-600:]}, ensure_ascii=False, indent=1), encoding="utf-8")


def ico(kind: str) -> str:
    paths = {
        "regulators": '<path d="M12 6h24M12 18h24M12 30h24"></path><circle cx="6" cy="6" r="2"></circle><circle cx="6" cy="18" r="2"></circle><circle cx="6" cy="30" r="2"></circle>',
        "egypt": '<path d="M10 34V16l14-8 14 8v18"></path><path d="M18 34V24h12v10"></path>',
        "accidents": '<path d="M24 8l16 30H8z"></path><path d="M24 20v10M24 34v1"></path>',
        "manufacturers": '<path d="M6 32h36"></path><path d="M12 32V18l12-8 12 8v14"></path>',
        "fleet": '<path d="M8 30h32M14 30V16l10-6 10 6v14"></path><path d="M20 30v6M28 30v6"></path>',
    }
    return f'<svg viewBox="0 0 48 48" aria-hidden="true"><g fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">{paths.get(kind, paths["regulators"])}</g></svg>'


def esc(s: str) -> str:
    return html.escape(s or "", quote=False)


def render_item(it: dict, badge: bool = False) -> str:
    badge_html = '<span class="brief-badge">تخصك</span>' if badge else ""
    pts_en = "".join(f"<li>{esc(p)}</li>" for p in it.get("points_en", []))
    pts_ar = "".join(f"<li>{esc(p)}</li>" for p in it.get("points_ar", []))
    take = f'<li><b>الخلاصة:</b> {esc(it["takeaway_ar"])}</li>' if it.get("takeaway_ar") else ""
    url = esc(it.get("url", ""))
    src_label = esc(it.get("source") or "المصدر")
    return (
        f'<article class="brief-item"><div class="brief-thumb"><span class="brief-ico">{ico(it.get("section","regulators"))}</span></div>'
        f'<div class="brief-body"><h3 class="brief-h3">{esc(it.get("title_en",""))}{badge_html}</h3>'
        f'<p class="brief-title-ar" dir="rtl">{esc(it.get("title_ar",""))}</p>'
        f'<p class="brief-sub">{esc(it.get("sub",""))}</p>'
        f'<button type="button" class="brief-langbtn" data-lang-toggle="1">العربية</button>'
        f'<div class="brief-lang brief-lang-en"><ul class="brief-points">{pts_en}</ul></div>'
        f'<div class="brief-lang brief-lang-ar" dir="rtl"><ul class="brief-points">{pts_ar}{take}</ul></div>'
        f'<a class="brief-link" href="{url}">{src_label}</a>'
        f'<button type="button" class="brief-tick" aria-pressed="false"><span class="brief-tick-box" aria-hidden="true"></span>علّمه لما تفهمه</button>'
        f'</div></article>'
    )


def build_blocks(data: dict) -> tuple[str, str, str, str]:
    items = data.get("items", [])
    quick = "".join(f"<li>{esc(q)}</li>" for q in data.get("quick", []))
    quick_html = (
        '<section class="brief-sec brief-quick" style="--tint:#2f6f66"><div class="brief-sec-head"><h2>Quick</h2></div>'
        f'<ul class="brief-quick-list">{quick}</ul></section>'
    )
    for_you_items = [it for it in items if it.get("badge")]
    for_you = ""
    if for_you_items:
        for_you = (
            '<section class="brief-sec" style="--tint:#c62828"><div class="brief-sec-head"><span class="brief-num">★</span><h2>For you</h2><span class="brief-sec-ar" dir="rtl">تخصك</span></div>'
            + "".join(render_item(it, badge=True) for it in for_you_items) + "</section>"
        )
    sections = []
    for key, title, tint, num in SECTIONS:
        group = [it for it in items if it.get("section") == key and not it.get("badge")]
        if not group:
            continue
        sections.append(
            f'<section class="brief-sec" style="--tint:{tint}"><div class="brief-sec-head"><span class="brief-num">{num}</span><h2>{esc(title)}</h2></div>'
            + "".join(render_item(it) for it in group) + "</section>"
        )
    gloss = list(BASE_GLOSSARY)
    for g in data.get("glossary", []):
        if g.get("abbr") and g.get("ar"):
            gloss.insert(0, (g["abbr"], g.get("en", ""), g["ar"]))
    gloss_html = (
        '<section class="brief-sec" style="--tint:#7a6f63"><div class="brief-sec-head"><span class="brief-num">6</span><h2>مصطلحات في سطر</h2></div>'
        '<p class="brief-p brief-p-tight">أي اختصار جه في النشرة، معناه هنا في سطر واحد.</p>'
        '<dl class="brief-gloss">'
        + "".join(f'<div class="brief-gloss-row"><dt>{esc(a)}</dt><dd class="gloss-en">{esc(b)}</dd><dd>{esc(c)}</dd></div>' for a, b, c in gloss)
        + "</dl></section>"
    )
    return quick_html, for_you, "".join(sections), gloss_html


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", help="render from a saved model reply instead of calling the model")
    ap.add_argument("--out", default=str(ROOT / "news.html"))
    args = ap.parse_args()

    now = dt.datetime.now(wx.UTC)
    seen = load_ledger()

    if args.fixture:
        data = json.loads(pathlib.Path(args.fixture).read_text(encoding="utf-8"))
    else:
        if not llm.available():
            print("no provider key (GROQ_API_KEY / OPENROUTER_API_KEY / GEMINI_API_KEY): news.html left untouched")
            return 0
        cands = clean_candidates(sources.collect())
        if len(cands) < 3:
            print(f"only {len(cands)} candidates: refusing to build a thin page, news.html left untouched")
            return 1
        listing = "\n".join(
            f"- [{c['source']}] {c['title']} | {c['url']} | {c.get('date','')} | {c.get('snippet','')[:200]}"
            for c in cands
        )
        user = USER_TEMPLATE.format(
            today=f"{now:%Y-%m-%d}", candidates=listing,
            seen="\n".join(f"- {u}" for u in seen[-200:]) or "- (none)",
        )
        reply = llm.complete(SYSTEM, user)
        data = llm.extract_json(reply)
        new_urls = [it.get("url") for it in data.get("items", []) if it.get("url")]
        save_ledger(seen + new_urls)

    quick_html, for_you, sections, gloss_html = build_blocks(data)
    local = wx.to_local(now)
    title = f"نشرة الطيران · {local.day} {wx.AR_MONTHS[local.month-1]} {local.year}"
    page = (TPL.read_text(encoding="utf-8")
            .replace("{{TITLE_PLAIN}}", title)
            .replace("{{UPDATED_ISO}}", f"{now:%Y-%m-%dT%H:%M:%SZ}").replace("{{UPDATED}}", wx.stamp_now())
            .replace("{{TITLE}}", title)
            .replace("{{INTRO}}", "أهم اللي حصل في الطيران المدني: المنظمين، مصر، الحوادث، والمصنّعين، مع بند «تخصك» لطائرة CRJ 900. الصفحة بتتبني مرة واحدة كل يوم الساعة 5 الصبح.")
            .replace("{{QUICK}}", quick_html)
            .replace("{{FOR_YOU}}", for_you)
            .replace("{{SECTIONS}}", sections)
            .replace("{{GLOSSARY}}", gloss_html)
            .replace("{{NOTE}}", "للاستخدام المعلوماتي فقط. كل بند وراه لينك المصدر، والتفاصيل الرسمية دايمًا في الوثيقة الأصلية.")
            )
    pathlib.Path(args.out).write_text(page, encoding="utf-8")
    print(f"wrote {args.out} items={len(data.get('items', []))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
