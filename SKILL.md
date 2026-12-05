---
name: millen-prism
description: "Method-first content research for social posts: rank by collect-rate (saves ÷ likes) instead of likes, then read percentiles, concentration (HHI + head/mid/tail), image-vs-video and Bilibili coin rate. Works by hand on any spreadsheet, in the user's own code, or with the optional Prism toolkit (importers for MediaCrawler / xiaohongshu-mcp / CSV / JSON, optional live adapters for Xiaohongshu, Bilibili, Douyin, Kuaishou). Use when the user wants to 'research a content niche / competitors / topics', 'analyze Xiaohongshu or Bilibili data', 'find what makes posts get saved', 'collect-rate analysis', or 'compare creators / UP hosts'."
user-invocable: true
argument-hint: "<data file / platform (xhs, bilibili, douyin, kuaishou) / research topic>"
allowed-tools: Bash, Read, Write, Edit
---

# millen-prism · Content Research Method

The method comes first; the code is optional. Everything below can be done by hand in a
spreadsheet, in a few lines of the user's own pandas/SQL, or with the Prism toolkit in this
repo. Pick whichever the user already has — do not make them install anything to get an answer.

## 1. The method

Start from a table with one row per post and at least: an id, a title, likes and saves
(collects). Views, comments, shares, coins, content type and author are optional extras that
unlock more lenses.

**Use the latest snapshot per post.** If the same post was captured more than once, keep the
newest row before computing anything (the toolkit does this automatically).

### Lens 1 — Collect-rate (the core signal)

`collect_rate = saves ÷ likes`, per post, skipping posts with 0 likes. Sort descending.

- A like means "nice"; a save means "I'll come back to this". Guides, checklists and
  tutorials routinely get more saves than likes (rate > 1); pretty-but-disposable posts sit
  far below 1.
- Sorting by likes and sorting by collect-rate give two different lists. The gap between
  them is the finding: the collect-rate list shows what the audience treats as useful.
- Small denominators are noisy. A post with 3 likes and 9 saves is not a trend — set a
  minimum like count (e.g. drop the bottom quartile) before trusting the top of the list.
- Spreadsheet: add a column `=IF(likes>0, saves/likes, "")`, then sort.

### Lens 2 — Distribution (percentiles)

For one metric (saves, views…): n, min, p25, median, p75, p90, p99, max. Read it as
"how far is the top from the middle": a p90 many times the median means a few posts carry
the niche; a tight spread means steady, predictable performance. Spreadsheet:
`=PERCENTILE(range, 0.9)`. Method note: the toolkit uses nearest-rank on the sorted list
(`vals[int(p*(n-1))]`), so numbers can differ slightly from spreadsheet interpolation.

### Lens 3 — Concentration (HHI + head / mid / tail)

- Shares: each post's (or creator's) value ÷ total. **HHI = Σ share² × 10000**
  (0 = perfectly spread, 10000 = one item takes everything). Also report top-3 and top-10 share.
- Tiers by absolute value: head > 300k, mid 30k–300k, tail < 30k. These thresholds suit
  follower or view counts; for saves in a small niche, pick thresholds that fit the data
  and say so (toolkit: `head=` / `tail=` or `PRISM_TIER_HEAD` / `PRISM_TIER_TAIL`, see
  "Make it yours").
- High HHI = winner-take-most niche (hard to break in, but the winners are easy to study).
  Low HHI = fragmented niche (room for newcomers).

### Lens 4 — Content type compare (image vs video)

Group posts by type (image/note vs video), report n and average saves per group.
Image posts and videos are distributed differently, so compare within type before
comparing across creators.

### Lens 5 — Bilibili coin rate

On Bilibili a coin costs the viewer a scarce currency, so it is a stronger signal than a
like. `coin_rate = coins ÷ views` (or `coins ÷ likes` to see how many likers paid). Read it
alongside collect-rate (favorites ÷ likes) and danmaku per view. The toolkit stores
`coin_count` but has no dedicated coin-rate function — compute it as shown in section 2.

### Other lenses (toolkit, optional)

Segment comparison (`quant.cross_segment`), hashtag frequency (`topic_frequency`),
time-series growth/inflection (`framework/analysis/timeseries.py`), comment sentiment via a
local LLM (`framework/analysis/sentiment.py`) and view forecasting
(`framework/analysis/forecast.py`). Background and caveats: `docs/METHODOLOGY.md`.

### Reporting

Always state n, when the data was captured, and the filters applied (minimum likes,
type). Treat findings from fewer than ~30 posts as anecdotes, not patterns.

## 2. Bring your own data (no fetching needed)

Install from source (not on PyPI yet):

```bash
git clone https://github.com/millennialdreamer/millen-prism.git && cd millen-prism
pip install -e .        # provides the `prism` command and the `framework` package
prism demo              # offline: runs the lenses on bundled anonymized data
```

Import rows the user already has — a MediaCrawler export, a saved xiaohongshu-mcp
`search_feeds` / `list_feeds` / note-detail JSON, a CSV, their own scraper's output:

```python
from framework.store import Store
from framework.importers import import_csv, import_json, import_rows, FieldMap, PRESETS

store = Store("research.db")
import_csv(store, "xhs_notes.csv", platform="xhs", preset="mediacrawler_xhs")
import_json(store, "search_result.json", platform="xhs", preset="xiaohongshu_mcp")
# presets: mediacrawler_xhs, mediacrawler_bilibili, xiaohongshu_mcp  (see PRESETS)

# any other columns: describe them once. "a|b" = try a, then b; "a.b" = nested JSON
import_rows(store, rows, platform="my_platform", mapping=FieldMap(
    item_id="post_id", title="headline", author_id="user", item_type="kind",
    metrics={"like_count": "likes", "collect_count": "saves", "view_count": "views"}))
```

