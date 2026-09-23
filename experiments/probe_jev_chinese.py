#!/usr/bin/env python3
"""第一阶段探针：Jev 到底读不读得懂中文？

设计原则：
  1. 人工预判先冻结在 EXPECTED 里，再去调 API —— 防止看到结果后自我合理化。
  2. 只用真实数据（prism.db 里的小红书标题），不造样本。
  3. 重点考反讽/吐槽类标题：靠关键词匹配的模型必然栽。
  4. 密钥只在进程内使用，绝不打印、绝不写盘。

这不是产品代码，是一次性判断"这条路走不走得通"的探针。
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.error
import urllib.request

CRED = os.path.expanduser("~/.config/typesafe/credentials")
DB = os.path.expanduser("~/projects/prism/prism.db")
ENDPOINT = "https://api.typesafe.ai/v1/systemone"
MODEL = "jev-latest"

# ── 人工预判（调 API 之前写死，不许事后改）─────────────────────
# 格式: item_id 前8位 -> (领域, 情感, 是否吐槽)
# ★ 标记的是关键测试点：字面意思和真实含义相反，必须真懂中文语境才判得对
EXPECTED = {
    "6a560add": ("生活", "正面", False),
    "6a507169": ("体育", "正面", False),
    "6a556e03": ("娱乐", "负面", True),   # ★ 三个"不"字，实为差评
    "6a4476ed": ("娱乐", "负面", True),   # ★ "版权是谁的"=吐槽撞脸/整容脸
    "6a559043": ("其他", "中性", False),
    "6a44da37": ("其他", "中性", False),
    "6a54acf0": ("体育", "负面", True),   # ★ 拟人化调侃裁判
    "64a6ac35": ("影视", "负面", True),   # ★ "打包了多少演员"=吐槽班底重复
    "6475b0d6": ("健身", "正面", False),
    "641f410a": ("娱乐", "中性", False),
    "63d9cd33": ("穿搭", "正面", False),
    "64250a7e": ("健身", "正面", False),
    "64426ca9": ("影视", "正面", False),
    "64c9f872": ("影视", "负面", True),
    "64ab6646": ("美妆", "正面", False),
}
KEY_CASES = {"6a556e03", "6a4476ed", "6a54acf0", "64a6ac35"}

QUESTIONS = {
    "domain": {
        "type": "choice",
        "instructions": "这条社交媒体帖子的标题属于哪个内容领域？",
        "criteria": {
            "穿搭": "服装搭配、买衣服、风格穿搭",
            "美妆": "化妆、护肤、美甲、发型",
            "健身": "运动、身材管理、减肥塑形",
            "体育": "足球篮球等竞技体育、运动员、比赛",
            "影视": "电影、电视剧、剧情、演员表演",
            "娱乐": "明星八卦、颁奖红毯、综艺、饭圈",
            "生活": "日常生活、新闻时事、居住工作",
            "其他": "以上都不属于，或信息不足无法判断",
        },
    },
    "sentiment": {
        "type": "choice",
        "instructions": (
            "这条标题表达的真实情感倾向是什么？"
            "注意中文里常见反讽和欲抑先扬：字面用词是褒是贬不算数，要看作者真正想表达的态度。"
        ),
        "criteria": {
            "正面": "赞美、喜爱、兴奋、推荐",
            "负面": "不满、吐槽、失望、嘲讽",
            "中性": "陈述、提问、无明显情感倾向",
        },
    },
    "is_complaint": {
        "type": "noul",
        "instructions": "作者在这条标题里是否在吐槽、抱怨或表达不满？",
    },
    "needs_image": {
        "type": "score",
        "instructions": "只读这条标题、不看配图的情况下，读者能理解帖子在讲什么吗？",
        "criteria": [
            "完全看不懂，必须看图才知道在说什么",
            "大致知道话题，但关键信息缺失",
            "标题已经把事情说清楚了",
        ],
    },
}


def load_key() -> str:
    with open(CRED) as f:
        for line in f:
            m = re.match(r'\s*export\s+TYPESAFE_API_KEY="([^"]+)"', line)
            if m:
                return m.group(1)
    raise SystemExit("没在 credentials 里找到 TYPESAFE_API_KEY")


def ask(key: str, title: str) -> dict:
    payload = {"state": {"标题": title}, "model": MODEL, "questions": QUESTIONS}
    req = urllib.request.Request(
        ENDPOINT,
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace").replace(key, "***")
        return {"_error": f"HTTP {e.code}: {body[:300]}"}
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {str(e).replace(key, '***')}"}


def main() -> None:
    key = load_key()
    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT item_id, title FROM items "
        "WHERE platform='xhs' AND status='ok' AND title IS NOT NULL AND title != ''"
    ).fetchall()

    hits = {"domain": 0, "sentiment": 0, "is_complaint": 0}
    total = 0
    key_case_results = []
    tokens = 0

    print(f"{'标题':<28} {'领域':<12} {'情感':<12} {'吐槽概率':<10} {'自明度'}")
    print("─" * 88)

    for item_id, title in rows:
        short = item_id[:8]
        if short not in EXPECTED:
            continue
        exp_domain, exp_sent, exp_complaint = EXPECTED[short]

        r = ask(key, title)
        if "_error" in r:
            print(f"{title[:26]:<28} 请求失败: {r['_error']}")
            continue

        a = r["answers"]
        got_domain = a["domain"]["choice"]
        got_sent = a["sentiment"]["choice"]
        p_complaint = a["is_complaint"]["noul"]
        got_complaint = p_complaint >= 0.5
        self_evident = a["needs_image"]["score"]
        tokens += r.get("usage", {}).get("input_tokens", 0)

        total += 1
        ok_d = got_domain == exp_domain
        ok_s = got_sent == exp_sent
        ok_c = got_complaint == exp_complaint
        hits["domain"] += ok_d
        hits["sentiment"] += ok_s
        hits["is_complaint"] += ok_c

        star = "★" if short in KEY_CASES else " "

        def mark(ok: bool) -> str:
            return "✓" if ok else "✗"

        print(
            f"{star}{title[:25]:<27} "
            f"{mark(ok_d)}{got_domain:<10} "
            f"{mark(ok_s)}{got_sent:<10} "
            f"{mark(ok_c)}{p_complaint:<8.2f} "
            f"{self_evident:.1f}"
        )
        if short in KEY_CASES:
            key_case_results.append((title, exp_sent, got_sent, ok_s, p_complaint))

    print("─" * 88)
    print(f"\n样本 {total} 条（★=反讽/吐槽类关键测试点）")
    for k, label in [("domain", "领域判断"), ("sentiment", "情感倾向"), ("is_complaint", "是否吐槽")]:
        pct = hits[k] / total * 100 if total else 0
        print(f"  {label}: {hits[k]}/{total} = {pct:.0f}%")

    print("\n★ 关键测试点（字面与真意相反，考的是中文语境理解）：")
    kc_hit = 0
    for title, exp, got, ok, p in key_case_results:
        kc_hit += ok
        print(f"  {'✓' if ok else '✗'} 「{title}」 预判={exp} 实际={got} 吐槽概率={p:.2f}")
    if key_case_results:
        print(f"  关键点命中: {kc_hit}/{len(key_case_results)}")

    cost = tokens / 1_000_000 * 0.042
    print(f"\n本次消耗 {tokens} input tokens ≈ ${cost:.6f}")


if __name__ == "__main__":
    main()
