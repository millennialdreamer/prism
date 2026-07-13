#!/usr/bin/env python3
"""
compliance.py — 合规底座：数据脱敏 + 速率限制

经写判分离多轮评审：开源抓取须脱敏(《个人信息保护法》)+加盐哈希防彩虹表 / RateLimiter 跨天重置线程安全 / 区分"用户对象脱敏"vs"笔记内容保留"(desc/title 是分析核心不丢)。

抓取的【用户对象】入库前必过 scrub_user();笔记内容(title/desc/tags)不脱敏。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import random
import threading
import time
from datetime import date

from framework.exceptions import RateLimitError

# 盐：优先环境变量(跨运行一致，才能稳定去重)；未设置则用随机盐兜底。无盐会被彩虹表反推。
_salt_env = os.environ.get("XHS_ANON_SALT")
if _salt_env:
    _SALT = _salt_env.encode()
else:
    import secrets as _secrets, warnings as _warnings
    _SALT = _secrets.token_bytes(32)
    _warnings.warn("未设置 XHS_ANON_SALT，本次运行使用随机盐——脱敏仍不可逆，但跨运行 anon_id 不一致(去重会失效)。生产环境请设置固定 salt。", stacklevel=2)

# 仅对【用户对象】脱敏的敏感字段。
# ⚠️ 笔记内容字段(title/desc/tags/content)是分析核心，绝不列入。
USER_SENSITIVE_FIELDS = {
    "phone", "email", "ip", "ip_location", "ipLocation", "location_detail",
    "red_id", "redId", "avatar", "nickname", "name", "user_name",
    "gender", "birthday", "bio", "real_name", "id_card", "device_id",
    "guest_id", "session",
}
_ID_KEYS = ("user_id", "userId", "id", "red_id", "redId")


def anonymize_user_id(raw_id: str) -> str:
    """用户 ID 加盐 HMAC-SHA256 匿名化（防彩虹表反推，保留全长做去重）。"""
    if not raw_id:
        return ""
    return "xhs_" + hmac.new(_SALT, str(raw_id).encode("utf-8"), hashlib.sha256).hexdigest()


def scrub_user(user: dict) -> dict:
    """脱敏【用户对象】：丢敏感字段 + 原始 ID 哈希成 anon_id(原始 ID 不保留)。不用于笔记内容。"""
    out = {k: v for k, v in user.items() if k not in USER_SENSITIVE_FIELDS}
    for idk in _ID_KEYS:
        if user.get(idk):
            out["anon_id"] = anonymize_user_id(user[idk])
            break
    for idk in _ID_KEYS:        # 丢原始 ID，只留不可逆 anon_id（否则匿名化形同虚设）
        out.pop(idk, None)
    return out


class RateLimiter:
    """慢速率（降温 + 防反爬）：随机延迟 + 每日上限(跨天自动重置) + 线程安全。"""

    def __init__(self, lo: float = 3.0, hi: float = 6.0, daily_limit: int = 100):
        self.lo, self.hi, self.daily_limit = lo, hi, daily_limit
        self.count, self.day = 0, date.today()
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            if date.today() != self.day:          # 跨天重置
                self.count, self.day = 0, date.today()
            if self.count >= self.daily_limit:
                raise RateLimitError(f"已达每日抓取上限 {self.daily_limit}，防封停止")
            self.count += 1
        time.sleep(random.uniform(self.lo, self.hi))   # sleep 在锁外，不阻塞别的线程计数
