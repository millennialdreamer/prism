#!/usr/bin/env python3
"""
forecast.py — 预测引擎 (时间维度从"描述过去"进到"预测未来")

是 timeseries.py(描述性) 的预测层。方法论查证 2026, 用学术成熟方法, 不自己编:

  1. Szabo-Huberman (2010, CACM): 早期 log(播放) 与最终 log(播放) 高度线性相关,
     用线性回归从早期预测最终值。YouTube 需追踪 ~10 天才够准。
  2. Gompertz/Logistic 增长曲线: 拟合 S 形发展轨迹外推饱和值。
     ⚠️ 学术警告: 未到平台期的数据拟合饱和值不可靠。

⭐ 诚实边界 (反"虚假完成" — 预测不是算命):
  - 每个预测带 R² + 数据充分性检查, 不够就返回 insufficient/low-confidence。
  - Szabo-Huberman 需"早期+后期"配对训练集 (≥30 才标 reliable)。
  - data_readiness() 先体检: 当前数据够不够做预测, 不够如实说。

用法: 作为通用库 import — 函数走通用五表, 被 xhs 分析/用户脚本调用。
"""
from __future__ import annotations

import json
import math
import os
from datetime import datetime
from pathlib import Path

import numpy as np

DB = Path(__file__).resolve().parent.parent / "demo.db"


def _linreg(xs: list[float], ys: list[float]):
    """最小二乘线性回归 y = a*x + b, 返回 (a, b, r2)。纯 python 闭式解。"""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return None
    a = sum((xs[i] - mx) * (ys[i] - my) for i in range(n)) / sxx
    b = my - a * mx
    ss_tot = sum((y - my) ** 2 for y in ys)
    ss_res = sum((ys[i] - (a * xs[i] + b)) ** 2 for i in range(n))
    r2 = 1 - ss_res / ss_tot if ss_tot else 0.0
    return a, b, r2


# ============================================================
# Szabo-Huberman: 早期播放 → 最终播放 (log-linear)
# ============================================================

def szabo_huberman_fit(pairs: list[tuple[float, float]]) -> dict:
    """用 (早期播放, 最终播放) 配对拟合 log-linear 模型。
    reliable: 仅当 n≥30 且 r2≥0.7 才算可信 (否则结果仅供参考)。"""
    pairs = [(e, fin) for e, fin in pairs if e > 0 and fin > 0]
    if len(pairs) < 3:
        return {"error": "insufficient_data", "n": len(pairs),
                "note": "需 ≥3 配对拟合, ≥30 才可靠"}
    xs = [math.log(e) for e, _ in pairs]
    ys = [math.log(fin) for _, fin in pairs]
    a, b, r2 = _linreg(xs, ys)
    return {"a": a, "b": b, "r2": r2, "n": len(pairs),
            "reliable": len(pairs) >= 30 and r2 >= 0.7}


def szabo_huberman_predict(model: dict, early_views: float) -> dict:
    """用拟合模型从早期播放预测最终播放。"""
    if "a" not in model or early_views <= 0:
        return {"error": "bad_model_or_input"}
    pred = math.exp(model["a"] * math.log(early_views) + model["b"])
    return {"early": early_views, "predicted_final": round(pred),
            "confidence": "high" if model.get("reliable") else "low(数据不足,仅参考)",
            "model_r2": round(model["r2"], 3), "model_n": model["n"]}


# ============================================================
# 增长曲线 (发展曲线): Gompertz / Logistic
# 需单对象 ≥4 个时间点。非线性拟合需 scipy.optimize.curve_fit;
# 此处先给曲线函数 + 占位, 真拟合等数据积累后接 scipy (诚实: 不假装已实现拟合)。
# ============================================================

def gompertz(t: float, asymptote: float, b: float, c: float) -> float:
    """Gompertz: y = asymptote * exp(-b * exp(-c*t)) (病毒式内容前期快后期饱和)。"""
    return asymptote * math.exp(-b * math.exp(-c * t))


def logistic(t: float, asymptote: float, k: float, t0: float) -> float:
    """Logistic: y = asymptote / (1 + exp(-k*(t-t0))) (对称 S 曲线)。"""
    return asymptote / (1 + math.exp(-k * (t - t0)))


# ============================================================
# 数据体检: 当前数据够不够做预测
# ============================================================

