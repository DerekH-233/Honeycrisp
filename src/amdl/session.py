"""共享的 Apple Music 客户端（按 cookies 路径 / 修改时间 / 语言缓存）。"""
from __future__ import annotations

import threading
from pathlib import Path

from amdl.apple import AppleMusicClient
from amdl.config_manager import load_config

_lock = threading.Lock()
_client: AppleMusicClient | None = None
_key: tuple | None = None


def get_client(cfg: dict | None = None) -> AppleMusicClient:
    global _client, _key
    cfg = cfg or load_config()
    cookies = cfg.get("cookies_path") or ""
    mtime = 0.0
    if cookies:
        try:
            mtime = Path(cookies).stat().st_mtime
        except OSError:
            cookies = ""
    key = (cookies, mtime, cfg.get("language") or "zh-Hans", (cfg.get("storefront") or "").lower())
    with _lock:
        if _client is None or key != _key:
            _client = AppleMusicClient(cookies or None, language=key[2], storefront=key[3] or None)
            _key = key
        return _client


def reset() -> None:
    global _client, _key
    with _lock:
        _client, _key = None, None
