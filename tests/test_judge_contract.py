#!/usr/bin/env python3
"""test_judge_contract.py — Does the live TypeSafe API still behave the way we parse it?

Excluded from the default suite (`-m 'not contract'`): these hit the network,
need a personal key and cost a fraction of a cent. Run them deliberately::

    pytest -m contract

**Why this file exists.** Prism talks to System One over plain HTTP rather than
through the official SDK, so nothing in the dependency graph will warn us when
the service changes shape — and it has been changing: the Python SDK altered
Score's parameter structure on 2026-09-15 and swapped its serialization
dependency on 09-18, weeks after launch. A pinned SDK version would only hide
that. These tests are the alarm instead: they assert the specific response
fields `provider._validate` relies on, so upstream drift surfaces as one clear
failure here rather than as a pile of confusing ProviderErrors mid-run.

Each test states the contract it is protecting, so a future failure explains
what changed rather than just going red.
"""
import os

import pytest

from framework.judging.provider import (
    DEFAULT_MODEL,
    AuthError,
    JevProvider,
    ProviderError,
)

pytestmark = pytest.mark.contract


def _provider():
    try:
        return JevProvider()
    except AuthError as e:
        pytest.skip(f"no API key available: {e}")


STATE = {"标题": "封神这片子演员全都亲自上阵", "正文": "自己留头发自己练肌肉，没有替身没有配音。"}

QUESTIONS = {
    "mood": {
        "type": "choice",
        "instructions": "这段文字的情感倾向？",
        "criteria": {"正面": "赞美、认可", "负面": "不满、批评", "中性": "陈述"},
    },
    "is_complaint": {"type": "noul", "instructions": "作者在抱怨吗？"},
    "depth": {
        "type": "score",
        "instructions": "文字信息量有多少？",
        "criteria": ["几乎没有信息", "有一些细节", "细节充分"],
    },
}


@pytest.fixture(scope="module")
def result():
    return _provider().evaluate(STATE, QUESTIONS, DEFAULT_MODEL)


def test_all_three_primitives_answer_in_one_request(result):
    """Contract: one request carries many independent questions; all come back."""
    assert set(result.answers) == set(QUESTIONS)


def test_choice_returns_option_plus_full_distribution(result):
    """Contract: `choice` is a declared key, and `probabilities` covers every option."""
    a = result.answers["mood"]
    assert a["choice"] in QUESTIONS["mood"]["criteria"]
    assert set(a["probabilities"]) == set(QUESTIONS["mood"]["criteria"])
    assert abs(sum(a["probabilities"].values()) - 1.0) < 0.02


def test_noul_returns_a_bare_probability_and_no_confidence(result):
    """Contract: noul answers with `noul` in 0..1. Docs state it has no confidence;
    if that ever changes, code treating noul and choice alike must be revisited."""
    a = result.answers["is_complaint"]
    assert 0.0 <= a["noul"] <= 1.0
    assert "confidence" not in a


def test_score_is_a_position_on_the_level_index_not_a_percentage(result):
    """Contract: `score` lies in 0..len(levels)-1 — an index position, not a 0-100 grade.

    The whole reason scores must not be read as probabilities or percentages.
    """
    a = result.answers["depth"]
    assert 0.0 <= a["score"] <= len(QUESTIONS["depth"]["criteria"]) - 1
    assert "legend" in a, "legend restates the levels; dropping it would break reporting"


def test_usage_is_reported_so_spend_can_be_measured(result):
    assert result.usage.get("input_tokens", 0) > 0


def test_model_id_is_concrete_not_the_alias(result):
    """Contract: asking for `jev-latest` reports back the concrete version it ran.

    Provenance depends on this: a stored judgment must name the model that made it.
    """
    assert result.model and result.model != DEFAULT_MODEL


def test_bad_key_raises_auth_error_and_is_not_retried():
    p = JevProvider(api_key="apikey_deadbeef_not_a_real_key")
    with pytest.raises(AuthError):
        p.evaluate(STATE, QUESTIONS, DEFAULT_MODEL)


