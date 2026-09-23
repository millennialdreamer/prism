#!/usr/bin/env python3
"""
prism — high-level one-call API.

    import prism
    ins = prism.analyze("bilibili", limit=15)          # fetch → store → analyze, one call
    ins.collect_rate_ranking(top=5)                    # ranked by save-rate
    ins.distribution("collect_count")                  # quant distribution

    ins = prism.analyze("xhs", chrome_profile="Default", limit=10)   # XHS needs login cookies

    summary = prism.judge("prism.db", "mycard.yml")    # scorecard → typed judgments

Wraps the adapter → store → analysis pipeline so casual users never touch the internals.
Power users can still drop down to framework.adapters / framework.analysis directly.
"""
from __future__ import annotations

import re
import sqlite3

from framework.analysis import quant, xhs_insights
from framework.store import Store

# platform → (import path, adapter class attr, default fetch method)
_ADAPTERS = {
    "xhs": ("framework.adapters.xhs", "XHSAdapter", "fetch_feed"),
    "bilibili": ("framework.adapters.bilibili", "BilibiliAdapter", "fetch_popular"),
    "douyin": ("framework.adapters.douyin", "DouyinAdapter", "fetch_feed"),
    "kuaishou": ("framework.adapters.kuaishou", "KuaishouAdapter", "fetch_by_ids"),
}


def analyze(platform: str, *, limit: int = 20, db: str = "prism.db", **adapter_opts) -> Insights:
    """One call: pick the adapter, fetch `limit` items, store to the 5 tables, return Insights.

    platform     : 'xhs' | 'bilibili' | 'douyin' | 'kuaishou'.
    adapter_opts : forwarded to the adapter constructor / fetch method.
                   douyin → category_keywords=[...] (filter the feed by keyword)
                   kuaishou → ids=[vid,...] (seed-ID mode; guest discovery is blocked)
    """
    if platform not in _ADAPTERS:
        raise ValueError(f"unknown platform '{platform}'; available: {list(_ADAPTERS)}")
    # Split constructor kwargs from fetch kwargs: ids/category_keywords go to fetch; the rest to the constructor
    ctor_opts = {k: v for k, v in adapter_opts.items()
                 if k not in ("ids", "category_keywords")}
    fetch_opts: dict = {}
    if "ids" in adapter_opts:
        fetch_opts["ids"] = adapter_opts["ids"]
    if "category_keywords" in adapter_opts:
        ctor_opts["category_keywords"] = adapter_opts["category_keywords"]
    mod_path, cls_name, fetch_name = _ADAPTERS[platform]
    mod = __import__(mod_path, fromlist=[cls_name])
    adapter = getattr(mod, cls_name)(**ctor_opts)

    if fetch_name == "fetch_by_ids":
        records = getattr(adapter, fetch_name)(**fetch_opts)
    else:
        records = getattr(adapter, fetch_name)(limit=limit, **fetch_opts)

    store = Store(db)
    n = 0
    for entity, item, metrics, texts in records:
        store.upsert_entity(entity)
        store.upsert_item(item)
        store.add_metrics(metrics)
        for t in texts:
            store.add_text(t)
        n += 1
    store.close()
    print(f"  → stored {n} items ({platform})")
    return Insights(sqlite3.connect(db), platform)


class Insights:
    """Thin wrapper over a populated DB connection — the analysis lenses, scoped to one platform."""

    def __init__(self, con: sqlite3.Connection, platform: str):
        self.con = con
        self.platform = platform

    def collect_rate_ranking(self, top: int = 10):
        """Save-rate ranking (collect/like) — Prism's core content-value signal."""
        return xhs_insights.collect_rate_ranking(self.con, self.platform, top)

    def note_type_compare(self):
        """Average saves by content type (image vs. video, etc.)."""
        return xhs_insights.note_type_compare(self.con, self.platform)

    def topic_frequency(self, top: int = 10):
        """Most frequent topic tags."""
        return xhs_insights.topic_frequency(self.con, self.platform, top)

    def distribution(self, metric: str = "collect_count"):
        """Quantile distribution of a metric (head extremity / long-tail length)."""
        return quant.distribution(self.con, self.platform, metric, "item")

    def concentration(self, metric: str = "collect_count"):
        """Market concentration (HHI + head/mid/tail tiers) of a metric."""
        return quant.concentration(self.con, self.platform, metric, "item")

    def close(self):
        self.con.close()


