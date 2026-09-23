# Changelog

This project follows [Semantic Versioning](https://semver.org/).

## [0.5.0] - 2026-09-21

**A fifth lens: judge.** Metrics say how a post did; they never say what it *is*. A scorecard now declares the judgments you want, and every stored post comes back with typed answers and probabilities — on your own API key, which Prism never ships, proxies or subsidises.

### Added
- **`framework/judging/`** — scorecards and the providers that answer them
  - `card.py` — YAML → validated question set. Unknown keys are load-time errors, field sources come from a whitelist, and **no dataclass has a field that can hold an expression**, so a shared card cannot carry executable text
  - `provider.py` — TypeSafe's System One over stdlib `urllib` (no new dependencies) plus `ReplayProvider`. Every response is checked against what was asked — question ids, types, probability ranges, distribution sums — and one that fails raises instead of being half-parsed
  - Scorecard limits mirror the API contract locally (choice ≤ 255 options, score 2–10 levels), so a malformed card fails before it bills you
- **`framework/analysis/judge.py`** — the lens. Every input lands in exactly one of `ok` / `partial` / `missing_input` / `error` and all four are written; `RunSummary.check()` asserts the counts reconcile. Judgments stay a per-dimension vector — nothing fuses them into an overall score
- **`prism judge` CLI** — `validate` (offline card lint), `run` (with `--dry-run`, `--record`, `--replay`) and `report`. `--dry-run` serialises the exact request bodies and prices them; the CJK/ASCII token weights are calibrated against a measured run and land ~1% high, the safe direction for an estimate
- **Record and replay** — `--record` captures live responses, `--replay` serves them with no key and no spend. Keyed on a digest of the exact input, so editing a post can never silently return its old judgment
- **`framework/config/card_xhs_content.yml`** — a working Xiaohongshu card, and the template for writing your own. Its `known_limitations` block carries measured findings rather than guesses, and those notes print with every run summary
- **Contract tests** (`pytest -m contract`) — assert the live API still returns the fields the parser depends on: choice probabilities summing to one, noul carrying no confidence, score as a level index rather than a percentage, a concrete model id behind the `jev-latest` alias, and that a rejected key never appears in an error message. Excluded from the default suite; they need a key and cost money

### Hardened before release
An external review of the new module found fourteen issues; all are fixed here, with a regression test each. The ones worth knowing about:

- **The API key could leak through a redirect.** urllib's default opener re-sends `Authorization` to whatever `Location` says, on any host — `requests` strips credentials on cross-host redirects for exactly this reason, urllib does not. Reproduced with two local servers and a fake key. The provider now installs an opener that refuses to follow 3xx at all and reports the redirect instead.
- **Replacing a judgment was not atomic.** The delete ran *before* the network call, so an interruption between them destroyed the previous answer and wrote nothing; two concurrent runs could both delete, then both insert. The swap now happens in one `BEGIN IMMEDIATE` transaction after the call returns.
- **Body text was read without its scope.** `texts.ref_id` is only unique within a scope, so a post whose id matched an account's was judged on the *account's bio* — content the card never declared, quietly sent to the API.
- **Replay only bound question ids, not question text.** Rewriting an instruction from "is this positive?" to "is this negative?" kept the id, so the old recording was served for the opposite question. The key is now a digest of the whole request — state, questions and model. Recordings made before this cannot prove what they answered and are rejected with a re-record message.
- **Response validation accepted nonsense.** A choice distribution over options that were never offered, score probabilities of `-10` and `11`, and `"noul": true` (because `isinstance(True, int)` is True in Python) all passed and were stored as `ok`.

Writing that stricter validation surfaced something the docs get wrong: **score probabilities arrive keyed by level index** (`{"0": 0.18, "1": 0.82}`), while the published example shows a bare list. Validation written from the documentation alone would have rejected every real response. Both shapes are accepted, and the test fixture is now shaped from a recorded response rather than from the docs.

Also fixed: unhandled `IncompleteRead` aborting a whole batch, a run where every item failed exiting 0, `--limit 0` billing for the entire table, whitespace-only text satisfying a `required` field, missing retry on TypeSafe's `529`, a leaked database connection in the public API, duplicate YAML keys silently merging, and a README claim that a contract test ran "every run" when contract tests are excluded by default.

### Measured, and counter-intuitive
Chinese *praise dressed as complaint* (「太卷了」 — literally "so competitive", said admiringly) turns on how the question is worded. Same post, same body, only the instructions changed:

| how the question was asked | P(positive) | |
| --- | --- | --- |
| irony never mentioned | 0.68 | correct |
| "beware irony, literal wording doesn't count" — no examples | **0.45** | worse, sometimes wrong |
| the shipped wording, with concrete examples | 0.95 | correct and confident |

**Half a warning is worse than none** — told to distrust literal wording without being shown what that looks like, the model turns suspicious of sincere praise. The examples generalise: five praise-as-complaint words the card never names were all read correctly. A contract test reproduces the gap, so if the model improves and the guidance becomes redundant, the stale note gets caught instead of becoming folklore.

This also corrects an earlier reading of our own data. A first pass concluded Jev "cannot read 欲扬先抑" — but that probe used the middle wording above, the worst of the three. The failure was in the question, not the model.

### Fixed
- `framework.judging` was missing from `[tool.setuptools] packages`; an install from a built wheel would have shipped without the new package

### Notes
- **Why no official SDK.** System One is a single POST endpoint, and the SDK has been moving — Score's parameter structure changed on 2026-09-15 and its serialization dependency was swapped on 09-18. A pinned version would hide that drift; the contract tests surface it instead. Prism's dependency list is unchanged.
- **Outcome validation is not claimed.** Whether these judgments predict engagement is the obvious next question, and the `metrics` table already holds the ground truth — but that work is not in this release, and the README says so rather than implying otherwise.

## [0.4.0] - 2026-08-29

**Bring your own data.** The README already said a MediaCrawler export could be fed to Prism; now there is code behind that claim.

### Added
- **`framework/importers.py`** — map any rows (CSV / JSON / list of dicts) onto the universal 5-table schema, after which the whole analysis layer runs on them unchanged
  - Presets for MediaCrawler's Xiaohongshu and Bilibili exports, with field names read off the producing code rather than guessed
  - `FieldMap` for anything else: describe your columns once
  - Author IDs are salt-hashed on import, so this is not a side door around anonymization
  - Chinese-unit counts (`1.2万`, `1.2亿`), thousands separators and `999+` are parsed; unparseable values are skipped rather than recorded as zero
- **PyPI publish workflow** (`.github/workflows/publish.yml`) using Trusted Publishing (OIDC) — no API token stored anywhere. Verifies the built wheel contains its data files and runs `prism demo` from a clean venv before publishing.
- **Animated terminal demo** (`docs/assets/demo.svg`), generated by a checked-in script

### Changed
- Documentation is now English-first throughout; `.env.template` and `.gitignore` were still commented in Chinese, and `DISCLAIMER.md` now leads with English
- Long titles in the ranking output ellipsize instead of being cut mid-word

### Fixed
- `mypy .` failed with "Duplicate module" for anyone who had run a build
- Removed an internal project name that had leaked into a Kuaishou error string

## [0.3.0] - 2026-08-22

**Platform coverage doubled**: added Douyin and Kuaishou adapters (four platforms total), repositioned as the "analysis layer above scrapers", and formalized compliance boundaries.

### Added
- **Douyin adapter** (`framework/adapters/douyin.py`): uses the app-side guest feed endpoint — no login, no QR code; supports niche keyword filtering
- **Kuaishou adapter** (`framework/adapters/kuaishou.py`)
- Per-platform field-mapping configs `config/{douyin,kuaishou}_selectors.yml`
- **Extensibility proven again**: the analysis layer written for Xiaohongshu (`collect_rate_ranking`, etc.) runs across all four platforms with zero changes

### Changed
- **Repositioned**: from "content research framework" to **the analysis layer that sits above scrapers** (updated in both README and README\_zh.md); data can come from built-in adapters or any external export
- ROADMAP fully rewritten (most items previously listed as "planned" had already shipped)
- DISCLAIMER upgraded: explicit non-commercial restriction, coverage extended to all four platforms, new **technical boundary statement** and legal references

### Removed
- **Removed all Douyin `a_bogus` signature code** (including the CLI `--sign` flag). Prism does not implement or distribute any anti-scraping signature bypass. The flag was off by default and the guest endpoint works without it; the adapter is unaffected.

### Fixed
- Documentation consistency: analysis dimensions not yet implemented (cover image analysis, paid-promotion detection) are now clearly marked as Roadmap in METHODOLOGY

## [0.2.0] - 2026-06-15

**Renamed to Prism** (platform-agnostic content research framework, Xiaohongshu as the first adapter; formerly xhs-research-skill) + end-to-end run on live data + automated cookie handling + writer/reviewer separation for second-pass review.

### Added
- **Automatic cookie decryption** (`framework/adapters/xhs_cookies.py`): reads and decrypts cookies from a macOS Chrome profile automatically — no manual export (falls back to `cookies.json` when unavailable)
- **Batch fetch** `XHSAdapter.fetch_feed`: homepage recommendation feed → per-post detail fetch for saves (the feed list only exposes likes; save count requires the detail page)
- **End-to-end demo** `examples/fetch_live.py`: auto-reads local Chrome cookies → fetches → writes to the universal 5-table schema → runs targeted analysis
- 3 regression tests (empty cookie ciphertext / fatal exception propagation in `fetch_feed` / single-item failure skip); all 11 tests pass

### Fixed (caught by writer/reviewer separation review)
- `_decrypt` raised `IndexError` on empty ciphertext (only the `'v10'` prefix present)
- `tempfile.mktemp` race condition (TOCTOU) → replaced with `mkstemp` + try-finally for explicit cleanup of connections and temp files
- `fetch_feed`'s bare `except Exception` silently swallowed fatal `RateLimiter` exceptions → now re-raises as `RuntimeError` (prevents partial data being returned on rate-limit breach)

### Verified
- Field mapping correct on live data: `likedCount` / `collectedCount` / `commentCount` / `shareCount`
- Full end-to-end run on real data: collect-rate ranking / image posts vs videos / high-frequency topics (sample omitted)

## [0.1.0] - 2026-06-15

Initial release: a Xiaohongshu content research framework skeleton ready for GitHub (cookie-independent layer 100% complete).

### Added
- **Universal 5-table schema** (entities / items / metrics / texts / features), comparable across platforms
- **XHS adapter** (`framework/adapters/xhs.py`): cookie + `__INITIAL_STATE__` parsing; parse layer as pure functions + fetch layer (exponential backoff + cookie expiry detection)
- **Compliance base** (`compliance.py`): user anonymization (salted HMAC + sensitive field removal) + rate limiting (anti-ban)
- **Config-driven** (`config/xhs_selectors.yml`): field mappings are external; platform changes only require updating the YAML
- **Targeted analysis** (`framework/analysis/xhs_insights.py`): collect-rate ranking / image posts vs videos / topic frequency
- **Docs**: README / SKILL.md / METHODOLOGY / ARCHITECTURE / CONTRIBUTING / DISCLAIMER
- **Engineering**: pyproject / LICENSE (MIT) / .gitignore / anonymized demo.db / 8 offline tests / GitHub Actions CI

### Pending (requires live cookies)
- Live batch fetch validation (search / creator page go/no-go), real-data insights, viral post prediction, full final review