def data_readiness(con, platform="youtube") -> dict:
    """诚实体检: 报告做预测的数据是否充分。"""
    # 有多少视频有 ≥2 个 view_count 快照 (纵向轨迹)
    multi = con.execute(
        "SELECT COUNT(*) FROM (SELECT ref_id FROM metrics WHERE platform=? "
        "AND scope='item' AND metric_name='view_count' "
        "GROUP BY ref_id HAVING COUNT(DISTINCT captured_at) >= 2)", (platform,)).fetchone()[0]
    span = con.execute(
        "SELECT MIN(captured_at), MAX(captured_at) FROM metrics WHERE platform=? "
        "AND scope='item' AND metric_name='view_count'", (platform,)).fetchone()
    return {
        "videos_with_trajectory": multi,
        "time_span": f"{(span[0] or '?')[:10]} → {(span[1] or '?')[:10]}",
        "szabo_huberman_ready": multi >= 30,          # 配对训练集够吗
        "curve_fit_ready": False,                      # 需单视频≥4点, 现在最多2点
        "verdict": ("可做初步预测" if multi >= 30 else
                    f"数据不足 (仅 {multi} 个视频有≥2快照, 需≥30; 曲线拟合需单视频≥4点)"),
    }


# ============================================================
# 特征预测模型 (横截面: 发布时特征 → 最终播放)
# backtesting 验证 holdout R²≈0.55。不需时序数据, 用现有全样本即训练。
# 回答"发这种视频大概能到什么量级", 不是单视频时序轨迹。
# ============================================================

_SEGS = ['zh', 'ko', 'ja', 'es']                              # en 为基准
_CATS = ['official', 'spicy', 'geo', 'repost', 'conspiracy']  # serious 为基准
FEATURE_NAMES = (['log_dur', 'log_subs', 'log_age', 'title_len', 'has_num', 'has_q', 'has_excl']
                 + ['lang_' + s for s in _SEGS] + ['cat_' + c for c in _CATS] + ['recency'])


def _feature_vector(dur, subs, age, title, seg, cat, recency=0.5):
    f = [math.log(dur), math.log(subs), math.log(age), len(title or ''),
         int(any(c.isdigit() for c in (title or ''))),
         int('?' in (title or '') or '？' in (title or '')),
         int('!' in (title or '') or '！' in (title or ''))]
    return f + [int(seg == s) for s in _SEGS] + [int(cat == c) for c in _CATS] + [recency]


def _embed_titles(titles):
    """取标题 embedding + 持久化 PCA 投影到 20 维 (消融验证 +0.05)。需本地 LLM 服务 + title_pca.npz。"""
    import urllib.request
    model = os.environ.get("PRISM_LLM_PRIMARY", "primary-model")
    out = []
    for i in range(0, len(titles), 64):
        body = json.dumps({"model": model, "input": titles[i:i + 64]}).encode()
        req = urllib.request.Request(
            os.environ.get("PRISM_LLM_BASE", "http://localhost:4000/v1") + "/embeddings", data=body,
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + os.environ.get("PRISM_LLM_KEY", "sk-x")})
        out.extend(d['embedding'] for d in
                   json.loads(urllib.request.urlopen(req, timeout=120).read())['data'])
    pca = np.load(Path(__file__).resolve().parent.parent / "data" / "title_pca.npz")
    return (np.array(out) - pca['mean']) @ pca['components'].T


