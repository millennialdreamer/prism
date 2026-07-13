#!/usr/bin/env python3
"""
sentiment.py — 情感分析 lens (评论 → 结构化情感 → features 表)

⭐ 选型依据：多模型真数据 bake-off (多语言样本, 写判分离评审):
    主跑用单模型统一刻度, 复核模型仅对高难样本(反讽/强度模糊)做第二意见。

⭐ 跨语言对比铁律：主跑用单模型统一刻度, 否则 "en 的 0.8 分" ≠ "zh 的 0.8 分",
   跨语言对比直接失真。复核只补"难样本第二意见", 不参与主刻度。

可信度: 情感判断属"模式识别 ★★★(中等)" — 适合趋势对比, 不当精确判决。

用法: 作为通用库 import — 函数走通用五表, 被 xhs 分析/用户脚本调用。
"""
from __future__ import annotations

import json
import os
import re
import urllib.request

from framework.store import Store

_BASE = os.environ.get("PRISM_LLM_BASE", "http://localhost:4000/v1")
ENDPOINT = _BASE + "/chat/completions"
PRIMARY = os.environ.get("PRISM_LLM_PRIMARY", "primary-model")
REVIEWER = os.environ.get("PRISM_LLM_REVIEWER", "reviewer-model")

_PROMPT_HEAD = (
    "你是多语言情感分析专家。对下列社媒评论逐条分析,只输出JSON数组,不要任何解释文字。\n"
    "每条字段: id(int), polarity(positive/negative/neutral), intensity(0.0-1.0), "
    "emotion(anger/support/mockery/sarcasm/doubt/joy/sadness/neutral 之一), "
    "toward, note(中文一句话理由,反讽或反语必须明确指出).\n\n评论:\n")


def _call(model: str, prompt: str, max_tokens: int = 4000) -> str:
    """调用 OpenAI 兼容 LLM 端点。max_tokens 给足防 thinking 吃空。"""
    body = json.dumps({"model": model, "messages": [{"role": "user", "content": prompt}],
                       "max_tokens": max_tokens, "temperature": 0}).encode()
    req = urllib.request.Request(ENDPOINT, data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer sk-x"})
    r = urllib.request.urlopen(req, timeout=280)
    return json.loads(r.read())["choices"][0]["message"].get("content") or ""


def _extract_json(raw: str) -> list:
    """从模型输出剥出 JSON 数组 (兼容 ```json 包裹)。"""
    m = re.search(r"\[\s*\{.*\}\s*\]", raw, re.DOTALL)
    if not m:
        return []
    try:
        return json.loads(m.group(0))
    except Exception:
        return []


def _fmt(rows) -> str:
    return "\n".join(f"[{j+1}]({r[3] or '?'}) {' '.join((r[2] or '').split())[:260]}"
                     for j, r in enumerate(rows))


def analyze(store: Store, platform: str, item_ids: list[str],
            batch: int = 8, escalate: bool = True) -> dict:
    """主跑批量 + (可选) 复核高难样本。

    落 features:
        feature_set='comment_sentiment'        source=<主模型>      (主判, scope='text')
        feature_set='comment_sentiment_review' source=<复核模型>    (高难复核, 第二意见)
    幂等: 重跑先删该评论旧情感特征。
    """
    qs = ",".join("?" * len(item_ids))
    rows = store.con.execute(
        f"SELECT id, ref_id, content, lang FROM texts "
        f"WHERE platform=? AND text_type='comment' AND ref_id IN ({qs}) "
        f"AND LENGTH(content) > 3",
        (platform, *item_ids)).fetchall()

    for tid, *_ in rows:
        store.con.execute(
            "DELETE FROM features WHERE platform=? AND scope='text' AND ref_id=? "
            "AND feature_set IN ('comment_sentiment','comment_sentiment_review')",
            (platform, str(tid)))

    stats = {"comments": len(rows), "analyzed": 0, "escalated": 0}
    for i in range(0, len(rows), batch):
        chunk = rows[i:i + batch]
        result = _extract_json(_call(PRIMARY, _PROMPT_HEAD + _fmt(chunk)))
        for j, r in enumerate(chunk):
            tid = r[0]
            rec = next((x for x in result if x.get("id") == j + 1), None)
            if not rec:
                continue
            store.add_feature(platform, "text", str(tid), "comment_sentiment",
                              rec, PRIMARY)
            stats["analyzed"] += 1
            if escalate:
                emo = rec.get("emotion")
                try:
                    inten = float(rec.get("intensity") or 0)
                except (TypeError, ValueError):
                    inten = 0.0
                if emo in ("sarcasm", "mockery") or 0.4 <= inten <= 0.6:
                    rev = _extract_json(_call(REVIEWER, _PROMPT_HEAD + _fmt([r]), 6000))
                    if rev:
                        store.add_feature(platform, "text", str(tid),
                                          "comment_sentiment_review", rev[0], REVIEWER)
                        stats["escalated"] += 1
    return stats


def distribution(store: Store, platform: str) -> dict:
    """情感分布汇总 (主判)。"""
    pol = dict(store.con.execute(
        "SELECT json_extract(feature_json,'$.polarity'), COUNT(*) FROM features "
        "WHERE platform=? AND feature_set='comment_sentiment' GROUP BY 1", (platform,)))
    emo = dict(store.con.execute(
        "SELECT json_extract(feature_json,'$.emotion'), COUNT(*) FROM features "
        "WHERE platform=? AND feature_set='comment_sentiment' GROUP BY 1 "
        "ORDER BY 2 DESC", (platform,)))
    return {"polarity": pol, "emotion": emo}
