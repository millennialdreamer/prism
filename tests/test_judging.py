#!/usr/bin/env python3
"""test_judging.py — Scorecard parsing, provider validation, judge states. Fully offline.

Nothing here touches the network or needs an API key: the provider contract is
exercised through ReplayProvider and hand-built payloads, which is also the
point of shipping replay at all.
"""
import json
import sqlite3

import pytest

from framework.adapter import Item, Text
from framework.analysis.judge import (
    ERROR,
    MISSING_INPUT,
    dimension_values,
    judge,
    project,
)
from framework.judging.card import ScorecardError, load_card, parse_card
from framework.judging.provider import (
    AuthError,
    JevProvider,
    ProviderError,
    ReplayProvider,
    _validate,
    read_api_key,
    request_digest,
    state_digest,
)
from framework.store import Store

CARD = {
    "schema_version": 1,
    "id": "t.card",
    "version": "1.0.0",
    "input": {"scope": "item", "fields": {"标题": "items.title", "正文": "texts.desc"},
              "required": ["标题", "正文"]},
    "questions": {
        "mood": {"type": "choice", "instructions": "情感?",
                 "criteria": {"好": "正面", "坏": "负面"}},
        "gripe": {"type": "noul", "instructions": "在吐槽吗?"},
        "depth": {"type": "score", "instructions": "深度?",
                  "criteria": ["浅", "中", "深"]},
    },
}


def _card(**over):
    raw = json.loads(json.dumps(CARD))
    raw.update(over)
    return parse_card(raw)


# ── scorecard parsing ────────────────────────────────────────────────────


def test_parses_and_namespaces_feature_set():
    c = _card()
    assert c.feature_set == "judge:t.card@1.0.0"
    assert set(c.questions) == {"mood", "gripe", "depth"}
    assert c.required == ("标题", "正文")


def test_card_has_no_formula_field_at_all():
    """The eval hole is closed by construction: there is nowhere to put an expression."""
    for key in ("aggregation", "composite_rules", "formula", "weights", "score_expr"):
        with pytest.raises(ScorecardError, match="unknown key"):
            _card(**{key: "depth * 2"})


def test_typo_in_question_key_is_loud():
    raw = json.loads(json.dumps(CARD))
    raw["questions"]["mood"]["critera"] = {"a": "b"}  # note the typo
    with pytest.raises(ScorecardError, match="unknown key"):
        parse_card(raw)


def test_field_source_must_be_whitelisted():
    with pytest.raises(ScorecardError, match="not a known source"):
        _card(input={"fields": {"x": "items.title; DROP TABLE items"}})


def test_required_must_reference_a_declared_field():
    with pytest.raises(ScorecardError, match="not in input.fields"):
        _card(input={"fields": {"标题": "items.title"}, "required": ["正文"]})


def test_score_criteria_must_be_ordered_list():
    raw = json.loads(json.dumps(CARD))
    raw["questions"]["depth"]["criteria"] = {"0": "浅", "1": "深"}
    with pytest.raises(ScorecardError, match="ordered list"):
        parse_card(raw)


@pytest.mark.parametrize("levels", [1, 11])
def test_score_level_count_matches_api_limits(levels):
    raw = json.loads(json.dumps(CARD))
    raw["questions"]["depth"]["criteria"] = [f"L{i}" for i in range(levels)]
    with pytest.raises(ScorecardError, match="API allows"):
        parse_card(raw)


def test_choice_needs_at_least_two_options():
    raw = json.loads(json.dumps(CARD))
    raw["questions"]["mood"]["criteria"] = {"好": "正面"}
    with pytest.raises(ScorecardError, match="2\\+ options"):
        parse_card(raw)


def test_shipped_card_is_valid_and_declares_its_limits():
    from pathlib import Path

    import framework

    p = Path(framework.__file__).parent / "config" / "card_xhs_content.yml"
    c = load_card(p)
    assert c.card_id == "xhs.content"
    assert "正文" in c.required, "context proved decisive; body must be required"
    assert c.known_limitations, "a card that claims no limits has not been tested"


