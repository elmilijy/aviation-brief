// UNUSED — switched off. Kept in the repo in case built Arabic coverage ever fails.
//
// What it is: a Cloudflare Worker that holds the Groq key as a secret (env.GROQ_API_KEY)
// and answers one batched Arabic request for the news page, so the page could translate
// items on demand instead of relying on the build.
//
// How to turn it on (only if the build stops covering every item):
//   1. Deploy this file as a Cloudflare Worker (free plan) and set GROQ_API_KEY as a Worker secret.
//   2. Put the deployed URL in build_news.py as WORKER_URL.
//   3. Rebuild the news page: the per-item العربية control and the page-level
//      "ترجم كل اللي معروض" bar then call this Worker, and items without built Arabic
//      stay on the page instead of being dropped.
// Nothing calls this file today, and no Cloudflare account exists.

// aviation-brief Arabic worker
// Holds the Groq key as a secret (env.GROQ_API_KEY) and answers one batched
// Arabic request from the aviation-brief page. Only the site's own origin may call it.

const ALLOWED_ORIGINS = [
  "https://elmilijy.github.io",
];

// Extra origins for a local dry run only; never set in production.
function allowedOrigins(env) {
  const extra = (env && env.EXTRA_ORIGINS) ? String(env.EXTRA_ORIGINS).split(",").map(s => s.trim()).filter(Boolean) : [];
  return ALLOWED_ORIGINS.concat(extra);
}

// Simple in-memory rate limit, per isolate. It stops casual abuse of a single client;
// a durable limit needs KV or Durable Objects (see arabic-worker.md).
const RL_WINDOW_MS = 60 * 60 * 1000;
const RL_MAX_PER_WINDOW = 30;
const rl = new Map();

function rateLimited(ip, env) {
  const max = parseInt((env && env.RATE_LIMIT_PER_HOUR) || String(RL_MAX_PER_WINDOW), 10);
  const now = Date.now();
  const rec = rl.get(ip);
  if (!rec || now > rec.reset) {
    rl.set(ip, { n: 1, reset: now + RL_WINDOW_MS });
    return false;
  }
  rec.n += 1;
  return rec.n > max;
}

const MAX_ITEMS = 60;
const MAX_CHARS = 14000;

const SYSTEM = `أنت محرر نشرة طيران مدني مصرية لطيار على CRJ 900.
هتجيلك بنود مرقّمة، كل بند في سطر بالشكل: الرقم | القسم | العنوان | مقتطف.
اكتب لكل رقم جاله سطر واحد بالشكل ده بالظبط، وبنفس الترتيب:
الرقم | جملة عربية واحدة قصيرة (12 لـ 25 كلمة) بالمصري المبسط | يعني إيه ليك: سطر عملي واحد | 0 أو 1
- العمود الرابع 1 لو البند بيخص الطيار شخصيًا، والحالات دي بس: ترخيص الطيارين المصريين أو شهاداتهم، أي وثيقة أو لائحة أو منشور من ECAA، الـClass 1 medical، CRJ-900 أو محرك CF34، أي حاجة من UAE GCAA. غير كده 0.
ممنوع تخترع رقم AD أو تاريخ أو تفصيلة مش في العنوان. لو العنوان مش واضح، اكتب سطر عام عن نوع البند بس.
ممنوع أي كلام قبل السطور أو بعدها، وممنوع JSON أو ماركداون. سطر واحد لكل رقم، ومفيش سطر زيادة.`;

function corsHeaders(origin) {
  return {
    "access-control-allow-origin": origin,
    "access-control-allow-methods": "POST, OPTIONS",
    "access-control-allow-headers": "content-type",
    "access-control-max-age": "86400",
    vary: "Origin",
  };
}

function json(body, status, origin) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...corsHeaders(origin) },
  });
}

function parseLines(reply) {
  const out = [];
  for (const raw of String(reply || "").split("\n")) {
    const line = raw.trim().replace(/^`+|`+$/g, "").trim();
    if (!line || !line.includes("|")) continue;
    const parts = line.split("|").map((s) => s.trim());
    const num = /^[*\s]*(\d+)/.exec(parts[0]);
    if (!num) continue;
    const ar = (parts[1] || "").replace(/^"|"$/g, "").trim();
    if (!ar) continue;
    out.push({
      i: parseInt(num[1], 10),
      ar,
      takeaway_ar: (parts[2] || "").replace(/^"|"$/g, "").trim(),
      badge: ["1", "true", "نعم"].includes((parts[3] || "").trim()),
    });
  }
  return out;
}

async function groq(key, user) {
  const models = ["qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"];
  let last = "no model tried";
  for (const model of models) {
    const res = await fetch("https://api.groq.com/openai/v1/chat/completions", {
      method: "POST",
      headers: { authorization: `Bearer ${key}`, "content-type": "application/json" },
      body: JSON.stringify({
        model,
        messages: [
          { role: "system", content: SYSTEM },
          { role: "user", content: user },
        ],
        temperature: 0.2,
        max_tokens: 8000,
      }),
    });
    const text = await res.text();
    if (res.ok) {
      try {
        const data = JSON.parse(text);
        const reply = data.choices[0].message.content;
        return { ok: true, model, reply };
      } catch (e) {
        last = `${model}: unreadable reply`;
        continue;
      }
    }
    last = `${model}: ${res.status} ${text.slice(0, 160)}`;
    if (res.status === 401 || res.status === 403) break;
  }
  return { ok: false, error: last };
}

export default {
  async fetch(request, env) {
    const origin = request.headers.get("Origin") || "";
    const allowed = allowedOrigins(env).includes(origin);

    if (request.method === "OPTIONS") {
      if (!allowed) return new Response(null, { status: 403 });
      return new Response(null, { status: 204, headers: corsHeaders(origin) });
    }
    if (request.method === "GET") {
      return new Response("aviation-brief arabic worker", { status: 200 });
    }
    if (request.method !== "POST") return json({ error: "POST only" }, 405, allowed ? origin : ALLOWED_ORIGINS[0]);
    if (!allowed) return json({ error: "origin not allowed" }, 403, ALLOWED_ORIGINS[0]);
    if (!env.GROQ_API_KEY) return json({ error: "no key configured" }, 500, origin);

    const ip = request.headers.get("cf-connecting-ip") || "unknown";
    if (rateLimited(ip, env)) return json({ error: "too many requests" }, 429, origin);

    let body;
    try {
      body = await request.json();
    } catch (e) {
      return json({ error: "bad json" }, 400, origin);
    }
    const items = Array.isArray(body.items) ? body.items.slice(0, MAX_ITEMS) : [];
    if (!items.length) return json({ error: "no items" }, 400, origin);

    const lines = [];
    let chars = 0;
    for (let n = 0; n < items.length; n++) {
      const it = items[n] || {};
      const title = String(it.title || "").replace(/\s+/g, " ").slice(0, 220);
      const snip = String(it.snippet || "").replace(/\s+/g, " ").slice(0, 120);
      const sec = String(it.section || "").slice(0, 24);
      const line = `${n + 1} | ${sec} | ${title} | ${snip}`;
      if (chars + line.length > MAX_CHARS) break;
      chars += line.length + 1;
      lines.push(line);
    }
    if (!lines.length) return json({ error: "no usable items" }, 400, origin);

    const result = await groq(env.GROQ_API_KEY, "البنود:\n" + lines.join("\n"));
    if (!result.ok) return json({ error: result.error }, 502, origin);

    const parsed = parseLines(result.reply);
    return json(
      {
        model: result.model,
        asked: lines.length,
        items: parsed,
      },
      200,
      origin,
    );
  },
};