def judge(
    db: str = "prism.db",
    card: str = "",
    *,
    platform: str = "xhs",
    limit: int | None = None,
    replay: str | None = None,
    record: str | None = None,
    model: str = "jev-latest",
):
    """One call: load a scorecard, judge stored content, write answers to `features`.

    card   : path to a scorecard YAML (see framework/config/card_xhs_content.yml).
    replay : path to a recording — replays it instead of calling the API. No key, no spend.
    record : path to append responses to, so a later run can replay them offline.

    Returns a RunSummary whose counts always reconcile: every input lands in
    exactly one of ok / partial / missing_input / error.

    Judging costs money on your own TypeSafe key. Prism never ships or proxies one.
    """
    from framework.analysis.judge import judge as _judge
    from framework.judging import JevProvider, ReplayProvider, load_card

    sc = load_card(card)
    store = Store(db)
    try:
        refs = _judgeable_refs(store, sc, platform, limit)
        provider = ReplayProvider(replay) if replay else JevProvider(record_to=record)
        return _judge(store, sc, provider, refs, model=model)
    finally:
        store.close()


def _judgeable_refs(store, sc, platform: str, limit: int | None):
    """`(platform, id)` pairs a card can be run over. Shared by the API and the CLI
    so `--dry-run` counts exactly what a real run would judge.

    `limit=0` means zero rows, and a negative limit is rejected. Testing the
    limit for truthiness would read 0 as "no limit", and SQLite treats a negative
    LIMIT as unlimited — either way a cautious `--limit 0` would bill for the
    whole table.
    """
    if limit is not None and limit < 0:
        raise ValueError(f"limit must be zero or positive, got {limit}")
    id_col = "item_id" if sc.scope == "item" else "entity_id"
    table = "items" if sc.scope == "item" else "entities"
    sql = f"SELECT {id_col} FROM {table} WHERE platform=? AND status='ok'"
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    return [(platform, r[0]) for r in store.con.execute(sql, (platform,))]


# ============================================================
# CLI — `prism demo` (offline) / `prism analyze <platform>` (live)
#       `prism judge …` (scorecard judgments)
# ============================================================

def _print_report(ins: Insights) -> None:
    print("① Collect-rate ranking (save/like — Prism's core signal):")
    for r in ins.collect_rate_ranking(top=5):
        raw = r.get("title") or ""
        title = raw if len(raw) <= 46 else raw[:45] + "…"
        print(f"   {r['collect_per_like']:>5}  save {r['collect']:>6} / like {r['like']:>6}   {title}")
    nt = ins.note_type_compare()
    if nt:
        print("\n② By content type (avg saves):")
        for r in nt:
            print(f"   {str(r['type'] or '-'):8} n={r['n']:<4} avg_save={r['avg_collect']}")
    d = ins.distribution("collect_count")
    if d:
        print(f"\n③ Save distribution: n={d['n']} median={d['median']:.0f} "
              f"p90={d['p90']:.0f} max={d['max']:.0f}")
    c = ins.concentration("collect_count")
    if c:
        print(f"④ Save concentration: HHI={c['HHI']} top3-share={c['top3_share']}")


def _print_judge_summary(s) -> None:
    """Coverage first, then the hole. A judge run that hides its failures is useless."""
    print(f"card {s.card}   model {s.model}")
    print(f"  ok {s.ok}   partial {s.partial}   missing_input {s.missing_input}   error {s.error}")
    print(f"  coverage {s.coverage:.1%} of {s.total}")
    if s.input_tokens:
        print(f"  tokens in {s.input_tokens} / out {s.output_tokens}")
    for e in s.errors[:5]:
        print(f"  ✗ {e}")
    if len(s.errors) > 5:
        print(f"  … and {len(s.errors) - 5} more errors")
    for lim in s.known_limitations:
        print(f"  ⚠ {' '.join(lim.split())}")


