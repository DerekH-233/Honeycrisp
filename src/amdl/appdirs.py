"""程序名和数据文件夹。

数据（设置、下载记录、日志、解密服务的账号数据）放在 ~/.honeycrisp。
旧版本（还叫 AMDL 时）用的是 ~/.amdl：第一次运行时整个搬过来，设置和下载记录都不会丢。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

APP_NAME = "Honeycrisp"
DATA_DIR = Path.home() / ".honeycrisp"
LEGACY_DIR = Path.home() / ".amdl"
DB_NAME = "honeycrisp.db"
LEGACY_DB_NAME = "amdl.db"
LOG_NAME = "honeycrisp.log"


def _fix_config(cfg_path: Path) -> None:
    """设置里记着旧文件夹路径的值，换成新文件夹；指向旧打包文件夹（AMDL-v…）的解密服务路径清空，让它自动找新的。"""
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    old, new = str(LEGACY_DIR), str(DATA_DIR)
    changed = False
    for k, v in list(data.items()):
        if isinstance(v, str) and old in v:
            data[k] = v.replace(old, new)
            changed = True
    launcher = data.get("local_launcher")
    if isinstance(launcher, str) and any(part.startswith("AMDL-v") for part in Path(launcher).parts):
        data["local_launcher"] = ""
        changed = True
    if changed:
        try:
            cfg_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass


def migrate() -> None:
    """把 ~/.amdl 搬到 ~/.honeycrisp（只在新文件夹还不存在时做一次）。失败也不影响启动。"""
    if os.environ.get("HONEYCRISP_NO_MIGRATE") or DATA_DIR.exists() or not LEGACY_DIR.is_dir():
        return
    try:
        try:
            LEGACY_DIR.rename(DATA_DIR)
        except OSError:  # 旧版还开着、文件被占用：复制一份，旧文件夹原样保留
            shutil.copytree(LEGACY_DIR, DATA_DIR)
        for suffix in ("", "-wal", "-shm"):
            src = DATA_DIR / (LEGACY_DB_NAME + suffix)
            if src.exists() and not (DATA_DIR / (DB_NAME + suffix)).exists():
                src.rename(DATA_DIR / (DB_NAME + suffix))
        _fix_config(DATA_DIR / "config.json")
    except Exception:
        pass


migrate()