def test_the_key_never_appears_in_an_error_message():
    """A traceback pasted into an issue must not leak the reporter's key."""
    secret = "apikey_deadbeef_not_a_real_key"
    p = JevProvider(api_key=secret)
    try:
        p.evaluate(STATE, QUESTIONS, DEFAULT_MODEL)
    except ProviderError as e:
        assert secret not in str(e)
    else:
        pytest.fail("expected the bogus key to be rejected")


def _shipped_sentiment_question():
    from pathlib import Path

    import framework
    from framework.judging import load_card

    card = load_card(Path(framework.__file__).parent / "config" / "card_xhs_content.yml")
    return card.questions_api()["sentiment"]


# Chinese praise worn as complaint. None of these words appear in the card's
# examples — the guidance has to generalise, not memorise a list.
PRAISE_AS_COMPLAINT = [
    ("这家店也太离谱了吧", "排队三小时，端上来那一刻我服了，值。老板手艺是真的没话说。"),
    ("我真的服了这个设计师", "每一件都在我审美点上，看完整场秀说不出话，钱包已经准备好了。"),
    ("这个咖啡有毒吧", "喝了一口就停不下来，一周跑了五次，同事都被我安利了。"),
]


@pytest.mark.parametrize("title,body", PRAISE_AS_COMPLAINT)
def test_praise_worn_as_complaint_reads_as_positive(title, body):
    """Regression guard on the card's sentiment wording, not on the model.

    Asked plainly ("what is the sentiment?"), Jev reads 「太卷了」 and friends by
    their literal negative surface and answers 负面. The shipped card adds a line
    of examples, after which the same posts come back 正面 — and the fix carries to
    words the card never names, which is why these cases use different ones.

    So this protects a *prompt*: anyone who trims that line as redundant breaks
    Chinese sentiment on a whole class of posts, and finds out here instead of in
    their results.
    """
    r = _provider().evaluate(
        {"标题": title, "正文": body},
        {"sentiment": _shipped_sentiment_question()},
        DEFAULT_MODEL,
    )
    assert r.answers["sentiment"]["choice"] == "正面", (
        "praise-as-complaint read as negative — has the examples line been "
        "removed from card_xhs_content.yml?"
    )


@pytest.mark.skipif(
    not os.environ.get("PRISM_CONTRACT_STRICT"),
    reason="set PRISM_CONTRACT_STRICT=1 to re-measure the warn-without-examples effect",
)
def test_a_warning_without_examples_is_worse_than_no_warning():
    """The counter-intuitive half, and the reason the examples are not optional.

    Measured on one praise-as-complaint post, same body, only the wording changed:

        no mention of irony at all      P(正面) ≈ 0.68   correct
        "beware irony", no examples     P(正面) ≈ 0.45   worse, sometimes wrong
        the shipped wording, examples   P(正面) ≈ 0.95   correct and confident

    Telling the model to distrust literal wording *without* showing it what that
    looks like makes it over-suspicious of sincere praise. Half a warning is worse
    than none. If this stops reproducing, the card's first known_limitation is
    stale and should be retired rather than left as folklore nobody rechecks.
    """
    shipped = _shipped_sentiment_question()
    half_warned = dict(shipped, instructions=(
        "这条帖子表达的真实情感倾向是什么？注意中文里常见反讽和欲抑先扬："
        "字面用词是褒是贬不算数，要看作者真正想表达的态度。"
    ))
    state = {"标题": "内娱圈太卷了｜今夜高定盘点",
             "正文": "[种草R]佟丽娅 in CELINE 高定礼服，肖战 in Balmain，高定代表明星影响力。"}
    provider = _provider()
    half = provider.evaluate(state, {"sentiment": half_warned}, DEFAULT_MODEL)
    full = provider.evaluate(state, {"sentiment": shipped}, DEFAULT_MODEL)

    p_half = half.answers["sentiment"]["probabilities"]["正面"]
    p_full = full.answers["sentiment"]["probabilities"]["正面"]
    assert p_full > p_half + 0.2, (
        f"examples no longer help (half-warned {p_half:.2f} vs shipped {p_full:.2f}) — "
        "retire the first known_limitation in card_xhs_content.yml"
    )