Only `item_id` is required. Counts like `1.2万`, `3k`, `1,234` are parsed; blanks and
non-numbers are skipped rather than stored as 0. Author IDs are salt-hashed on import exactly
as the adapters do — importing is not a way around anonymization.

Then run the lenses on that database:

```python
import sqlite3
from prism import Insights

ins = Insights(sqlite3.connect("research.db"), "xhs")   # the platform you imported as
ins.collect_rate_ranking(top=10)    # Lens 1
ins.distribution("collect_count")   # Lens 2
ins.concentration("collect_count")  # Lens 3 (HHI, top3/top10 share, tiers)
ins.note_type_compare()             # Lens 4 (meta.note_type, else items.item_type)
ins.topic_frequency(top=10)         # hashtags in meta.tags
```

Bilibili coin rate (Lens 5) straight from the schema:

```sql
SELECT c.ref_id, c.metric_value * 1.0 / v.metric_value AS coin_rate
FROM metrics c JOIN metrics v
  ON v.platform = c.platform AND v.ref_id = c.ref_id AND v.captured_at = c.captured_at
WHERE c.platform = 'bilibili' AND c.scope = 'item'
  AND c.metric_name = 'coin_count' AND v.metric_name = 'view_count' AND v.metric_value > 0
ORDER BY coin_rate DESC;
```

The data model is five tables (`framework/schema.sql`): `entities` (creators), `items`
(posts / videos), `metrics` (long table: one row per metric per capture, so repeated
captures form a time series), `texts` (descriptions, comments), `features` (AI-derived labels).

## 3. Live fetching (optional)

Only if the user has no data and wants to collect some. Check the platform's terms first.

```bash
prism analyze bilibili --limit 15            # public API, no login
prism analyze douyin --cats 火锅,探店         # guest feed filtered by caption keywords
prism analyze kuaishou --ids <vid1>,<vid2>   # seed-ID mode
prism analyze xhs --profile Default          # Xiaohongshu: needs a logged-in Chrome profile
```

Python equivalent: `prism.analyze("bilibili", limit=15)` returns the same `Insights` object.

| Platform | Login | Notes |
|----------|-------|-------|
| Xiaohongshu `xhs` | Chrome cookies: auto-read from a profile on macOS (`pip install -e ".[cookies]"`) or a manual `~/cookies.json` | Feed list only exposes likes; saves come from each detail page |
| Bilibili | None | Collect-rate + coin rate + danmaku |
| Douyin | None (guest feed) | No search; feed pagination + keyword filter |
| Kuaishou | None | Fetch by video ID |

## 4. Make it yours

- **New platform adapter**: add a module under `framework/adapters/`, subclass
  `SourceAdapter` from `framework/adapter.py`, keep a pure parse layer separate from the fetch
  layer, and pass every user object through `compliance.scrub_user`. Step-by-step and PR
  checklist: `CONTRIBUTING.md`. Register it in `_ADAPTERS` in `prism.py` to get
  `prism analyze <name>`.
- **Field mappings**: `framework/config/{xhs,bilibili,douyin,kuaishou}_selectors.yml` map
  platform fields to metric names — when a platform changes its layout, edit the YAML, not
  the code. To keep your own copy outside the repo, point `XHS_SELECTORS_PATH`,
  `BILI_SELECTORS_PATH`, `DOUYIN_SELECTORS_PATH` or `KUAISHOU_SELECTORS_PATH` at it.
- **Import formats**: add a `FieldMap` to `PRESETS` in `framework/importers.py`, or pass
  `mapping=FieldMap(...)` per call.
- **Local LLM** (sentiment lens, title embeddings for forecasting): any OpenAI-compatible
  endpoint. Set `PRISM_LLM_BASE` (default `http://localhost:4000/v1`), `PRISM_LLM_PRIMARY`,
  `PRISM_LLM_REVIEWER`, `PRISM_LLM_KEY`. They are read from the process environment —
  export them yourself (`.env.template` lists them; nothing loads `.env` automatically).
- **Schema**: extend `framework/schema.sql` if you need new tables; new metrics need no
  schema change — any `metric_name` works in the long `metrics` table, and the lenses take
  the metric name as an argument.
- **Thresholds and pacing**: the head/mid/tail cut-offs default to 300k / 30k. Change them
  for small niches per call, `quant.concentration(con, platform, metric, scope, head=5000,
  tail=500)` or `ins.concentration("collect_count", head=5000, tail=500)`, or for every call
  with the env vars `PRISM_TIER_HEAD` / `PRISM_TIER_TAIL` (an argument beats the env var).
  The tier labels in the result show the cut-offs used, e.g. `head(>5k)`. Rate limits are constructor arguments,
  `compliance.RateLimiter(lo, hi, daily_limit)` (defaults: 3–6 s between requests, 100 per
  day), passed to any adapter as `rate_limiter=`.

## Compliance (keep it on)

- Anonymization: `compliance.scrub_user` replaces user IDs with a salted HMAC hash and drops
  sensitive fields (phone, IP, display name, …) before storage — adapters and importers both
  use it. Set `XHS_ANON_SALT` so hashes stay stable across runs (otherwise a random salt is
  used per run and a warning is printed).
- Rate limiting: random delay + daily cap; raises `RateLimitError` when the cap is reached.
- Never commit cookies, `.env` or real databases.
- **For learning and research use only** — see `DISCLAIMER.md`. Scraping that breaks a
  platform's terms of service is the user's responsibility.

See `README.md` (English) / `README_zh.md` (Chinese) and `docs/METHODOLOGY.md`.
