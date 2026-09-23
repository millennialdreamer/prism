#!/usr/bin/env python3
"""
judge.py — Scorecard judgments over the 5-table schema.

The lens that turns unstructured content into typed, per-dimension judgments
and files them under ``features``. Point it at a different scorecard and it
grades a different domain; the code does not move.

Two contracts worth stating plainly, because the lens this replaces broke both:

**Every input produces a row.** Each ref comes back as exactly one of four
states — ``ok`` / ``partial`` / ``missing_input`` / ``error`` — and all four are
written. The old sentiment lens regex-scraped JSON out of prose and returned
``[]`` when the regex missed, so failures vanished and coverage silently
dropped. Here a failure is a row that says what failed.

**Judgments stay a vector.** A card emits independent per-dimension answers and
nothing fuses them into an overall score. Weighting dimensions is a policy claim
("this is what good looks like") that has to be validated against real outcomes
before it means anything, and a single number destroys exactly the diagnostic
power needed to do that validation — you can no longer tell a bad dimension from
a bad weight. Combine in your own code, against your own data, deliberately.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from ..judging.card import Scorecard
from ..judging.provider import JudgeProvider, ProviderError, state_digest
from ..store import Store, now_iso

OK = "ok"
PARTIAL = "partial"
MISSING_INPUT = "missing_input"
ERROR = "error"


@dataclass
class RunSummary:
    """What happened. Counts always add up to `total` — that is the point."""

    card: str
    model: str
    total: int = 0
    ok: int = 0
    partial: int = 0
    missing_input: int = 0
    error: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    errors: list[str] = field(default_factory=list)
    known_limitations: tuple[str, ...] = ()

    @property
    def coverage(self) -> float:
        """Share of inputs that produced a usable judgment."""
        return (self.ok + self.partial) / self.total if self.total else 0.0

    def check(self) -> None:
        """Every input is accounted for. A mismatch is a bug in this module."""
        counted = self.ok + self.partial + self.missing_input + self.error
        if counted != self.total:
            raise AssertionError(
                f"judge lost {self.total - counted} of {self.total} inputs — "
                "every input must land in exactly one state"
            )

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["coverage"] = round(self.coverage, 4)
        return d


def _text_of(
    store: Store, platform: str, scope: str, ref_id: str, text_type: str
) -> str | None:
    """Most recent stored text of a kind for one object.

    ``scope`` is part of the identity, not decoration: ``texts.ref_id`` is only
    unique within a scope, so an entity and an item may share an id. Without it
    a post could be judged on its author's bio — content the card never asked
    for, quietly shipped to the API.

    Newest wins, ties broken by rowid. ``texts`` is an append-only snapshot log,
    so "longest" would pin an edited post to whichever version happened to be
    wordiest, and the input digest would never change to show it.
    """
    row = store.con.execute(
        "SELECT content FROM texts WHERE platform=? AND scope=? AND ref_id=? AND text_type=? "
        "AND content IS NOT NULL AND TRIM(content) != '' "
        "ORDER BY captured_at DESC, id DESC LIMIT 1",
        (platform, scope, ref_id, text_type),
    ).fetchone()
    return row[0] if row else None


def project(store: Store, card: Scorecard, platform: str, ref_id: str) -> dict[str, Any]:
    """Pull the card's declared fields out of the 5-table schema.

    Only fields the card names are read. Interaction metrics are never
    projected: the model must not see how a post performed, or any later
    check of "do these judgments predict performance" is circular.
    """
    table = "items" if card.scope == "item" else "entities"
    id_col = "item_id" if card.scope == "item" else "entity_id"
    cols = {src.split(".", 1)[1] for src in card.fields.values() if src.startswith(f"{table}.")}
    row: dict[str, Any] = {}
    if cols:
        ordered = sorted(cols)
        got = store.con.execute(
            f"SELECT {', '.join(ordered)} FROM {table} WHERE platform=? AND {id_col}=?",
            (platform, ref_id),
        ).fetchone()
        if got:
            row = dict(zip(ordered, got, strict=True))

    state: dict[str, Any] = {}
    for name, src in card.fields.items():
        tbl, col = src.split(".", 1)
        value = (
            _text_of(store, platform, card.scope, ref_id, col)
            if tbl == "texts"
            else row.get(col)
        )
        # Whitespace is not evidence: a title of "   " must count as absent, or a
        # card's `required` guarantee is satisfied by nothing at all.
        if value is None or (isinstance(value, str) and not value.strip()):
            continue
        state[name] = value
    return state


def judge(
    store: Store,
    card: Scorecard,
    provider: JudgeProvider,
    refs: Sequence[tuple[str, str]] | Iterable[tuple[str, str]],
    model: str = "jev-latest",
    replace: bool = True,
) -> RunSummary:
    """Run `card` over `refs` (pairs of ``(platform, ref_id)``) and store the answers.

    Idempotent when `replace` is True: a re-run drops this card's previous
    answers for the same refs first, so coverage numbers stay honest instead of
    accumulating duplicates.

    Duplicate refs are collapsed before anything is sent. Judging the same item
    twice in one run costs twice and leaves one row either way, so the duplicate
    is only ever an accidental bill.
    """
    refs = list(dict.fromkeys(refs))  # de-duplicate, first occurrence wins
    summary = RunSummary(
        card=card.feature_set, model=model, total=len(refs),
        known_limitations=card.known_limitations,
    )
    questions = card.questions_api()

    for platform, ref_id in refs:
        state = project(store, card, platform, ref_id)
        absent = [f for f in card.required if f not in state]
        record: dict[str, Any] = {
            "schema_version": 1,
            "card": card.feature_set,
            "judged_at": now_iso(),
        }

        if absent:
            # Not a low score and not a skip — a declared gap in the evidence.
            summary.missing_input += 1
            record |= {"status": MISSING_INPUT, "missing_fields": absent,
                       "available_fields": sorted(state)}
        else:
            record["input_digest"] = state_digest(state)
            record["input_fields"] = sorted(state)
            try:
                result = provider.evaluate(state, questions, model)
            except Exception as e:  # noqa: BLE001 — see below
                # Deliberately broad. Providers are pluggable, so "it only raises
                # ProviderError" is a hope, not a guarantee; one unexpected type
                # would abort the batch and leave this input with no row at all,
                # breaking the contract this whole module exists to keep.
                detail = str(e) if isinstance(e, ProviderError) else f"{type(e).__name__}: {e}"
                summary.error += 1
                summary.errors.append(f"{platform}:{ref_id}: {detail}")
                record |= {"status": ERROR, "error": detail}
            else:
                # Optional fields absent -> judged, on thinner evidence than designed.
                thin = [f for f in card.fields if f not in state]
                status = PARTIAL if thin else OK
                summary.ok += status == OK
                summary.partial += status == PARTIAL
                summary.input_tokens += result.usage.get("input_tokens", 0)
                summary.output_tokens += result.usage.get("output_tokens", 0)
                record |= {
                    "status": status,
                    "model": result.model,
                    "dimensions": {qid: dict(ans, status=OK)
                                   for qid, ans in result.answers.items()},
                    "latency_ms": result.latency_ms,
                }
                if thin:
                    record["thin_fields"] = thin

        # Swap old row for new in one write transaction, *after* the network call.
        # Deleting up front (as this used to) meant a crash or a Ctrl-C between
        # the delete and the insert destroyed the previous answer and wrote
        # nothing; two concurrent runs could also both delete, then both insert.
        # BEGIN IMMEDIATE takes the write lock for the whole swap.
        store.con.execute("BEGIN IMMEDIATE")
        try:
            if replace:
                store.con.execute(
                    "DELETE FROM features WHERE platform=? AND scope=? AND ref_id=? "
                    "AND feature_set=?",
                    (platform, card.scope, ref_id, card.feature_set),
                )
            store.add_feature(platform, card.scope, ref_id, card.feature_set, record, "judge")
            store.con.execute("COMMIT")
        except Exception:
            store.con.execute("ROLLBACK")
            raise

    summary.check()
    return summary


def dimension_values(
    store: Store, platform: str, card: Scorecard, qid: str
) -> list[tuple[str, float | str]]:
    """Pull one dimension out for analysis: ``[(ref_id, value), ...]``.

    Only ``ok``/``partial`` rows are returned — errors and missing input have no
    value to compare, and quietly coercing them to zero would be the same
    silent-drop bug wearing a different hat. Call `RunSummary.coverage` (or count
    rows) to see how much was left out.
    """
    q = card.questions.get(qid)
    if q is None:
        raise KeyError(f"card {card.card_id} has no question {qid!r}")
    key = {"choice": "choice", "noul": "noul", "score": "score"}[q.type]

    rows = store.con.execute(
        "SELECT ref_id, feature_json FROM features "
        "WHERE platform=? AND scope=? AND feature_set=?",
        (platform, card.scope, card.feature_set),
    ).fetchall()

    out: list[tuple[str, float | str]] = []
    for ref_id, blob in rows:
        rec = json.loads(blob)
        if rec.get("status") not in (OK, PARTIAL):
            continue
        dim = (rec.get("dimensions") or {}).get(qid)
        if dim and key in dim:
            out.append((ref_id, dim[key]))
    return out
