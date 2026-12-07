"""Honeycrisp 桌面壳 —— 一个窗口：pywebview + 同进程里的 FastAPI（它也负责提供界面页面）。

启动顺序为了“看起来快”：
  1. 立刻开窗口，先显示一个本地的启动画面（不等任何东西）
  2. 后台线程启动 FastAPI（导入 + 起服务通常 1~2 秒）
  3. 后端能响应了，窗口切到真正的界面
打包时用 --windowed，没有黑色控制台窗口。
"""
from __future__ import annotations

import multiprocessing
import os
import subprocess
import sys

os.environ.setdefault("PYTHONUTF8", "1")
# --windowed 打包时没有控制台，sys.stdout / stderr 是 None，任何 print 都会崩：换成空设备
for _name in ("stdout", "stderr"):
    _stream = getattr(sys, _name)
    if _stream is None:
        setattr(sys, _name, open(os.devnull, "w", encoding="utf-8"))
    else:
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

multiprocessing.freeze_support()

import socket  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402
import urllib.request  # noqa: E402
from pathlib import Path  # noqa: E402

import webview  # noqa: E402


def _base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).parent


ROOT_DIR = _base_dir()
GUI_OUT_DIR = ROOT_DIR / "gui" / "out"
if (ROOT_DIR / "src").exists():
    sys.path.insert(0, str(ROOT_DIR / "src"))
elif (ROOT_DIR / "amdl").exists():
    sys.path.insert(0, str(ROOT_DIR))


def _free_port(start: int = 18000) -> int:
    for port in range(start, start + 200):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError("找不到可用的本机端口")


PORT = _free_port()
BACKEND_URL = f"http://127.0.0.1:{PORT}"
DEV = not (GUI_OUT_DIR / "index.html").exists()


SPLASH = """<!doctype html><html><head><meta charset="utf-8"><style>
html,body{margin:0;height:100%;background:#12151c;color:#e9e6e1;font-family:"Segoe UI Variable","Segoe UI","Microsoft YaHei UI",sans-serif}
@media (prefers-color-scheme: light){html,body{background:#f6f3ee;color:#2b2722}}
.c{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:18px}
.logo{width:72px;height:72px;filter:drop-shadow(0 12px 28px rgba(240,114,127,.30));animation:b 1.6s ease-in-out infinite}
.logo svg{width:72px;height:72px;display:block}
.t{font-size:15px;opacity:.75;letter-spacing:.02em}
.e{max-width:520px;text-align:center;font-size:13px;line-height:1.6;color:#f0727f;display:none}
@keyframes b{0%,100%{transform:scale(1)}50%{transform:scale(1.06)}}
</style></head><body><div class="c"><div class="logo"><svg viewBox="0 0 150 150"><defs><linearGradient id="g" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="150" y2="150"><stop offset="0" stop-color="#ef7480"/><stop offset="1" stop-color="#f39b86"/></linearGradient></defs><rect x="1" y="1" width="148" height="148" rx="34" fill="#fffdfa" stroke="#ebe5db" stroke-width="1.5"/><path d="M75 52 Q74 40 69 34" fill="none" stroke="#de5f6e" stroke-width="5" stroke-linecap="round"/><ellipse cx="59" cy="37" rx="12" ry="6" fill="#8fbe7e" transform="rotate(30 59 37)"/><path d="M75 52 C63 44 33 46 33 76 C33 104 53 126 65 124 C70 123 72 121 75 121 C78 121 80 123 85 124 C97 126 117 104 117 76 C117 46 87 44 75 52 Z" fill="url(#g)"/><circle cx="120" cy="80" r="14" fill="#fffdfa"/><line x1="75" y1="68" x2="75" y2="100" stroke="#fffdfa" stroke-width="7" stroke-linecap="round"/><polyline points="63,90 75,102 87,90" fill="none" stroke="#fffdfa" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/></svg></div>
<div class="t">Honeycrisp 正在启动…</div><div class="e" id="e"></div></div></body></html>"""