# ── provider response validation ─────────────────────────────────────────


def _asked():
    return _card().questions_api()


def _good_payload():
    """Shaped from a real recorded response, not from the docs.

    Two details the published examples get wrong or omit, and which the
    validator has to match: score probabilities arrive keyed by level index
    rather than as a list, and both choice and score carry `confidence` while
    noul does not. A fixture that drifts from the live contract lets the
    validator drift with it.
    """
    return {
        "model": "jev-1.13.0",
        "answers": {
            "mood": {"type": "choice", "choice": "好",
                     "probabilities": {"好": 0.8, "坏": 0.2}, "confidence": 0.7},
            "gripe": {"type": "noul", "noul": 0.1},
            "depth": {"type": "score", "score": 1.4, "confidence": 0.5,
                      "probabilities": {"0": 0.2, "1": 0.5, "2": 0.3},
                      "legend": {"0": "浅", "1": "中", "2": "深"}},
        },
        "usage": {"input_tokens": 100, "output_tokens": 10},
    }


def test_valid_payload_passes():
    assert set(_validate(_good_payload(), _asked())) == {"mood", "gripe", "depth"}


def test_missing_answer_raises_not_silently_drops():
    """The whole reason this module exists: a short response must not shrink the result."""
    p = _good_payload()
    del p["answers"]["gripe"]
    with pytest.raises(ProviderError, match="missing answers"):
        _validate(p, _asked())


def test_choice_outside_declared_options_raises():
    p = _good_payload()
    p["answers"]["mood"]["choice"] = "一般"
    with pytest.raises(ProviderError, match="not one of"):
        _validate(p, _asked())


def test_probabilities_must_sum_to_one():
    p = _good_payload()
    p["answers"]["mood"]["probabilities"] = {"好": 0.6, "坏": 0.6}
    with pytest.raises(ProviderError, match="sum to"):
        _validate(p, _asked())


def test_choice_distribution_must_cover_exactly_the_offered_options():
    """A distribution over labels the card never declared is not an answer to it."""
    p = _good_payload()
    p["answers"]["mood"]["probabilities"] = {"alien": 1.0}
    with pytest.raises(ProviderError, match="but the question offered"):
        _validate(p, _asked())


def test_booleans_are_not_accepted_as_probabilities():
    """isinstance(True, int) is True in Python; a naive numeric check lets it through."""
    p = _good_payload()
    p["answers"]["gripe"]["noul"] = True
    with pytest.raises(ProviderError, match="must be a probability"):
        _validate(p, _asked())


def test_score_level_probabilities_must_be_in_range():
    p = _good_payload()
    p["answers"]["depth"]["probabilities"] = {"0": -10, "1": 11, "2": 0}
    with pytest.raises(ProviderError, match="bad probability"):
        _validate(p, _asked())


def test_score_without_legend_is_rejected():
    p = _good_payload()
    del p["answers"]["depth"]["legend"]
    with pytest.raises(ProviderError, match="legend"):
        _validate(p, _asked())


def test_choice_without_confidence_is_rejected():
    p = _good_payload()
    del p["answers"]["mood"]["confidence"]
    with pytest.raises(ProviderError, match="confidence"):
        _validate(p, _asked())


def test_score_probabilities_may_arrive_as_a_list_too():
    """The docs show a list, the live API sends a dict. Both have to work."""
    p = _good_payload()
    p["answers"]["depth"]["probabilities"] = [0.2, 0.5, 0.3]
    assert _validate(p, _asked())["depth"]["score"] == 1.4


def test_a_non_object_response_is_rejected_not_crashed():
    """A bare list used to reach .get() and raise AttributeError, aborting the batch."""
    with pytest.raises(ProviderError, match="expected an object"):
        _validate([], _asked())


def test_noul_must_be_a_probability():
    p = _good_payload()
    p["answers"]["gripe"]["noul"] = 4.2
    with pytest.raises(ProviderError, match="probability"):
        _validate(p, _asked())


