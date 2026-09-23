#!/usr/bin/env python3
"""第一阶段补充验证：给足上下文，能不能救回中文黑话失败？

严格 A/B 对照：
  A 组 = 只喂标题
  B 组 = 标题 + 正文
唯一变量是上下文多少；问题、标准答案、模型全部不变。

★ 标准答案的来历（这一点最关键）：
  第一版用的是「只看标题」定的标注，拿去量看了正文的 B 组 —— 尺子错了，作废。
  第二版我自己看正文重标，结果 7 处修改全部与 Jev 的 B 组答案吻合，
  无法自证不是看到答案后的自我合理化。
  第三版（当前）改用**独立模型盲标**：只给标题+正文，不给它看 Jev 的任何输出，
  它的标注即下方 GROUND_TRUTH。它标注时写了"存疑"的条目单独统计，不混进主指标。

密钥只在进程内使用，绝不打印、绝不写盘。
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

# 独立模型盲标结果（未见过 Jev 任何输出）。disputed=标注员自己标了"存疑"。
GROUND_TRUTH = {
    "6a560add": ("生活", "正面", False, True),   # 存疑：起飞可能是反讽
    "6a507169": ("体育", "正面", False, True),   # 存疑：嗑CP也可归娱乐
    "6a556e03": ("体育", "负面", True, True),    # 存疑：唱歌也可归娱乐
    "6a4476ed": ("其他", "负面", True, True),    # 存疑：无图无法排除玩笑
    "6a559043": ("生活", "中性", False, False),
    "6a44da37": ("穿搭", "中性", False, False),
    "6a54acf0": ("体育", "正面", True, True),    # 存疑：借裁判口吻打趣算不算吐槽
    "64a6ac35": ("影视", "正面", False, False),
    "6475b0d6": ("健身", "正面", False, False),
    "641f410a": ("娱乐", "中性", False, True),   # 存疑：礼服盘点也可归穿搭
    "63d9cd33": ("穿搭", "正面", False, False),
    "64250a7e": ("生活", "正面", False, True),   # 存疑：带每日穿搭标签
    "64426ca9": ("影视", "正面", False, False),
    "64c9f872": ("影视", "正面", True, False),
    "64ab6646": ("美妆", "正面", False, False),
}

QUESTIONS = {
    "domain": {
        "type": "choice",
        "instructions": "这条社交媒体帖子属于哪个内容领域？",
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
            "这条帖子表达的真实情感倾向是什么？"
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
        "instructions": (
            "作者在这条帖子里是否在吐槽、抱怨或表达不满？"
            "注意：一条帖子可以同时对A赞美且对B吐槽，只要存在吐槽成分就算。"
        ),
    },
}


def load_key() -> str:
    with open(CRED) as f:
        for line in f:
            m = re.match(r'\s*export\s+TYPESAFE_API_KEY="([^"]+)"', line)
            if m:
                return m.group(1)
    raise SystemExit("没在 credentials 里找到 TYPESAFE_API_KEY")


def ask(key: str, state: dict) -> dict:
    payload = {"state": state, "model": MODEL, "questions": QUESTIONS}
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
        return {"_error": f"HTTP {e.code}: {e.read().decode(errors='replace').replace(key, '***')[:200]}"}
    except Exception as e:
        return {"_error": f"{type(e).__name__}: {str(e).replace(key, '***')}"}


def grade(r: dict, truth: tuple) -> tuple | None:
    if "_error" in r:
        return None
    a = r["answers"]
    d, s = a["domain"]["choice"], a["sentiment"]["choice"]
    p = a["is_complaint"]["noul"]
    return (d, s, p, d == truth[0], s == truth[1], (p >= 0.5) == truth[2])


def main() -> None:
    key = load_key()
    con = sqlite3.connect(DB)
    rows = con.execute(
        "SELECT i.item_id, i.title, t.content FROM items i "
        "LEFT JOIN texts t ON t.platform='xhs' AND t.text_type='desc' AND t.ref_id = i.item_id "
        "WHERE i.platform='xhs' AND i.status='ok' AND i.title IS NOT NULL AND i.title != ''"
    ).fetchall()

    # clear = 标注员没标存疑的条目；all = 全部
    tally = {g: {sub: {k: 0 for k in ("domain", "sentiment", "is_complaint")}
                 for sub in ("clear", "all")} for g in ("A", "B")}
    n = {"clear": 0, "all": 0}
    tokens = {"A": 0, "B": 0}

    print(f"{'标题':<24} {'A组(仅标题)':<24} {'B组(标题+正文)':<24} 变化")
    print("─" * 94)

    for item_id, title, body in rows:
        short = item_id[:8]
        if short not in GROUND_TRUTH:
            continue
        truth = GROUND_TRUTH[short]
        disputed = truth[3]

        ra = ask(key, {"标题": title})
        rb = ask(key, {"标题": title, "正文": (body or "")[:1500]})
        ga, gb = grade(ra, truth), grade(rb, truth)
        if ga is None or gb is None:
            print(f"{title[:22]:<24} 请求失败")
            continue

        n["all"] += 1
        if not disputed:
            n["clear"] += 1
        tokens["A"] += ra.get("usage", {}).get("input_tokens", 0)
        tokens["B"] += rb.get("usage", {}).get("input_tokens", 0)
        for g, res in (("A", ga), ("B", gb)):
            for i, k in enumerate(("domain", "sentiment", "is_complaint")):
                tally[g]["all"][k] += res[3 + i]
                if not disputed:
                    tally[g]["clear"][k] += res[3 + i]

        a_ok, b_ok = sum(ga[3:]), sum(gb[3:])
        arrow = "↑" if b_ok > a_ok else ("↓" if b_ok < a_ok else "—")
        flag = "?" if disputed else " "
        fa = "".join("✓" if x else "✗" for x in ga[3:])
        fb = "".join("✓" if x else "✗" for x in gb[3:])
        print(f"{flag}{title[:21]:<23} {fa} {ga[0]:<4}/{ga[1]:<4}/{ga[2]:.2f}    "
              f"{fb} {gb[0]:<4}/{gb[1]:<4}/{gb[2]:.2f}    {arrow}")

    print("─" * 94)
    print("（? = 独立标注员自己标了「存疑」的条目，人工判断本身就有分歧）\n")

    for sub, label in (("clear", f"无争议 {n['clear']} 条"), ("all", f"全部 {n['all']} 条")):
        cnt = n[sub]
        if not cnt:
            continue
        print(f"【{label}】")
        print(f"  {'指标':<8} {'A组':<14} {'B组':<14} 增量")
        for k, zh in (("domain", "领域"), ("sentiment", "情感"), ("is_complaint", "吐槽")):
            a, b = tally["A"][sub][k], tally["B"][sub][k]
            print(f"  {zh:<8} {a}/{cnt} = {a/cnt*100:>3.0f}%   {b}/{cnt} = {b/cnt*100:>3.0f}%   {b-a:+d}")
        ta = sum(tally["A"][sub].values())
        tb = sum(tally["B"][sub].values())
        print(f"  {'合计':<8} {ta}/{cnt*3} = {ta/(cnt*3)*100:>3.0f}%   "
              f"{tb}/{cnt*3} = {tb/(cnt*3)*100:>3.0f}%   {tb-ta:+d}\n")

    cost = (tokens["A"] + tokens["B"]) / 1_000_000 * 0.042
    print(f"token: A组 {tokens['A']} / B组 {tokens['B']}"
          f"（正文使输入涨 {tokens['B']/max(tokens['A'],1):.1f} 倍）  成本 ≈ ${cost:.6f}")


if __name__ == "__main__":
    main()