class JsApi:
    """前端通过 window.pywebview.api 调用"""

    def select_file(self, title: str = "选择文件", file_types: str = "*.txt") -> str:
        types = (f"({file_types})", "All files (*.*)") if file_types else ("All files (*.*)",)
        r = webview.windows[0].create_file_dialog(webview.OPEN_DIALOG, directory=str(Path.home()), file_types=types)
        return r[0] if r else ""

    def select_folder(self, title: str = "选择文件夹") -> str:
        r = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG, directory=str(Path.home()))
        return r[0] if r else ""

    def open_path(self, path: str) -> bool:
        p = Path(path)
        if not p.exists():
            return False
        try:
            if sys.platform == "win32":
                os.startfile(str(p))  # noqa: S606
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p)])
            return True
        except OSError:
            return False

    def open_url(self, url: str) -> bool:
        """外部链接用系统浏览器打开（窗口里点外链不会跳走）。"""
        if not url.startswith(("https://", "http://")):
            return False
        import webbrowser
        return webbrowser.open(url)


def run_backend() -> None:
    import uvicorn

    from amdl.server import app, mount_gui

    if not DEV:
        mount_gui(GUI_OUT_DIR)
    # log_config=None：不让 uvicorn 往（可能不存在的）控制台写日志；日志统一进 ~/.honeycrisp/logs
    config = uvicorn.Config(app, host="127.0.0.1", port=PORT, log_level="warning", log_config=None,
                            access_log=False)
    uvicorn.Server(config).run()


def wait_and_show(window) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        try:
            urllib.request.urlopen(f"{BACKEND_URL}/api/health", timeout=1)
            break
        except Exception:
            time.sleep(0.15)
    else:
        window.evaluate_js("document.getElementById('e').style.display='block';"
                           "document.getElementById('e').textContent='后台没有启动成功。"
                           "请查看 %USERPROFILE%\\\\.honeycrisp\\\\logs\\\\honeycrisp.log，或重新打开 Honeycrisp。'")
        return
    if DEV:
        window.load_url("http://127.0.0.1:3000")
        time.sleep(1.5)
        window.evaluate_js(f"localStorage.setItem('amdl_api_base','{BACKEND_URL}');location.reload()")
    else:
        window.load_url(BACKEND_URL + "/")


def main() -> None:
    threading.Thread(target=run_backend, daemon=True, name="honeycrisp-backend").start()
    window = webview.create_window(
        title="Honeycrisp",
        html=SPLASH,
        width=1180,
        height=800,
        min_size=(900, 600),
        background_color="#12151c",
        text_select=True,
        js_api=JsApi(),
    )
    def on_closed() -> None:
        # 关窗口时把 Honeycrisp 启动的 wrapper-manager（QEMU）一起关掉，不留后台进程
        try:
            from amdl.engine.local_instance import instance
            instance.stop()
        except Exception:
            pass

    window.events.closed += on_closed
    webview.start(wait_and_show, (window,), debug=("--debug" in sys.argv))


def install_wrapper_cli(zip_path: str) -> int:
    """安装程序调用：Honeycrisp.exe --install-wrapper <zip>。不开窗口，退出码 0 = 成功。"""
    try:
        from amdl.engine.local_instance import instance
        from amdl.logs import setup
        setup()
        instance.install(source=zip_path)
        return 0
    except Exception as e:  # 安装程序只看退出码，原因写进日志
        import logging
        logging.getLogger("honeycrisp").warning("安装程序安装解密服务失败：%s", e)
        return 1


if __name__ == "__main__":
    if "--install-wrapper" in sys.argv:
        i = sys.argv.index("--install-wrapper")
        sys.exit(install_wrapper_cli(sys.argv[i + 1]) if i + 1 < len(sys.argv) else 2)
    main()
