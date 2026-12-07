"""后端严谨性测试：错误分类、配置校验、长路径、曲目重试、致命错误、崩溃后继续、去重。"""
from __future__ import annotations

import asyncio
import errno
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from amdl import config_manager, db  # noqa: E402
from amdl import task_manager as tm  # noqa: E402
from amdl.apple.api import AppleApiError  # noqa: E402
from amdl.engine import fairplay  # noqa: E402
from amdl.engine.templates import fit_path  # noqa: E402
from amdl.engine.wrapper import WrapperError  # noqa: E402
from amdl.errors import AppError, classify  # noqa: E402


def test_classify():
    assert classify(AppleApiError("x", 401)).code == "COOKIES_EXPIRED"
    assert classify(AppleApiError("x", 404)).code == "NOT_FOUND"
    assert classify(AppleApiError("x", 503)).retryable
    assert classify(WrapperError("连不上解密服务 127.0.0.1:10020")).code == "WRAPPER_OFFLINE"
    assert classify(WrapperError("连不上解密服务")).fatal
    assert classify(WrapperError("解密服务断开了连接")).code == "DECRYPT_FAILED"
    assert classify(OSError(errno.ENOSPC, "full")).code == "DISK_FULL"
    assert classify(PermissionError(errno.EACCES, "no")).code == "PERMISSION"
    assert classify(TimeoutError()).code == "NETWORK"
    e = classify(ValueError("boom"))
    assert e.code == "INTERNAL" and e.hint


def test_config_validation():
    try:
        config_manager.validate_updates({"output_path": 123})
        raise AssertionError("应该拒绝")
    except AppError as e:
        assert e.code == "INVALID_CONFIG" and "下载目录" in e.message
    for bad in ({"cover_size": True}, {"storefront": "usa"}, {"album_file_template": "C:/x"},
                {"playlist_folder_template": "../../evil"}, {"lyrics_format": "srt"}):
        try:
            config_manager.validate_updates(bad)
            raise AssertionError(f"应该拒绝 {bad}")
        except AppError:
            pass
    ok = config_manager.validate_updates({"quality": "aac:256", "storefront": "", "cover_size": None})
    assert ok == {"quality": "aac:256", "storefront": "", "cover_size": 1400}
    for k, v in config_manager.DEFAULT_CONFIG.items():
        if v is not None:
            assert config_manager.SCHEMA[k](v) is None, k


def test_fit_path():
    base = Path("C:/Users/someone/Music/Apple Music")
    p = fit_path(base, "A" * 120 + "/" + "B" * 150, "01 " + "T" * 200, ".m4a")
    assert len(str(p)) <= 240 and str(p).endswith(".m4a")
    short = fit_path(base, "Artist/Album", "01 Song", ".m4a")
    assert short == base / "Artist/Album/01 Song.m4a"


# ── 任务流程（用脚本化的假下载器） ─────────────────────────────

class ScriptedDownloader:
    """每首歌按脚本依次抛错 / 成功。"""
    script: dict[str, list] = {}
    calls: list[str] = []

    def __init__(self, client, opts, policy, on_event, cancel):
        self.on_event = on_event

    def download(self, job):
        ScriptedDownloader.calls.append(job.song_id)
        plan = ScriptedDownloader.script.get(job.song_id, [])
        step = plan.pop(0) if plan else "ok"
        if isinstance(step, BaseException):
            raise step
        self.on_event({"track": job.song_id, "phase": "done", "progress": 1, "path": f"/x/{job.song_id}.m4a",
                       "quality": "ALAC 24-bit/96 kHz", "kind": "alac"})
        return {"path": "", "quality": "ALAC"}


import amdl.converter as _conv  # noqa: E402
import amdl.session as _session  # noqa: E402

import amdl.backends as _backends  # noqa: E402

FAKE_BACKEND = {"kind": "classic", "region": "", "mode": "auto", "manager": {}, "classic": {}, "manager_url": ""}

_ORIG = {
    "resolve": _backends.resolve,
    "cfg": (config_manager.CONFIG_DIR, config_manager.CONFIG_PATH), "db": (db.DB_DIR, db.DB_PATH),
    "dl": fairplay.FairPlayDownloader, "ff": _conv.resolve_ffmpeg_executable, "client": _session.get_client,
    "expand": tm.expand_source, "bcast": tm.broadcast_to_task,
}


def _restore():
    _backends.resolve = _ORIG["resolve"]
    config_manager.CONFIG_DIR, config_manager.CONFIG_PATH = _ORIG["cfg"]
    db.DB_DIR, db.DB_PATH = _ORIG["db"]
    fairplay.FairPlayDownloader = _ORIG["dl"]
    _conv.resolve_ffmpeg_executable = _ORIG["ff"]
    _session.get_client = _ORIG["client"]
    tm.expand_source = _ORIG["expand"]
    tm.broadcast_to_task = _ORIG["bcast"]


