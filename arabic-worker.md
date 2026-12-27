# arabic-worker.js — unused, switched off

On-demand Arabic for the news page, behind a Cloudflare Worker. Nothing calls it today.

- The published page gets its Arabic from the build (`build_news.py`, one batched model call).
- The build keeps translating every item it shows, retries once for items that come back empty, and refuses to publish a page with under 60% built Arabic (it keeps the previous page instead).
- This Worker exists only for the case where that coverage fails repeatedly: deploy it, set `GROQ_API_KEY` as a Worker secret, put its URL in `build_news.py` as `WORKER_URL`, and the page switches to on-demand translation.
- It accepts requests only from `https://elmilijy.github.io` (Origin check), so another site cannot spend the Groq quota through it.

## Limits

- Origin check: only `https://elmilijy.github.io` may call it.
- Rate limit: 30 requests per hour per IP (`RATE_LIMIT_PER_HOUR` overrides). It lives in the Worker isolate's memory, so it resets when the isolate is recycled; a hard limit would need KV or Durable Objects.
- One request carries at most 60 items and 14000 characters.
