"""python -m amdl → 启动本地后端（FastAPI + WebSocket）。

说明：早期版本这里启动的是 amdl.interface（Flet/桌面的旧界面），
那个模块早已删除，所以 `python -m amdl` 会直接 ImportError。
现在改为启动后端服务；界面由 gui/ 构建出的静态页面提供（桌面壳见 desktop.py）。
"""
from __future__ import annotations

import os

os.environ.setdefault("PYTHONUTF8", "1")


def main() -> None:
    import uvicorn

    from amdl import __version__

    host = os.environ.get("HONEYCRISP_HOST", "127.0.0.1")
    port = int(os.environ.get("HONEYCRISP_PORT", "18000"))
    print(f"Honeycrisp v{__version__} backend: http://{host}:{port}  (API 文档: /docs)")
    uvicorn.run("amdl.server:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
