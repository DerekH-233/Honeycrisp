"""本机解密服务（wrapper-lite-qemu）的离线测试：安装、启动、控制台登录 + 验证码。

用一个假的 wrapper-lite-qemu.exe（Python 脚本）模拟真实启动器：
  --login user:pass  → 在“控制台”打印 "2FA code: "，从标准输入读验证码，对了就记下账号后退出
  否则               → 在 --host-port 上提供 /status（登录过就有 regions）
"""
from __future__ import annotations

import io
import os
import sys
import tempfile
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from amdl.engine import local_instance as li  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
# 假的 qemu-system-x86_64：按 Honeycrisp 传的参数模拟虚拟机（登录模式 / 服务模式）
import json, os, re, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
args = sys.argv[1:]
nic = args[args.index("-nic") + 1]
port = int(re.search(r"hostfwd=tcp:[^:]+:(\d+)-", nic).group(1))
drive = args[args.index("-drive") + 1]
state = re.search(r"file=([^,]+)", drive).group(1)
if "-fw_cfg" in args:
    f = args[args.index("-fw_cfg") + 1].split("file=", 1)[1]
    lines = open(f).read().split()
    user = lines[lines.index("--login") + 1].split(":", 1)[0]
    print("[init] wrapper-lite QEMU guest (custom args from file)", flush=True)
    print("[INFO] credentialHandler: {2FA: true}", flush=True)
    sys.stdout.write("2FA code: "); sys.stdout.flush()
    code = sys.stdin.readline().strip()
    if code == "123456":
        open(state, "w").write(user)
        print("[INFO] login successful", flush=True)
        print("[INFO] login complete, exiting", flush=True)
    else:
        print("[ERROR] auth error: code=-22", flush=True)
        print("[ERROR] login failed", flush=True)
    print("[init] lite exited, powering off...", flush=True)
    sys.exit(0)
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        logged = os.path.exists(state) and open(state).read().strip() != ""
        body = json.dumps({"code": 0, "msg": "SUCCESS", "data": {"regions": ["cn"] if logged else []}}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
print("[init] wrapper-lite QEMU guest booting...", flush=True)
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def _free_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _make_zip() -> bytes:
    buf = io.BytesIO()
    root = "wrapper-lite-qemu-windows-x86_64/"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(root + "wrapper-lite-qemu.exe", "launcher (Honeycrisp 不用它)")
        z.writestr(root + "qemu/bin/qemu-system-x86_64", FAKE)
        z.writestr(root + "qemu/vmlinuz-lite-qemu", "k")
        z.writestr(root + "qemu/lite-initramfs.cpio.gz", "i" * (2 * 1024 * 1024))
        z.writestr(root + "qemu/data.img", "")
    return buf.getvalue()


def test_install_login_cycle():
    if sys.platform == "win32":
        print("skip on windows (fake launcher is a shell script)")
        return
    payload = _make_zip()

    class Z(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Z)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    orig_url = li.LITE_ZIP_URL
    li.LITE_ZIP_URL = f"http://127.0.0.1:{srv.server_address[1]}/x.zip"
    inst = li.LocalInstance()
    try:
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            li.DATA_DIR = d / "home-data"
            li.VM_LOG = d / "vm.log"
            # 已有账号数据：重新安装时必须保留
            (d / "qemu").mkdir()
            (d / "qemu" / "data.img").write_text("")
            r = inst.install(d)
            exe = Path(r["launcher"])
            assert exe == d / "wrapper-lite-qemu.exe" and exe.exists() and (d / "qemu" / "bin").is_dir()
            os.chmod(d / "qemu" / "bin" / "qemu-system-x86_64", 0o755)
            assert li.flavor_of(str(exe)) == "lite" and li.default_port(str(exe)) == 12340

            port = _free_port()
            st = inst.start(str(exe), port, wait=20)
            assert st["state"] == "ready", st
            assert st["flavor"] == "lite"

            # 错误验证码 → 失败，并给出原因
            assert inst.lite_login(str(exe), "me@x.com", "pw", port, wait=20) == {"need_code": True}
            try:
                inst.lite_code("000000", wait=20)
                raise AssertionError("错误验证码应该失败")
            except li.LoginError as e:
                assert "拒绝" in str(e), e
            assert not (li.DATA_DIR / ".login-args").exists(), "密码参数文件应该已经删掉"

            # 正确验证码 → 服务重新启动，带上账号地区
            assert inst.lite_login(str(exe), "me@x.com", "pw", port, wait=20) == {"need_code": True}
            r = inst.lite_code("123456", wait=20)
            assert r["done"] and r["regions"] == ["cn"], r
            assert inst.status()["state"] == "ready"
            assert any("2FA code" in line for line in inst.output) and any("login complete" in l for l in inst.output)

            # 重新安装保留账号
            inst.stop()
            inst.install(d)
            assert (d / "qemu" / "data.img").read_text() == "me@x.com"
    finally:
        inst.stop()
        li.LITE_ZIP_URL = orig_url
        srv.shutdown()


if __name__ == "__main__":
    test_install_login_cycle()
    print("ok test_install_login_cycle")