def _setup(d: Path, ids: list[str]):
    config_manager.CONFIG_DIR = d
    config_manager.CONFIG_PATH = d / "config.json"
    db.DB_DIR, db.DB_PATH = d, d / "amdl.db"
    cfg = dict(config_manager.DEFAULT_CONFIG)
    cfg.update(output_path=str(d / "out"), temp_path=str(d / "tmp"))
    config_manager.save_config(cfg)
    fairplay.FairPlayDownloader = ScriptedDownloader
    _backends.resolve = lambda cfg: dict(FAKE_BACKEND)
    import amdl.converter as conv
    conv.resolve_ffmpeg_executable = lambda *a, **k: "ffmpeg"
    import amdl.session as session
    session.get_client = lambda cfg=None: None

    def fake_expand(client, source, selection, urls=None):
        want = [i for i in ids if not selection or i in selection]
        return ({"title": "Album"}, [fairplay.TrackJob(song_id=i, title=f"T{i}") for i in want])

    tm.expand_source = fake_expand

    async def quiet(task_id, message):
        return None

    tm.broadcast_to_task = quiet
    db.init_db()


def _manager() -> tm.TaskManager:
    m = tm.TaskManager.__new__(tm.TaskManager)
    m._initialized = False
    tm.TaskManager.__init__(m)
    m.retry_delays = (0, 0)
    m._running = True
    return m


def test_retry_and_fatal():
    with tempfile.TemporaryDirectory() as d:
      try:
        _setup(Path(d), ["1", "2", "3", "4"])
        ScriptedDownloader.calls = []
        ScriptedDownloader.script = {
            "1": [AppleApiError("timeout", 0)],                       # 网络抖一下 → 自动重试成功
            "2": [AppError("NOT_FOUND", "地区不可用")],                  # 不可重试 → 失败，但继续下一首
            "3": [WrapperError("连不上解密服务 127.0.0.1:10020")],      # 致命 → 后面的不再尝试
        }
        m = _manager()

        async def run():
            t = m.create_task(engine="fairplay", source={"type": "albums", "id": "9"}, quality="alac:24:0")
            await m._process_task(t)
            return t

        t = asyncio.run(run())
        st = {i.id: (i.status, i.error_code) for i in t.items}
        assert st["1"] == ("done", "") and st["2"] == ("failed", "NOT_FOUND")
        assert st["3"] == ("failed", "WRAPPER_OFFLINE") and st["4"] == ("failed", "WRAPPER_OFFLINE")
        assert ScriptedDownloader.calls == ["1", "1", "2", "3"]       # 第 4 首根本没去试
        assert t.status == "completed" and t.completed == 1 and t.error_count == 3
        assert "解密服务" in t.last_error and t.error_hint

        # 修好之后点「重试」：只重下没成功的 2、3、4
        ScriptedDownloader.calls = []
        t2 = m.retry(t.id)

        async def run2():
            await m._process_task(t2)

        asyncio.run(run2())
        assert ScriptedDownloader.calls == ["2", "3", "4"]
        assert all(i.status == "done" for i in t2.items) and t2.status == "completed"
        assert m.get_task(t.id) is None and db.get_task(t.id) is None   # 旧条目被新任务接手
      finally:
        _restore()


def test_resume_after_crash_and_dedup():
    with tempfile.TemporaryDirectory() as d:
      try:
        _setup(Path(d), ["1", "2"])
        m = _manager()
        t = m.create_task(engine="fairplay", source={"type": "albums", "id": "9"}, quality="aac:256",
                          title="Album")
        # 同样的下载再来一次 → 认出是同一个
        dup_key = tm.TaskInfo(id="", engine="fairplay", source={"type": "albums", "id": "9"},
                              quality="aac:256").key
        assert m.find_active(dup_key) is t
        assert m.find_active(tm.TaskInfo(id="", engine="fairplay", source={"type": "albums", "id": "9"},
                                         quality="alac:24:0").key) is None
        db.update_task_status(t.id, "downloading")

        # 模拟程序崩溃重启：内存清空，数据库里还是 downloading
        assert db.mark_interrupted() == 1
        m2 = _manager()
        row = m2.list_tasks()[0]
        assert row["status"] == "interrupted" and row["title"] == "Album"
        ScriptedDownloader.calls, ScriptedDownloader.script = [], {}
        t2 = m2.retry(t.id)
        assert t2.source == {"type": "albums", "id": "9"} and t2.quality == "aac:256"

        async def run():
            await m2._process_task(t2)

        asyncio.run(run())
        assert ScriptedDownloader.calls == ["1", "2"] and t2.status == "completed"

        try:
            m2.retry("nope")
            raise AssertionError
        except AppError as e:
            assert e.code == "TASK_NOT_FOUND"
      finally:
        _restore()


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