def build_feature_matrix(con, platform="youtube", today=None, with_embedding=False):
    """从 DB 构造 (X, y, item_ids)。y=log(view_count)。含相对话题时效 (同 category 发布
    时机百分位);with_embedding=True 追加标题语义 20 维 (需本地 LLM 服务 + title_pca.npz)。"""
    import bisect
    from collections import defaultdict
    today = today or datetime.now()
    rows = con.execute("""
        SELECT i.item_id, i.title, i.published_at, i.meta_json, i.segment, i.category,
               i.entity_id, m.metric_value
        FROM items i JOIN metrics m ON m.platform=i.platform AND m.scope='item'
            AND m.ref_id=i.item_id AND m.metric_name='view_count'
        WHERE i.platform=? AND m.metric_value>0 AND i.published_at!='' GROUP BY i.item_id
    """, (platform,)).fetchall()
    subs_map = dict(con.execute(
        "SELECT ref_id, metric_value FROM metrics WHERE platform=? AND scope='entity' "
        "AND metric_name='subs'", (platform,)).fetchall())
    cat_ages, parsed = defaultdict(list), []
    for item_id, title, pub, meta, seg, cat, ent, views in rows:
        dur = (json.loads(meta or '{}').get('duration')) or 0
        subs = subs_map.get(ent, 0) or 0
        try:
            age = (today - datetime.strptime(pub[:8], "%Y%m%d")).days
        except Exception:
            continue
        if dur <= 0 or subs <= 0 or age <= 0:
            continue
        cat_ages[cat].append(age)
        parsed.append((item_id, title, dur, subs, age, seg, cat, views))
    for c in cat_ages:
        cat_ages[c].sort()
    X, y, ids, titles = [], [], [], []
    for item_id, title, dur, subs, age, seg, cat, views in parsed:
        arr = cat_ages[cat]
        rec = bisect.bisect_left(arr, age) / max(1, len(arr) - 1)   # 相对话题时效
        X.append(_feature_vector(dur, subs, age, title, seg, cat, rec))
        y.append(math.log(views))
        ids.append(item_id)
        titles.append(title or "")
    X = np.array(X, float)
    if with_embedding:
        X = np.column_stack([X, _embed_titles(titles)])
    return X, np.array(y, float), ids


def _r2(yt, yp):
    return 1 - ((yt - yp) ** 2).sum() / ((yt - yt.mean()) ** 2).sum()


def feature_backtest(con, platform="youtube", k=5, seed=42, with_embedding=False) -> dict:
    """K折交叉验证回测。⭐ 报 holdout R² (不是 train), 防自欺。overfit_gap 越小越稳。
    默认含话题时效 (R²≈0.58);with_embedding=True 加标题语义 → R²≈0.63 (需本地 LLM 服务)。"""
    X, y, _ = build_feature_matrix(con, platform, with_embedding=with_embedding)
    if len(y) < k * 10:
        return {"error": "insufficient_data", "n": len(y)}
    np.random.seed(seed)
    folds = np.array_split(np.random.permutation(len(y)), k)
    tr, te = [], []
    for i in range(k):
        tei = folds[i]
        tri = np.concatenate([folds[j] for j in range(k) if j != i])
        Xtr, ytr, Xte, yte = X[tri], y[tri], X[tei], y[tei]
        mu, sd = Xtr.mean(0), Xtr.std(0)
        sd[sd == 0] = 1
        Atr = np.column_stack([np.ones(len(Xtr)), (Xtr - mu) / sd])
        Ate = np.column_stack([np.ones(len(Xte)), (Xte - mu) / sd])
        beta, *_ = np.linalg.lstsq(Atr, ytr, rcond=None)
        tr.append(_r2(ytr, Atr @ beta))
        te.append(_r2(yte, Ate @ beta))
    return {"holdout_r2": round(float(np.mean(te)), 3), "train_r2": round(float(np.mean(tr)), 3),
            "holdout_std": round(float(np.std(te)), 3),
            "overfit_gap": round(float(np.mean(tr) - np.mean(te)), 3), "n": len(y), "k": k}


def feature_model_fit(con, platform="youtube") -> dict:
    """全样本拟合, 返回模型 dict 供 feature_predict 用 (含标准化系数 = 特征重要性)。"""
    X, y, _ = build_feature_matrix(con, platform)
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1
    A = np.column_stack([np.ones(len(X)), (X - mu) / sd])
    beta, *_ = np.linalg.lstsq(A, y, rcond=None)
    importance = sorted(zip(FEATURE_NAMES, beta[1:].tolist(), strict=True),
                        key=lambda t: abs(t[1]), reverse=True)
    return {"beta": beta.tolist(), "mu": mu.tolist(), "sd": sd.tolist(),
            "names": FEATURE_NAMES, "r2": round(float(_r2(y, A @ beta)), 3),
            "importance": importance}


def feature_predict(model, dur, subs, age, title, seg, cat) -> dict:
    """用拟合模型预测单视频最终播放 (发布时特征 → 预测 view)。"""
    f = np.array(_feature_vector(dur, subs, age, title, seg, cat), float)
    fs = (f - np.array(model["mu"])) / np.array(model["sd"])
    log_pred = model["beta"][0] + float(np.dot(model["beta"][1:], fs))
    return {"predicted_views": round(math.exp(log_pred)),
            "confidence": "模型 holdout 级 R²≈0.55 (剩余靠内容/运气)",
            "note": "横截面量级预测, 非精确值"}
