"""wrapper-manager（HTTP）+ 本机解密 这条路的离线测试。

假的 wrapper-manager：一个本地 HTTP 服务，实现 /status /m3u8 /key /lyrics /login（含双重认证）。
假的 temari：模板 JSON 里带一个 xor 值，decrypt_par 按它解密 —— 用来确认“哪个密钥用哪个模板”。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import test_engine as te  # noqa: E402
from amdl import backends  # noqa: E402
from amdl.engine import hls, mp4, quality as q  # noqa: E402
from amdl.engine.wrapper_http import WrapperHttp  # noqa: E402

KEY_CALLS: list[tuple[str, str]] = []


class FakeManager(BaseHTTPRequestHandler):
    logged_in = False
    pending_code = False

    def log_message(self, *a):
        pass

    def _send(self, code: int, data: dict | None = None, msg: str = "SUCCESS", http: int = 200):
        body = json.dumps({"code": code, "msg": msg, "data": data or {}}).encode()
        self.send_response(http)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        qs = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path == "/status":
            cls = FakeManager
            return self._send(0, {"status": "ok", "regions": ["cn"] if cls.logged_in else [],
                                  "clientCount": 1 if cls.logged_in else 0, "ready": cls.logged_in})
        if u.path == "/m3u8":
            return self._send(0, {"m3u8": "http://cdn/master.m3u8"})
        if u.path == "/key":
            KEY_CALLS.append((qs["adamId"], qs["uri"]))
            # 用 XOR 值代表“模板”；prefetch 和内容密钥用同一个值，正确性靠调用记录检查
            return self._send(0, {"xor": te.XOR, "adamId": qs["adamId"], "keyUri": qs["uri"]})
        if u.path == "/lyrics":
            return self._send(0, {"lyrics": "<tt/>"})
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/login":
            if body.get("code") == "123456":
                FakeManager.logged_in = True
                return self._send(0, {"loginId": "x"})
            if "code" in body:
                return self._send(-1, msg="bad code")
            return self._send(2, {"loginId": "x"}, msg="2fa code require")
        self.send_response(404)
        self.end_headers()


def _fake_temari():
    mod = types.ModuleType("temari")

    class Temari:
        def __init__(self, xor: int):
            self.xor = xor

        @classmethod
        def from_json(cls, body: str):
            return cls(json.loads(body)["xor"])

        def decrypt_par(self, samples):
            return [bytes(b ^ self.xor for b in s) for s in samples]

        def close(self):
            pass

    mod.Temari = Temari
    return mod


def _server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeManager)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_login_2fa_and_resolve():
    FakeManager.logged_in = False
    srv = _server()
    try:
        url = f"127.0.0.1:{srv.server_address[1]}"
        w = WrapperHttp(url)
        p = w.probe()
        assert p["online"] and p["manager"] and not p["ready"]
        cfg = {"decrypt_backend": "auto", "manager_url": url, "wrapper_host": "127.0.0.1",
               "wrapper_decrypt_port": 1, "wrapper_m3u8_port": 1}
        assert backends.resolve(cfg)["kind"] is None          # 没登录 → 不能用
        assert w.login("a@b.c", "pw") == {"need_code": True}  # 第一步：要验证码
        try:
            w.login("a@b.c", "pw", "000000")
            raise AssertionError("错误验证码应该失败")
        except Exception as e:
            assert "bad code" in str(e)
        assert w.login("a@b.c", "pw", "123456") == {"done": True}
        r = backends.resolve(cfg)
        assert r["kind"] == "manager" and r["region"] == "cn"
        assert w.m3u8("1") == "http://cdn/master.m3u8" and w.lyrics("1", "zh") == "<tt/>"
        assert WrapperHttp("127.0.0.1:1").probe()["online"] is False
    finally:
        srv.shutdown()


def test_http_backend_end_to_end():
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("skip: no ffmpeg")
        return
    from amdl.engine import fairplay

    sys.modules["temari"] = _fake_temari()
    srv = _server()
    KEY_CALLS.clear()
    try:
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            src = d / "src.mp4"
            subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=550:duration=4",
                            "-ac", "2", "-ar", "44100", "-c:a", "alac", "-frag_duration", "1000000",
                            "-movflags", "+frag_keyframe+empty_moov+default_base_moof", str(src)], check=True)
            data = src.read_bytes()
            boxes = list(mp4.iter_boxes(data, 0, len(data)))
            moov = next(b for b in boxes if b.type == b"moov")
            init = te._encrypt_init(bytearray(data[:moov.end]))
            segs, cur = [], None
            for b in boxes:
                if b.type == b"moof":
                    cur = bytearray(data[b.start:b.end])
                elif b.type == b"mdat" and cur is not None:
                    cur += data[b.start:b.end]
                    segs.append(te._encrypt_segment(cur))
                    cur = None
            enc = d / "enc.mp4"
            enc.write_bytes(bytes(init) + b"".join(bytes(s) for s in segs))
            lines = ["#EXTM3U", f'#EXT-X-MAP:URI="enc.mp4",BYTERANGE="{len(init)}@0"']
            pos = len(init)
            for i, s in enumerate(segs):
                key = te.PREFETCH if i == 0 else te.CONTENT_KEY
                lines.append(f'#EXT-X-KEY:METHOD=SAMPLE-AES,URI="{key}",KEYFORMAT="com.apple.streamingkeydelivery"')
                lines += ["#EXTINF:1.0,", f"#EXT-X-BYTERANGE:{len(s)}@{pos}", "enc.mp4"]
                pos += len(s)
            media = hls.parse_media("\n".join(lines), "http://cdn/prog.m3u8")
            orig_fetch = fairplay.fetch
            fairplay.fetch = lambda r: enc.read_bytes()[r.offset:r.offset + r.length]
            try:
                opts = fairplay.EngineOptions(output_path=d, temp_path=d, ffmpeg=ffmpeg,
                                              manager=WrapperHttp(f"127.0.0.1:{srv.server_address[1]}"))
                dl = fairplay.FairPlayDownloader(None, opts, q.QualityPolicy(), lambda e: None)
                out = d / "dec.mp4"
                from amdl.engine.alac import AlacReport
                dl._fetch_and_decrypt("1440857795", media, out, AlacReport(), 0)
                # 第二首歌：prefetch 模板应该复用，不再请求
                dl._fetch_and_decrypt("1440857796", media, d / "dec2.mp4", AlacReport(), 0)
            finally:
                fairplay.fetch = orig_fetch
            final = d / "final.m4a"
            fairplay._run_ffmpeg(ffmpeg, ["-i", str(out), "-map", "0:a:0", "-c", "copy", str(final)])
            assert te._pcm_md5(ffmpeg, final) == te._pcm_md5(ffmpeg, src)
            assert KEY_CALLS.count(("0", te.PREFETCH)) == 1, KEY_CALLS
            assert ("1440857795", te.CONTENT_KEY) in KEY_CALLS and ("1440857796", te.CONTENT_KEY) in KEY_CALLS
    finally:
        srv.shutdown()
        sys.modules.pop("temari", None)


if __name__ == "__main__":
    test_login_2fa_and_resolve()
    print("ok test_login_2fa_and_resolve")
    test_http_backend_end_to_end()
    print("ok test_http_backend_end_to_end")
