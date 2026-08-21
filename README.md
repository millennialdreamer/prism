# Prism · 棱镜

> **One content stream in, multidimensional insights out.**

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](./LICENSE)
[![CI](https://github.com/millennialdreamer/prism/actions/workflows/ci.yml/badge.svg)](https://github.com/millennialdreamer/prism/actions/workflows/ci.yml)
![Tests](https://img.shields.io/badge/tests-20%20passing-brightgreen)

**Prism** is a platform-agnostic framework for **social-content research**. Point it at a
platform and it turns raw posts into structured, comparable insight — engagement quant,
sentiment, time-series, and virality forecasts — all on one unified schema.

**Four adapters ship today: Xiaohongshu (RED), Bilibili, Douyin, and Kuaishou.** Adding a
platform means writing *one adapter*, not a new tool — and it's proven: the same
`collect_rate_ranking` analysis runs across all of them unchanged.

### Where Prism fits

Open source already has excellent **scrapers**. What's missing is the layer *above* them —
turning raw pulls into structured, comparable, exportable insight. Prism is that analysis layer.

- **Built for** technical operators, indie developers and small data teams who want to *own*
  their data, not rent a black-box dashboard.
- **Bring your own data.** Prism speaks a universal 5-table schema — use the built-in adapters,
  a MediaCrawler export, or any source you like.
- **Why not a SaaS tool?** Listening suites are closed, siloed per platform and priced for
  brands. Prism is open, cross-platform under *one* schema, and fully self-hostable.

> 🇨🇳 中文文档见 [README_zh.md](./README_zh.md)

---

## Why Prism?

A crawler hands you 100k posts. Prism tells you **which 3 kinds are worth your time**.

|                                              | MediaCrawler | Scrapy | **Prism** |
| -------------------------------------------- | :----------: | :----: | :-------: |
| Scrapes content                              |      ✓       |  DIY   |     ✓     |
| Unified cross-platform schema                |      ✗       |   ✗    |   **✓**   |
| Built-in analysis (quant/sentiment/forecast) |      ✗       |   ✗    |   **✓**   |
| Compliance (anonymize + rate-limit) default  |      ✗       |   ✗    |   **✓**   |

## The collect-rate signal

On Xiaohongshu, **a save is worth more than a like** — a like means *"nice"*, a save means
*"I'll come back to this"*. So Prism ranks content by **collect-rate** (`collect / like`),
not likes.

For example, a note with **1,500 saves on 1,000 likes → collect-rate 1.5** (illustrative). More
people *saved* it than *liked* it — exactly the high re-reference value worth modeling.

## Quickstart

```bash
git clone https://github.com/millennialdreamer/prism.git
cd prism
pip install -e ".[forecast]"
prism demo                                     # analysis lenses on bundled anonymized data — instant
```

You'll see four lenses over the demo data:

```
① collect-rate ranking   ② image vs. video   ③ topic frequency   ④ quant (concentration / distribution)
```

Or the **one-call API** on a live platform:

```python
import prism
ins = prism.analyze("bilibili", limit=15)     # zero-login; or analyze("xhs", chrome_profile="Default")
ins.collect_rate_ranking(top=5)               # ranked by save-rate — the core signal
```

> `pip install prism-insights` — coming to PyPI.

## Architecture

```
 data source  ──adapter──▶  unified 5 tables   ──analysis──▶  insight
 (XHS, …)      (translate)   entities · items     (4 lenses)
                             metrics · texts · features
```

- **5 universal tables** — `entities` / `items` / `metrics` (EAV long table, time-series
  ready) / `texts` / `features`. Cross-platform comparable.
- **Adapter abstraction** — a pure-function parse layer + a fetch layer. New platform = one
  adapter; the analysis layer is reused untouched.
- **4 analysis lenses** — `quant` (concentration / distribution), `sentiment`, `timeseries`
  (trend / inflection), `forecast` (Szabo-Huberman early→final regression).
- **Compliance baseline** — `scrub_user` salt-hashes user IDs and drops PII before storage;
  `RateLimiter` throttles requests to avoid bans.

## Cookies (two ways)

- **macOS auto-read** (zero manual steps): `XHSAdapter(chrome_profile="Default")` reads and
  decrypts cookies straight from your Chrome profile. Needs `pip install -e ".[cookies]"`.
- **Portable**: drop a `cookies.json` (works anywhere / CI). See [README_zh](./README_zh.md).

## Compliance

For **research and personal analysis only**. User objects are anonymized before storage and
rate-limiting is on by default. See [DISCLAIMER.md](./DISCLAIMER.md) and
[SECURITY.md](./SECURITY.md). Scraping that violates a platform's Terms of Service is the
user's responsibility.

## Contributing

**New platform adapters are especially welcome** — the whole point of Prism is that one
adapter unlocks the full analysis stack. See [CONTRIBUTING.md](./CONTRIBUTING.md) and the
[Code of Conduct](./CODE_OF_CONDUCT.md).

## License

[MIT](./LICENSE)