#: USD per input token, as published by TypeSafe ($0.042 per million).
_PRICE_PER_INPUT_TOKEN = 0.042 / 1_000_000

_CJK = re.compile(r"[　-鿿＀-￯]")


def _estimate_tokens(payload: str) -> int:
    """Rough input-token count for a request body.

    CJK and ASCII tokenize at very different rates, so counting characters with
    one divisor is wrong for at least one of them. Weights calibrated against a
    real Chinese run (18 413 chars → 17 709 billed tokens): this lands ~1% high,
    which is the direction an estimate should err for something that bills.
    """
    cjk = len(_CJK.findall(payload))
    return int(cjk * 1.6 + (len(payload) - cjk) / 4)


def _judge_dry_run(sc, store, refs) -> None:
    """Show exactly what would be sent, and what it would cost, before spending anything."""
    import json

    from framework.analysis.judge import project

    print(f"card {sc.feature_set}   {len(sc.questions)} question(s): {', '.join(sc.questions)}")
    print(f"required fields: {', '.join(sc.required) or '(none)'}\n")

    questions = sc.questions_api()
    est, ready, blocked = 0, 0, 0
    for platform, ref_id in refs:
        state = project(store, sc, platform, ref_id)
        if [f for f in sc.required if f not in state]:
            blocked += 1
            continue
        ready += 1
        # The exact body that would go on the wire — not a proxy for it.
        est += _estimate_tokens(json.dumps(
            {"state": state, "model": "jev-latest", "questions": questions},
            ensure_ascii=False,
        ))

    print(f"would judge  {ready} item(s)")
    print(f"would skip   {blocked} item(s) — required fields missing (recorded, not scored)")
    print(f"est. input   ~{est} tokens  ≈ ${est * _PRICE_PER_INPUT_TOKEN:.4f}"
          "   (estimate; your bill is what counts)")
    print("\nnothing was sent. drop --dry-run to run it.")


