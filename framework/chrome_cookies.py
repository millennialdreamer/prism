#!/usr/bin/env python3
"""
chrome_cookies.py — 从本机 Chrome profile 自动读 + 解密任意网站 cookies (macOS 便利层)

平台无关：任何 adapter 都能用 cookie_str(profile, domain, login_keys=...) 拿登录态。
- macOS 本机专用 (依赖 Keychain + Chrome 加密格式)；无本机 Keychain 时 →
  adapter 自动回退 cookies.json。
- 解密格式: Keychain "Chrome Safe Storage" 密码 → PBKDF2(salt='saltysalt', 1003 轮) →
  AES-128-CBC(iv=16空格)；cookie 前缀 'v10'；新版明文前 32 字节是域 SHA256，要跳过。

⚠️ 安全: 只读取，不落盘 cookie 明文; 临时 DB 用完即删。
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import tempfile

try:
    from Crypto.Cipher import AES
    from Crypto.Protocol.KDF import PBKDF2
    _HAS_CRYPTO = True
except ImportError:                       # pycryptodome 没装 → 本便利层不可用，回退 cookies.json
    _HAS_CRYPTO = False

# 常见 Chrome profile 名（供参考）
PROFILE_HINTS = {"Default": "default profile", "Profile 1": "secondary profile", "Profile 2": "another profile"}
_CHROME_DIR = "~/Library/Application Support/Google/Chrome"


def _chrome_key() -> bytes:
    """从 Keychain 取 Chrome Safe Storage 密码 → 派生 AES-128 key。首次会弹 Keychain 授权。"""
    pw = subprocess.check_output(
        ["security", "find-generic-password", "-s", "Chrome Safe Storage", "-w"]
    ).strip()
    return PBKDF2(pw, b"saltysalt", 16, count=1003)  # type: ignore[arg-type]  # pycryptodome 接受 bytes，stub 标注不准


def _decrypt(enc: bytes, key: bytes) -> str:
    """解密单个 cookie 的 encrypted_value。"""
    if not enc:
        return ""
    if enc[:3] == b"v10":
        enc = enc[3:]
    dec = AES.new(key, AES.MODE_CBC, b" " * 16).decrypt(enc)
    if not dec:                            # 空密文(如只剩 'v10' 前缀)，避免 dec[-1] IndexError
        return ""
    dec = dec[:-dec[-1]]                   # 去 PKCS7 padding
    try:
        return dec.decode("utf-8")        # 老格式: 直接是值
    except UnicodeDecodeError:
        return dec[32:].decode("utf-8", "ignore")   # 新版: 前 32 字节是域 hash


def read_cookies(profile: str = "Default", domain: str = "",
                 login_keys: tuple[str, ...] = ()) -> dict[str, str]:
    """读指定 Chrome profile 下某域名的 cookies → {name: value}。

    domain    : host_key 模糊匹配 (如 'xiaohongshu' / 'douyin')。
    login_keys: 非空时校验至少有一个登录关键 cookie，否则报错 (防误用没登录的号)。
                小红书 = ('web_session', 'a1')；抖音 = ('sessionid', 'sid_tt')。
    """
    if not _HAS_CRYPTO:
        raise RuntimeError("缺 pycryptodome，无法解密 Chrome cookies；pip install pycryptodome 或改用 cookies.json")
    key = _chrome_key()
    src = os.path.expanduser(f"{_CHROME_DIR}/{profile}/Cookies")
    if not os.path.exists(src):
        avail = [p for p in PROFILE_HINTS if os.path.exists(os.path.expanduser(f"{_CHROME_DIR}/{p}/Cookies"))]
        raise FileNotFoundError(f"Chrome profile cookies 不存在: {src}\n可用 profile: {avail}")
    fd, tmp = tempfile.mkstemp(suffix=".db")   # mkstemp 安全创建，避免 mktemp 竞态(TOCTOU)
    os.close(fd)
    con = None
    try:
        shutil.copy(src, tmp)                  # Chrome 运行时锁 Cookies，复制一份再读
        con = sqlite3.connect(tmp)
        rows = con.execute(
            "SELECT name, encrypted_value FROM cookies WHERE host_key LIKE ?",
            (f"%{domain}%",),
        ).fetchall()
        out = {n: _decrypt(v, key) for n, v in rows}
        if login_keys and not any(out.get(k) for k in login_keys):
            raise RuntimeError(
                f"profile '{profile}' 没有 {domain or '该域名'} 登录态(缺 {'/'.join(login_keys)})，换个 profile 或先登录")
        return out
    finally:
        if con is not None:                    # 显式 close: with sqlite3.connect 只管事务不关连接(经典陷阱)
            con.close()
        if os.path.exists(tmp):
            os.remove(tmp)


def cookie_str(profile: str = "Default", domain: str = "",
               login_keys: tuple[str, ...] = ()) -> str:
    """返回拼好的 Cookie header 字符串(供 adapter 直接塞进请求头)。"""
    return "; ".join(f"{k}={v}" for k, v in read_cookies(profile, domain, login_keys).items() if v)


if __name__ == "__main__":
    # 自检: 各 profile 对几个常见平台的登录态 (只报数量，不打印明文)
    checks = [("xiaohongshu", ("web_session", "a1")), ("douyin", ("sessionid", "sid_tt"))]
    print("=== Chrome 各 profile 登录态自检 ===")
    for prof in PROFILE_HINTS:
        for dom, lk in checks:
            try:
                ck = read_cookies(prof, dom)
                flag = "✓ 已登录" if any(ck.get(k) for k in lk) else "△ 无"
                print(f"  {prof:10} {dom:12} {len(ck):>3} cookie  {flag}")
            except Exception as e:
                print(f"  {prof:10} {dom:12} {str(e)[:40]}")