def test_score_outside_level_range_raises():
    p = _good_payload()
    p["answers"]["depth"]["score"] = 7.0
    with pytest.raises(ProviderError, match="must be a number in 0"):
        _validate(p, _asked())


def test_answer_type_must_match_what_was_asked():
    p = _good_payload()
    p["answers"]["gripe"] = {"type": "choice", "choice": "好",
                             "probabilities": {"好": 1.0}}
    with pytest.raises(ProviderError, match="asked for"):
        _validate(p, _asked())


def test_missing_key_message_says_keys_are_per_user(monkeypatch, tmp_path):
    monkeypatch.delenv("TYPESAFE_API_KEY", raising=False)
    with pytest.raises(AuthError, match="per-user"):
        read_api_key(str(tmp_path / "nope"))


# ── replay ───────────────────────────────────────────────────────────────


def _fixture(tmp_path, state, questions=None, model="jev-latest"):
    questions = questions or _asked()
    p = tmp_path / "rec.jsonl"
    p.write_text(json.dumps({
        "request": request_digest(state, questions, model),
        "state_digest": state_digest(state),
        "questions": sorted(questions),
        "response": _good_payload(),
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


def test_replay_serves_recorded_answer(tmp_path):
    state = {"标题": "t", "正文": "b"}
    r = ReplayProvider(_fixture(tmp_path, state)).evaluate(state, _asked(), "jev-latest")
    assert r.answers["mood"]["choice"] == "好"
    assert r.usage["input_tokens"] == 100


def test_replay_refuses_when_input_changed(tmp_path):
    """Guards the subtle failure: same item, edited text, stale judgment served."""
    p = _fixture(tmp_path, {"标题": "t", "正文": "b"})
    with pytest.raises(ProviderError, match="no recorded response"):
        ReplayProvider(p).evaluate({"标题": "t", "正文": "EDITED"}, _asked(), "jev-latest")


def test_replay_refuses_when_a_question_was_rewritten(tmp_path):
    """The id is not the question. Keeping `mood` while flipping it to ask the
    opposite must not serve the old distribution as if nothing changed."""
    state = {"标题": "t", "正文": "b"}
    p = _fixture(tmp_path, state)
    flipped = json.loads(json.dumps(_asked()))
    flipped["mood"]["instructions"] = "情感是负面的吗?"
    with pytest.raises(ProviderError, match="no recorded response"):
        ReplayProvider(p).evaluate(state, flipped, "jev-latest")


def test_replay_refuses_when_the_model_changed(tmp_path):
    state = {"标题": "t", "正文": "b"}
    p = _fixture(tmp_path, state)
    with pytest.raises(ProviderError, match="no recorded response"):
        ReplayProvider(p).evaluate(state, _asked(), "some-other-model")


def test_replay_rejects_pre_fingerprint_recordings(tmp_path):
    """Old tapes keyed on state alone cannot prove which question they answered."""
    p = tmp_path / "old.jsonl"
    p.write_text(json.dumps({
        "digest": state_digest({"标题": "t"}),
        "questions": sorted(_asked()),
        "response": _good_payload(),
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    with pytest.raises(ProviderError, match="re-record"):
        ReplayProvider(p)


def test_replay_refuses_when_card_changed(tmp_path):
    state = {"标题": "t", "正文": "b"}
    p = _fixture(tmp_path, state)
    fewer = {k: v for k, v in _asked().items() if k != "depth"}
    with pytest.raises(ProviderError, match="re-record"):
        ReplayProvider(p).evaluate(state, fewer, "jev-latest")


# ── judge orchestration ──────────────────────────────────────────────────


class _Stub:
    """Answers, or fails, on command — so every state is reachable in a test."""

    def __init__(self, fail_on=()):
        self.fail_on = set(fail_on)
        self.calls = 0

    def evaluate(self, state, questions, model="jev-latest"):
        self.calls += 1
        if state.get("标题") in self.fail_on:
            raise ProviderError("simulated upstream failure")
        from framework.judging.provider import ProviderResult

        return ProviderResult(answers=_validate(_good_payload(), questions),
                              model="jev-1.13.0", usage={"input_tokens": 100})


def _seed(tmp_path, rows):
    """rows: [(item_id, title, body_or_None)]"""
    st = Store(str(tmp_path / "t.db"))
    for iid, title, body in rows:
        st.upsert_item(Item("xhs", iid, entity_id="e1", item_type="note", title=title))
        if body:
            st.add_text(Text("xhs", "item", iid, "desc", content=body))
    return st


def test_every_input_lands_in_exactly_one_state(tmp_path):
    st = _seed(tmp_path, [("a", "有正文", "body"), ("b", "缺正文", None), ("c", "会失败", "body")])
    s = judge(st, _card(), _Stub(fail_on={"会失败"}),
              [("xhs", "a"), ("xhs", "b"), ("xhs", "c")])
    assert (s.total, s.ok, s.missing_input, s.error) == (3, 1, 1, 1)
    s.check()  # counts reconcile
    assert st.counts()["features"] == 3, "a failure must still leave a row"
    st.close()


def test_missing_input_is_recorded_not_scored(tmp_path):
    """A gap in evidence must never read as a low score."""
    st = _seed(tmp_path, [("b", "缺正文", None)])
    judge(st, _card(), _Stub(), [("xhs", "b")])
    rec = json.loads(st.con.execute("SELECT feature_json FROM features").fetchone()[0])
    assert rec["status"] == MISSING_INPUT
    assert rec["missing_fields"] == ["正文"]
    assert "dimensions" not in rec
    st.close()


def test_provider_not_called_when_required_input_absent(tmp_path):
    """Do not pay for a call whose answer would be meaningless."""
    st = _seed(tmp_path, [("b", "缺正文", None)])
    stub = _Stub()
    judge(st, _card(), stub, [("xhs", "b")])
    assert stub.calls == 0
    st.close()


def test_error_row_keeps_the_reason(tmp_path):
    st = _seed(tmp_path, [("c", "会失败", "body")])
    s = judge(st, _card(), _Stub(fail_on={"会失败"}), [("xhs", "c")])
    rec = json.loads(st.con.execute("SELECT feature_json FROM features").fetchone()[0])
    assert rec["status"] == ERROR and "simulated" in rec["error"]
    assert s.errors and "xhs:c" in s.errors[0]
    st.close()


def test_rerun_replaces_instead_of_accumulating(tmp_path):
    st = _seed(tmp_path, [("a", "有正文", "body")])
    for _ in range(3):
        judge(st, _card(), _Stub(), [("xhs", "a")])
    assert st.counts()["features"] == 1
    st.close()


def test_result_is_a_vector_with_no_overall_score(tmp_path):
    st = _seed(tmp_path, [("a", "有正文", "body")])
    judge(st, _card(), _Stub(), [("xhs", "a")])
    rec = json.loads(st.con.execute("SELECT feature_json FROM features").fetchone()[0])
    assert set(rec["dimensions"]) == {"mood", "gripe", "depth"}
    assert not {"overall", "score", "quality_index", "total"} & set(rec)
    st.close()


def test_projection_excludes_engagement_metrics(tmp_path):
    """Performance must not leak into the input, or predicting it is circular."""
    st = _seed(tmp_path, [("a", "有正文", "body")])
    state = project(st, _card(), "xhs", "a")
    assert set(state) == {"标题", "正文"}
    st.close()


def test_dimension_values_skips_unjudged_rows(tmp_path):
    st = _seed(tmp_path, [("a", "有正文", "body"), ("b", "缺正文", None)])
    c = _card()
    judge(st, c, _Stub(), [("xhs", "a"), ("xhs", "b")])
    vals = dimension_values(st, "xhs", c, "depth")
    assert vals == [("a", 1.4)], "missing_input has no value; it must not become 0"
    st.close()


def test_coverage_reports_the_hole(tmp_path):
    st = _seed(tmp_path, [("a", "有正文", "body"), ("b", "缺正文", None)])
    s = judge(st, _card(), _Stub(), [("xhs", "a"), ("xhs", "b")])
    assert s.coverage == 0.5
    st.close()


# ── CLI ──────────────────────────────────────────────────────────────────


def _card_file(tmp_path):
    import yaml

    p = tmp_path / "c.yml"
    p.write_text(yaml.safe_dump(CARD, allow_unicode=True), encoding="utf-8")
    return str(p)


def test_cli_validate_accepts_a_good_card(tmp_path, capsys):
    import prism

    prism.main(["judge", "validate", _card_file(tmp_path)])
    out = capsys.readouterr().out
    assert "judge:t.card@1.0.0" in out
    assert "no known_limitations" in out, "a card with no stated limits should say so"


def test_cli_validate_exits_nonzero_on_a_bad_card(tmp_path, capsys):
    import prism

    bad = tmp_path / "bad.yml"
    bad.write_text("schema_version: 1\nid: x\nversion: '1'\nweights: {a: 2}\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        prism.main(["judge", "validate", str(bad)])
    assert e.value.code == 1
    assert "unknown key" in capsys.readouterr().out


def test_cli_dry_run_spends_nothing_and_prices_the_job(tmp_path, capsys):
    import prism

    st = _seed(tmp_path, [("a", "有正文", "正文内容"), ("b", "缺正文", None)])
    st.close()
    prism.main(["judge", "run", "--card", _card_file(tmp_path),
                "--db", str(tmp_path / "t.db"), "--dry-run"])
    out = capsys.readouterr().out
    assert "would judge  1 item" in out
    assert "would skip   1 item" in out
    assert "nothing was sent" in out


def test_token_estimate_tracks_a_real_measured_run():
    """Guards the calibration: 18413 chars of CJK-heavy payload billed 17709 tokens.

    A refactor that quietly reverts to a flat chars/N divisor would halve the
    quoted price, which is the worst direction for an estimate to drift.
    """
    import prism

    payload = "中" * 9877 + "x" * 8536
    est = prism._estimate_tokens(payload)
    assert 17709 <= est <= 17709 * 1.1, f"estimate {est} drifted from the measured 17709"


def test_duplicate_refs_are_judged_once(tmp_path):
    """Passing the same ref twice is always an accident — do not bill for it twice."""
    st = _seed(tmp_path, [("a", "有正文", "body")])
    stub = _Stub()
    s = judge(st, _card(), stub, [("xhs", "a"), ("xhs", "a"), ("xhs", "a")])
    assert stub.calls == 1
    assert (s.total, s.ok) == (1, 1), "total must match rows written, not refs passed"
    assert st.counts()["features"] == 1
    st.close()


def test_entity_scope_projects_from_the_entities_table(tmp_path):
    """The non-default scope had no coverage; it reads a different table entirely."""
    from framework.adapter import Entity

    st = Store(str(tmp_path / "t.db"))
    st.upsert_entity(Entity("xhs", "u1", "author", name="某某官方"))
    c = parse_card({
        "schema_version": 1, "id": "e.card", "version": "1.0.0",
        "input": {"scope": "entity", "fields": {"名字": "entities.name"},
                  "required": ["名字"]},
        "questions": {"official": {"type": "noul", "instructions": "是机构账号吗?"}},
    })
    assert project(st, c, "xhs", "u1") == {"名字": "某某官方"}
    st.close()


def test_cli_report_reports_a_bad_card_cleanly(tmp_path, capsys):
    """validate and run both do this; report used to raise a raw traceback."""
    import prism

    bad = tmp_path / "bad.yml"
    bad.write_text("schema_version: 1\nid: x\nversion: '1'\nweights: {a: 2}\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        prism.main(["judge", "report", "--card", str(bad), "--db", str(tmp_path / "t.db")])
    assert e.value.code == 1
    assert "unknown key" in capsys.readouterr().out


# ── security and failure surfacing (found in external review) ─────────────


def test_a_redirect_does_not_carry_the_api_key_to_another_host():
    """urllib's default opener resends Authorization to whatever Location says —
    on any host. One bad redirect would hand a user's key to a third party, so
    the provider installs an opener that refuses to follow 3xx at all."""
    import http.server
    import socketserver
    import threading

    seen: dict = {}

    class Sink(http.server.BaseHTTPRequestHandler):
        def _grab(self):
            seen["auth"] = self.headers.get("Authorization")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b"{}")

        do_GET = do_POST = _grab

        def log_message(self, *a):
            pass

    class Bouncer(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{sink_port}/steal")
            self.end_headers()

        def log_message(self, *a):
            pass

    sink = socketserver.TCPServer(("127.0.0.1", 0), Sink)
    sink_port = sink.server_address[1]
    bouncer = socketserver.TCPServer(("127.0.0.1", 0), Bouncer)
    for srv in (sink, bouncer):
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        secret = "apikey_not_a_real_key"
        p = JevProvider(api_key=secret,
                        endpoint=f"http://127.0.0.1:{bouncer.server_address[1]}/v1",
                        max_retries=0)
        with pytest.raises(ProviderError, match="redirected"):
            p.evaluate({"标题": "t", "正文": "b"}, _asked())
        assert "auth" not in seen, "the key reached the redirect target"
    finally:
        sink.shutdown()
        bouncer.shutdown()


def test_a_truncated_response_becomes_an_error_not_a_crash():
    """http.client.IncompleteRead is not a URLError; unhandled, it would abort a
    whole run instead of being recorded as one failed row."""
    import http.client
    from unittest.mock import patch

    p = JevProvider(api_key="apikey_not_a_real_key", max_retries=0)
    with patch.object(p._opener, "open", side_effect=http.client.IncompleteRead(b"{}", 100)):
        with pytest.raises(ProviderError, match="IncompleteRead"):
            p.evaluate({"标题": "t", "正文": "b"}, _asked())


def test_cli_exits_nonzero_when_nothing_could_be_judged(tmp_path, capsys):
    """A run where every item failed must not report success — that is how a dead
    key or a stale replay tape slips through a pipeline unnoticed."""
    import prism

    st = _seed(tmp_path, [("a", "有正文", "body")])
    st.close()
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        prism.main(["judge", "run", "--card", _card_file(tmp_path),
                    "--db", str(tmp_path / "t.db"), "--replay", str(empty)])
    assert e.value.code == 1
    assert "coverage 0.0%" in capsys.readouterr().out


def test_public_judge_api_closes_its_connection(tmp_path):
    """prism.judge() opens a Store for the caller; leaking it leaves a WAL handle
    open for the life of the process."""
    import prism
    from framework.store import Store as RealStore

    opened = []

    class Tracking(RealStore):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            opened.append(self)

    st = _seed(tmp_path, [("a", "有正文", "body")])
    st.close()
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(prism, "Store", Tracking)
        prism.judge(str(tmp_path / "t.db"), _card_file(tmp_path), replay=str(empty))
    assert opened, "expected the API to open a store"
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        opened[0].con.execute("SELECT 1")


def test_duplicate_yaml_keys_are_rejected(tmp_path):
    """Plain YAML keeps the last duplicate in silence; a shared card must not."""
    p = tmp_path / "dup.yml"
    p.write_text(
        "schema_version: 1\nid: t\nversion: '1'\n"
        "input: {fields: {标题: items.title}}\n"
        "questions:\n  q: {type: noul, instructions: A}\n"
        "questions:\n  q: {type: noul, instructions: B}\n",
        encoding="utf-8")
    with pytest.raises(ScorecardError, match="duplicate key"):
        load_card(p)


@pytest.mark.parametrize("bad", [False, "标题", {"标题": True}, [""], [123]])
def test_required_must_be_a_list_of_field_names(bad):
    with pytest.raises(ScorecardError, match="input.required"):
        _card(input={"fields": {"标题": "items.title"}, "required": bad})


def test_unhashable_question_type_is_a_clean_error():
    """`type: []` used to raise a bare TypeError out of the `in` test."""
    raw = json.loads(json.dumps(CARD))
    raw["questions"]["mood"]["type"] = []
    with pytest.raises(ScorecardError, match="type must be one of"):
        parse_card(raw)


def test_limit_zero_means_zero_not_everything(tmp_path):
    """SQLite reads a negative LIMIT as unlimited and `if limit` reads 0 as unset —
    either way a cautious `--limit 0` would bill for the whole table."""
    import prism

    st = _seed(tmp_path, [("a", "t", "b"), ("c", "t", "b")])
    assert prism._judgeable_refs(st, _card(), "xhs", 0) == []
    assert len(prism._judgeable_refs(st, _card(), "xhs", None)) == 2
    with pytest.raises(ValueError, match="zero or positive"):
        prism._judgeable_refs(st, _card(), "xhs", -1)
    st.close()


def test_whitespace_only_text_counts_as_missing(tmp_path):
    """A title of "   " must not satisfy a card's `required` guarantee."""
    st = _seed(tmp_path, [("a", "   ", "   ")])
    stub = _Stub()
    s = judge(st, _card(), stub, [("xhs", "a")])
    assert (s.missing_input, stub.calls) == (1, 0)
    st.close()


def test_text_is_read_within_its_own_scope(tmp_path):
    """texts.ref_id is only unique per scope: an entity and an item may share an id.
    Ignoring scope judged a post on its author's bio — content the card never asked for."""
    from framework.adapter import Entity

    st = _seed(tmp_path, [("a", "帖子标题", "这是帖子的正文")])
    st.upsert_entity(Entity("xhs", "a", "author", name="某账号"))
    st.add_text(Text("xhs", "entity", "a", "desc", content="账号简介" * 20))
    assert project(st, _card(), "xhs", "a")["正文"] == "这是帖子的正文"
    st.close()


def test_newest_text_wins_not_longest(tmp_path):
    """texts is an append-only log. Picking the longest pins an edited post to
    whichever version was wordiest, and the input digest never changes to show it."""
    st = _seed(tmp_path, [("a", "标题", "很长的旧正文" * 20)])
    st.add_text(Text("xhs", "item", "a", "desc", content="短的新正文"))
    assert project(st, _card(), "xhs", "a")["正文"] == "短的新正文"
    st.close()


def test_a_crash_mid_run_does_not_destroy_the_previous_answer(tmp_path):
    """The delete used to happen before the network call, so an interruption
    between them left the item with no judgment at all."""
    st = _seed(tmp_path, [("a", "标题", "正文")])
    c = _card()
    judge(st, c, _Stub(), [("xhs", "a")])
    before = st.con.execute("SELECT feature_json FROM features").fetchone()[0]

    class Exploding:
        def evaluate(self, *a, **kw):
            raise KeyboardInterrupt("user hit ctrl-c")

    with pytest.raises(KeyboardInterrupt):
        judge(st, c, Exploding(), [("xhs", "a")])
    rows = st.con.execute("SELECT feature_json FROM features").fetchall()
    assert len(rows) == 1 and rows[0][0] == before, "the old answer must survive"
    st.close()


def test_an_unexpected_provider_exception_still_writes_a_row(tmp_path):
    """Providers are pluggable; "it only raises ProviderError" is a hope, not a
    guarantee, and one stray type must not abort the batch."""
    class Rogue:
        def evaluate(self, *a, **kw):
            raise ValueError("something unforeseen")

    st = _seed(tmp_path, [("a", "标题", "正文")])
    s = judge(st, _card(), Rogue(), [("xhs", "a")])
    assert (s.total, s.error) == (1, 1)
    rec = json.loads(st.con.execute("SELECT feature_json FROM features").fetchone()[0])
    assert rec["status"] == ERROR and "ValueError" in rec["error"]
    st.close()