def main(argv: list[str] | None = None) -> None:
    import argparse
    import os

    p = argparse.ArgumentParser(prog="prism", description="Prism — platform-agnostic content research")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("demo", help="run the lenses on the bundled anonymized demo.db (offline, instant)")
    pa = sub.add_parser("analyze", help="fetch a live platform and analyze")
    pa.add_argument("platform", choices=list(_ADAPTERS))
    pa.add_argument("--limit", type=int, default=15)
    pa.add_argument("--profile", default=None, help="Chrome profile for cookie auto-read (xhs)")
    pa.add_argument("--ids", default=None, help="comma-separated video IDs for kuaishou seed mode")
    pa.add_argument("--cats", default=None,
                    help="comma-separated keywords to filter the douyin feed. Keywords are matched against Chinese captions, e.g. 火锅,探店 (hotpot, food review)")

    pj = sub.add_parser("judge", help="run a scorecard over stored content (needs your own TypeSafe key)")
    jsub = pj.add_subparsers(dest="jcmd")
    jv = jsub.add_parser("validate", help="check a scorecard is well-formed (offline, free)")
    jv.add_argument("card")
    jr = jsub.add_parser("run", help="judge stored content with a scorecard")
    jr.add_argument("--card", required=True, help="path to a scorecard YAML")
    jr.add_argument("--db", default="prism.db")
    jr.add_argument("--platform", default="xhs")
    jr.add_argument("--limit", type=int, default=None)
    jr.add_argument("--model", default="jev-latest")
    jr.add_argument("--dry-run", action="store_true",
                    help="show what would be sent and roughly what it would cost; send nothing")
    jr.add_argument("--replay", default=None,
                    help="replay a recording instead of calling the API (no key, no spend)")
    jr.add_argument("--record", default=None,
                    help="append responses here so a later run can --replay them")
    jp = jsub.add_parser("report", help="summarise judgments already stored")
    jp.add_argument("--card", required=True)
    jp.add_argument("--db", default="prism.db")
    jp.add_argument("--platform", default="xhs")

    args = p.parse_args(argv)
    if args.cmd == "demo":
        demo_db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "framework", "demo.db")
        print("Prism demo · bundled anonymized data\n")
        ins = Insights(sqlite3.connect(demo_db), "xhs")
        _print_report(ins)
        ins.close()
        print("\n✓ offline demo data. Live: prism analyze bilibili --limit 15")
    elif args.cmd == "analyze":
        opts: dict = {"chrome_profile": args.profile} if args.profile else {}
        if args.cats:
            opts["category_keywords"] = [c.strip() for c in args.cats.split(",") if c.strip()]
        if args.ids:
            opts["ids"] = [i.strip() for i in args.ids.split(",") if i.strip()]
        print(f"Fetching {args.platform} (limit={args.limit}) …\n")
        try:
            ins = analyze(args.platform, limit=args.limit, **opts)
        except Exception as e:
            print(f"✗ {args.platform} fetch failed: {e}")
            return
        _print_report(ins)
        ins.close()
    elif args.cmd == "judge":
        from framework.judging import ScorecardError, load_card
        from framework.judging.provider import ProviderError

        if args.jcmd == "validate":
            try:
                sc = load_card(args.card)
            except ScorecardError as e:
                print(f"✗ {e}")
                raise SystemExit(1) from None
            print(f"✓ {sc.feature_set}")
            print(f"  scope {sc.scope}   fields {', '.join(sc.fields)}")
            print(f"  required {', '.join(sc.required) or '(none)'}")
            for qid, q in sc.questions.items():
                n = len(q.criteria) if q.criteria else 0
                print(f"  {qid:<18} {q.type}" + (f" ({n} criteria)" if n else ""))
            if not sc.known_limitations:
                print("  ⚠ no known_limitations declared — has this card been tested on real data?")

        elif args.jcmd == "run":
            try:
                sc = load_card(args.card)
            except ScorecardError as e:
                print(f"✗ {e}")
                raise SystemExit(1) from None
            store = Store(args.db)
            refs = _judgeable_refs(store, sc, args.platform, args.limit)
            if not refs:
                print(f"no stored {sc.scope}s for platform {args.platform!r} in {args.db}")
                store.close()
                return
            if args.dry_run:
                _judge_dry_run(sc, store, refs)
                store.close()
                return
            store.close()
            try:
                summary = judge(args.db, args.card, platform=args.platform, limit=args.limit,
                                replay=args.replay, record=args.record, model=args.model)
            except ProviderError as e:
                print(f"✗ {e}")
                raise SystemExit(1) from None
            _print_judge_summary(summary)
            if summary.total and not (summary.ok + summary.partial):
                # Nothing was judged. Exit non-zero so a script or CI notices;
                # printing "coverage 0.0%" and returning success is how a broken
                # key or a stale replay tape goes unnoticed for a whole pipeline.
                raise SystemExit(1)

        elif args.jcmd == "report":
            from framework.analysis.judge import dimension_values

            try:
                sc = load_card(args.card)
            except ScorecardError as e:
                print(f"✗ {e}")
                raise SystemExit(1) from None
            store = Store(args.db)
            print(f"card {sc.feature_set}\n")
            for qid, q in sc.questions.items():
                vals = [v for _, v in dimension_values(store, args.platform, sc, qid)]
                if not vals:
                    print(f"{qid:<18} (no judgments stored)")
                    continue
                if q.type == "choice":
                    tally: dict[str, int] = {}
                    for v in vals:
                        tally[str(v)] = tally.get(str(v), 0) + 1
                    spread = "  ".join(f"{k} {n}" for k, n in
                                       sorted(tally.items(), key=lambda kv: -kv[1]))
                    print(f"{qid:<18} n={len(vals):<4} {spread}")
                else:
                    nums = sorted(float(v) for v in vals)
                    print(f"{qid:<18} n={len(nums):<4} min={nums[0]:.2f} "
                          f"median={nums[len(nums) // 2]:.2f} max={nums[-1]:.2f}")
            print("\nDimensions stay separate on purpose: weighting them into one score is a "
                  "policy call\nthat needs validating against real outcomes. Combine them in "
                  "your own code.")
        else:
            pj.print_help()
    else:
        p.print_help()


if __name__ == "__main__":
    main()
