"""任务流程集成测试：TaskManager → 展开专辑 → FairPlay 下载 → 逐曲事件。

不连网：假的 Apple 客户端、假的 CDN（本地加密文件）、假的 wrapper（tests/test_engine.py 里那个）。
"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import test_engine as te  # noqa: E402
from amdl import config_manager, db  # noqa: E402
from amdl import task_manager as tm  # noqa: E402
from amdl.engine import fairplay, hls, mp4  # noqa: E402


def _build_encrypted(d: Path, ffmpeg: str) -> tuple[Path, str]:
    src = d / "src.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=4",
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
    return enc, "\n".join(lines)


SONG_IDS = ["111", "222"]


class FakeClient:
    media_user_token = "x"

    def _song(self, sid: str, n: int) -> dict:
        return {
            "id": sid, "type": "songs",
            "attributes": {
                "name": f"Song {n}", "artistName": "Artist", "albumName": "Album - EP", "trackNumber": n,
                "discNumber": 1, "durationInMillis": 4000, "releaseDate": "2024-01-02", "genreNames": ["Pop"],
                "playParams": {"id": sid}, "artwork": {"url": "http://cdn/{w}x{h}bb.{f}"},
                "extendedAssetUrls": {"enhancedHls": "http://cdn/master.m3u8"}, "hasLyrics": False,
            },
            "relationships": {"albums": {"data": [{"id": "999"}]}},
        }

    def album(self, album_id, storefront=None):
        return {"id": "999", "type": "albums",
                "attributes": {"name": "Album - EP", "artistName": "Artist", "trackCount": 2,
                               "artwork": {"url": "http://cdn/{w}x{h}bb.{f}"}, "releaseDate": "2024-01-02"},
                "relationships": {"tracks": {"data": [self._song(s, i + 1) for i, s in enumerate(SONG_IDS)]}}}

    def song(self, sid, storefront=None):
        return self._song(sid, SONG_IDS.index(sid) + 1)

    def lyrics_ttml(self, sid, storefront=None):
        return ""


def test_task_flow(monkeypatch=None):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("skip: no ffmpeg")
        return
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        # 配置、数据库都放到临时目录
        config_manager.CONFIG_DIR = d / "cfg"
        config_manager.CONFIG_PATH = d / "cfg" / "config.json"
        db.DB_DIR = d / "cfg"
        db.DB_PATH = d / "cfg" / "amdl.db"
        enc, media_text = _build_encrypted(d, ffmpeg)
        fw_servers = [te.FakeWrapper(), te.FakeWrapper()]   # 一首歌一个连接
        # 两个假服务端口不同：按调用顺序轮流用
        ports = iter([s.port for s in fw_servers])

        cfg = dict(config_manager.DEFAULT_CONFIG)
        cfg.update(output_path=str(d / "out"), temp_path=str(d / "tmp"), wrapper_m3u8_from_device=False,
                   drop_ep_single_suffix=True, save_cover=True, download_lyrics=False, embed_lyrics=False)
        config_manager.save_config(cfg)

        master = te.MASTER.replace("p1/prog.m3u8", "media.m3u8")

        def fake_http(url, headers=None, timeout=20.0, retries=3):
            if url.endswith("master.m3u8"):
                return master.encode()
            if url.endswith("media.m3u8"):
                return media_text.encode()
            if "bb." in url:
                return b"\xff\xd8fakejpeg"
            raise AssertionError(f"unexpected url {url}")

        def fake_fetch(r: hls.ByteRange):
            raw = enc.read_bytes()
            return raw[r.offset:r.offset + r.length] if r.length else raw

        import amdl.engine.decrypt as dec
        orig_session = dec.DecryptSession

        class PortSession(orig_session):  # type: ignore[misc, valid-type]
            def __init__(self, cfg_):
                cfg_.decrypt_port = next(ports)
                super().__init__(cfg_)

        fairplay._http = fake_http
        fairplay.fetch = fake_fetch
        dec.DecryptSession = PortSession
        import amdl.backends as backends
        orig_resolve = backends.resolve
        backends.resolve = lambda cfg: {"kind": "classic", "region": "", "mode": "auto", "manager": {},
                                        "classic": {}, "manager_url": ""}
        import amdl.engine.tagger as tagger
        tagger.write_tags = lambda *a, **k: None
        import amdl.session as session
        session.get_client = lambda cfg=None: FakeClient()
        import amdl.converter as conv
        conv.resolve_ffmpeg_executable = lambda *a, **k: ffmpeg

        events: list[dict] = []

        async def capture(task_id, message):
            events.append(message)

        tm.broadcast_to_task = capture

        async def run():
            mgr = tm.TaskManager.__new__(tm.TaskManager)
            mgr._initialized = False
            tm.TaskManager.__init__(mgr)
            db.init_db()
            # 只选 0 号以外的？这里两首都要，但用 policy 压到 16/44.1 以命中 media.m3u8
            t = mgr.create_task(engine="fairplay", title="", kind="albums", quality="alac:16:44100",
                                source={"type": "albums", "id": "999"})
            await mgr._process_task(t)
            return t

        task = asyncio.run(run())
        assert task.status == "completed", (task.status, task.last_error, [i.error for i in task.items])
        assert [i.status for i in task.items] == ["done", "done"]
        assert task.title == "Album - EP" and task.total == 2 and task.progress == 100
        # “- EP” 被去掉了；按音质分子文件夹（这里选的是 CD 无损）
        qdir = d / "out" / "Artist" / "Album" / "Lossless 16-bit 44.1kHz"
        out1 = qdir / "01 Song 1.m4a"
        assert out1.exists(), sorted(str(p) for p in (d / "out").rglob("*"))
        assert (qdir / "Cover.jpg").exists()
        it = task.items[0]
        assert it.quality.startswith("ALAC 16-bit/44.1") and "上限内最好的" in it.reason
        assert it.alac is not None and it.alac["frames"] > 0
        phases = {e["item"]["status"] for e in events if e.get("type") == "item"}
        assert {"resolving", "downloading", "done"} <= phases, phases
        row = db.get_task(task.id)
        assert row["items"][0]["status"] == "done" and row["title"] == "Album - EP"
        # 同一张专辑再下一次：文件已存在 → 跳过，不算失败
        async def again():
            mgr = tm.TaskManager.__new__(tm.TaskManager)
            mgr._initialized = False
            tm.TaskManager.__init__(mgr)
            t = mgr.create_task(engine="fairplay", kind="albums", quality="alac:16:44100",
                                source={"type": "albums", "id": "999"}, selection=["222"])
            await mgr._process_task(t)
            return t
        t2 = asyncio.run(again())
        assert [i.status for i in t2.items] == ["skipped"] and t2.status == "completed"
        backends.resolve = orig_resolve
        dec.DecryptSession = orig_session


if __name__ == "__main__":
    test_task_flow()
    print("ok test_task_flow")
