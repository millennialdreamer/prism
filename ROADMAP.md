# Prism Roadmap

Prism turns raw social content into structured, comparable insight. Here's where it's headed —
contributions on any of these are welcome.

## Shipped

- ✅ Universal 5-table schema (`entities` / `items` / `metrics` / `texts` / `features`)
- ✅ Xiaohongshu adapter — parse + fetch + macOS Chrome cookie auto-read
- ✅ Bilibili adapter — zero-sign/zero-login API → 5 tables; **reuses the analysis layer
  unchanged** (`collect_rate_ranking` runs on B站 as-is) + B站-unique coin-rate / danmaku
- ✅ 4 analysis lenses: `quant` / `sentiment` / `timeseries` / `forecast`
- ✅ Collect-rate as the core Xiaohongshu signal
- ✅ Compliance baseline (anonymize + rate-limit)

## Next

- 🔜 **Douyin adapter** (`good first issue`) — the `a_bogus` signature is verified working, but
  Douyin's web API also needs a real `msToken` + `webid` (multi-layer anti-scraping). A great
  contribution; the signature reference is
  [Evil0ctal/Douyin_TikTok_Download_API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API)
  (GPL — keep it as an optional user-side dependency, not in Prism core).
- 🔜 **One-line API**: `prism.analyze(...)` wrapping cookie → fetch → store → analyze.
- 🔜 **`pip install prism-insights`** on PyPI.
- 🔜 **Killer demo**: a `prism demo` CLI that prints a full insight report from offline data
  in seconds.
- 🔜 Test coverage to 80%+ on `store` / `compliance` / `analysis`, with a coverage badge.

## Help wanted

**New platform adapters are the highest-leverage contribution** — each one unlocks the entire
analysis stack for free. Bilibili, Weibo, Kuaishou are all good candidates. Start from
`framework/adapters/xhs.py` as the reference and see [CONTRIBUTING.md](./CONTRIBUTING.md).
