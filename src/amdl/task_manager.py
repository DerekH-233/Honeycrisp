"""任务队列 —— 双引擎（FairPlay / gamdl）、逐曲状态、WebSocket 实时推送。

一个任务 = 一次“下载”操作（一张专辑里勾选的若干首、一个歌单、几条链接……）。
FairPlay 任务会先展开成逐曲列表，每首歌有自己的阶段（解析 → 下载解密 → 封装 → 写标签）、
进度、实际音质和“为什么是这个音质”。gamdl 任务沿用原来的整体进度。
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from amdl import db
from amdl.config_manager import load_config
from amdl.errors import AppError, classify
from amdl.utils import classify_download_error, normalize_path

log = logging.getLogger("honeycrisp")

_FAILURE_MARKERS = ("Failed to download", "解析失败", "格式转换失败", "失败")
ACTIVE_ITEM = {"resolving", "downloading", "remuxing", "tagging"}


def _last_failure_line(logs: list[str]) -> str:
    for line in reversed(logs or []):
        if any(marker in line for marker in _FAILURE_MARKERS):
            return line
    return logs[-1] if logs else ""


# ── WebSocket 注册表 ─────────────────────────────────────────
# 任务级：{task_id: {ws}}；全局：所有任务的事件（下载页用这个）
_ws_clients: dict[str, set] = {}
_ws_global: set = set()


def register_ws(task_id: str, ws) -> None:
    if task_id == "*":
        _ws_global.add(ws)
    else:
        _ws_clients.setdefault(task_id, set()).add(ws)


def unregister_ws(task_id: str, ws) -> None:
    if task_id == "*":
        _ws_global.discard(ws)
        return
    clients = _ws_clients.get(task_id)
    if clients:
        clients.discard(ws)
        if not clients:
            del _ws_clients[task_id]


async def broadcast_to_task(task_id: str, message: dict) -> None:
    payload = json.dumps({**message, "task_id": task_id}, ensure_ascii=False)
    for group, key in ((_ws_clients.get(task_id, set()), task_id), (_ws_global, "*")):
        dead = set()
        for ws in list(group):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.add(ws)
        for ws in dead:
            unregister_ws(key, ws)


# ── 数据结构 ─────────────────────────────────────────────────

@dataclass
class Item:
    id: str
    title: str = ""
    artist: str = ""
    index: int = 0
    kind: str = "album"
    status: str = "queued"     # queued resolving downloading remuxing tagging done skipped failed cancelled
    progress: float = 0.0
    quality: str = ""
    quality_kind: str = ""
    reason: str = ""
    path: str = ""
    size: int = 0
    error: str = ""
    error_code: str = ""
    hint: str = ""
    attempts: int = 0
    alac: dict | None = None
    bytes: int = 0
    estimated: int = 0
    playlist: dict | None = field(default=None, repr=False)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("playlist", None)
        return d


@dataclass
class TaskInfo:
    id: str
    engine: str = "fairplay"           # fairplay | gamdl
    title: str = ""
    subtitle: str = ""
    artwork: str = ""
    kind: str = "links"                # albums | playlists | songs | artists | links
    quality: str = ""
    atmos: str = "off"
    source: dict | None = None
    selection: list[str] | None = None
    urls: list[str] = field(default_factory=list)
    items: list[Item] = field(default_factory=list)
    output_path: str = ""
    audio_format: str | None = None
    video_format: str | None = None
    status: str = "pending"            # pending downloading completed failed cancelled interrupted
    progress: int = 0
    completed: int = 0
    total: int = 0
    error_count: int = 0
    last_error: str = ""
    error_hint: str = ""
    logs: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _async_cancel: asyncio.Event | None = field(default=None, repr=False)

    @property
    def key(self) -> str:
        """用来识别“同一个下载”的指纹（去重）。"""
        return json.dumps([self.engine, self.source, sorted(self.selection or []), sorted(self.urls),
                           self.quality, self.atmos], sort_keys=True, ensure_ascii=False)

    def to_dict(self, with_items: bool = True) -> dict[str, Any]:
        d = {
            "id": self.id, "engine": self.engine, "title": self.title, "subtitle": self.subtitle,
            "artwork": self.artwork, "kind": self.kind, "quality": self.quality, "atmos": self.atmos,
            "urls": self.urls, "output_path": self.output_path, "audio_format": self.audio_format,
            "status": self.status, "progress": self.progress, "completed": self.completed,
            "total": self.total, "error_count": self.error_count, "last_error": self.last_error,
            "error_hint": self.error_hint, "created_at": self.created_at,
        }
        if with_items:
            d["items"] = [i.to_dict() for i in self.items]
        return d


RETRY_DELAYS = (3, 8)     # 可重试的错误（网络 / 解密抖动）：每首最多再试 2 次


# ── 管理器 ───────────────────────────────────────────────────

class TaskManager:
    _instance: TaskManager | None = None

    def __new__(cls) -> TaskManager:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self) -> None:
        if self._initialized:
            return
        self._initialized = True
        self._tasks: dict[str, TaskInfo] = {}
        self._queue: asyncio.Queue[TaskInfo] = asyncio.Queue()
        self._worker_task: asyncio.Task | None = None
        self._running = False
        self._loop: asyncio.AbstractEventLoop | None = None
        self.retry_delays = RETRY_DELAYS

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._loop = asyncio.get_running_loop()
        db.init_db()
        n = db.mark_interrupted()
        if n:
            log.info("上次退出时有 %d 个任务没跑完，已标记为可继续", n)
        _clean_temp(load_config().get("temp_path"))
        self._worker_task = asyncio.create_task(self._worker_loop())

    async def stop(self) -> None:
        self._running = False
        for t in self._tasks.values():
            if t.status in ("pending", "downloading"):
                t._cancel.set()
                if t._async_cancel:
                    t._async_cancel.set()
                db.update_task_status(t.id, "interrupted")
        if self._worker_task:
            self._worker_task.cancel()
            try:
                await self._worker_task
            except asyncio.CancelledError:
                pass

    # ── CRUD ──
    def find_active(self, key: str) -> TaskInfo | None:
        return next((t for t in self._tasks.values()
                     if t.status in ("pending", "downloading") and t.key == key), None)

    def create_task(self, *, engine: str, title: str = "", subtitle: str = "", artwork: str = "",
                    kind: str = "links", quality: str = "", atmos: str = "off", source: dict | None = None,
                    selection: list[str] | None = None, urls: list[str] | None = None) -> TaskInfo:
        cfg = load_config()
        output = normalize_path(cfg.get("output_path")) or "./Apple Music"
        task = TaskInfo(
            id=uuid.uuid4().hex[:12], engine=engine, title=title, subtitle=subtitle, artwork=artwork,
            kind=kind, quality=quality, atmos=atmos, source=source, selection=selection,
            urls=list(urls or []), output_path=output,
            audio_format=cfg.get("audio_format"), video_format=cfg.get("video_format"),
        )
        self._tasks[task.id] = task
        db.create_task(task_id=task.id, urls=task.urls, output_path=output,
                       audio_format=task.audio_format, video_format=task.video_format)
        db.update_task_meta(task.id, title=title, subtitle=subtitle, artwork=artwork, kind=kind,
                            engine=engine, quality=quality, atmos=atmos, source=source, selection=selection)
        return task

    def get_task(self, task_id: str) -> TaskInfo | None:
        return self._tasks.get(task_id)

    def list_tasks(self, status: str | None = None, limit: int = 100) -> list[dict]:
        result = []
        for d in db.list_tasks(status=status, limit=limit):
            tid = d["id"]
            if tid in self._tasks:
                result.append(self._tasks[tid].to_dict())
                continue
            logs = d.get("logs") or []
            last_error = d.get("last_error") or ""
            if not last_error and logs and (d.get("status") == "failed" or (d.get("error_count") or 0) > 0):
                last_error = _last_failure_line(logs)
            status_ = d["status"]
            if status_ in ("pending", "downloading"):
                status_ = "interrupted"
            result.append({
                "id": tid, "engine": d.get("engine") or "gamdl", "title": d.get("title") or "",
                "subtitle": d.get("subtitle") or "", "artwork": d.get("artwork") or "",
                "kind": d.get("kind") or "links", "quality": d.get("quality") or "",
                "urls": d["urls"], "output_path": d.get("output_path", ""), "status": status_,
                "progress": d["progress"], "completed": d["completed"], "total": d["total"],
                "error_count": d["error_count"], "last_error": last_error,
                "error_hint": d.get("error_hint") or "",
                "audio_format": d.get("audio_format"), "created_at": d.get("created_at"),
                "items": d.get("items") or [],
            })
        return result

    def delete_task(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is not None:
            if task.status in ("downloading", "pending"):
                raise AppError("TASK_BUSY", "任务还在进行中，不能删除")
            del self._tasks[task_id]
        if not db.delete_task(task_id):
            raise AppError("TASK_NOT_FOUND", "任务不存在")

    async def cancel_task(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None:
            return False
        if task.status == "pending":
            task.status = "cancelled"
            db.update_task_status(task_id, "cancelled")
            await self._push(task)
            return True
        if task.status == "downloading":
            task._cancel.set()
            if task._async_cancel:
                task._async_cancel.set()
            return True
        return False

    def enqueue_task(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        if task is None or task.status != "pending":
            return False
        self._queue.put_nowait(task)
        return True

    def retry(self, task_id: str) -> TaskInfo:
        """重试失败的曲目 / 继续被中断的任务。内存里没有（重启过）就从数据库恢复。"""
        mem = self._tasks.get(task_id)
        row = None if mem else db.get_task(task_id)
        if mem is None and row is None:
            raise AppError("TASK_NOT_FOUND", "任务不存在")
        if mem is not None and mem.status in ("pending", "downloading"):
            raise AppError("TASK_BUSY", "任务还在进行中")

        if mem is not None:
            engine, source, selection, urls = mem.engine, mem.source, mem.selection, mem.urls
            quality, atmos, items = mem.quality, mem.atmos, [i.to_dict() for i in mem.items]
            meta = dict(title=mem.title, subtitle=mem.subtitle, artwork=mem.artwork, kind=mem.kind)
        else:
            assert row is not None
            engine = row.get("engine") or "gamdl"
            source, selection, urls = row.get("source"), row.get("selection"), row.get("urls") or []
            quality, atmos, items = row.get("quality") or "", row.get("atmos") or "off", row.get("items") or []
            meta = dict(title=row.get("title") or "", subtitle=row.get("subtitle") or "",
                        artwork=row.get("artwork") or "", kind=row.get("kind") or "links")

        if engine == "fairplay" and items:
            selection = [i["id"] for i in items if i.get("status") not in ("done", "skipped")]
            if not selection:
                raise AppError("NOTHING_TO_DOWNLOAD", "这个任务的曲目都已经下载好了")
        if engine == "gamdl":
            urls = [u for u in urls if u.startswith("http")]
            if not urls:
                raise AppError("NOTHING_TO_DOWNLOAD", "这个旧任务没有记录可以重试的链接")
        if engine == "fairplay" and not source and not urls:
            raise AppError("NOTHING_TO_DOWNLOAD", "这个旧任务没有记录来源，请重新粘贴链接下载")

        t = self.create_task(engine=engine, quality=quality, atmos=atmos, source=source,
                             selection=selection, urls=urls, **meta)
        self.enqueue_task(t.id)
        # 旧的那条已经被新任务接手，从列表里拿掉，避免重复
        try:
            self.delete_task(task_id)
        except AppError:
            pass
        return t

    # 兼容旧调用
    def retry_failed(self, task_id: str) -> TaskInfo | None:
        try:
            return self.retry(task_id)
        except AppError:
            return None

    # ── 推送 ──
    async def _push(self, task: TaskInfo, with_items: bool = False) -> None:
        await broadcast_to_task(task.id, {"type": "task", "task": task.to_dict(with_items=with_items)})

    def _log(self, task: TaskInfo, msg: str) -> None:
        task.logs.append(msg)
        if len(task.logs) > 500:
            task.logs = task.logs[-500:]
        log.info("[%s] %s", task.id, msg)
        db.append_task_log(task.id, msg)
        asyncio.ensure_future(broadcast_to_task(task.id, {"type": "log", "message": msg}))

    def _recount(self, task: TaskInfo) -> None:
        if task.engine != "fairplay":
            return
        task.completed = sum(1 for i in task.items if i.status in ("done", "skipped"))
        task.error_count = sum(1 for i in task.items if i.status == "failed")
        task.total = len(task.items)
        partial = sum(i.progress for i in task.items if i.status in ACTIVE_ITEM)
        done_n = task.completed + task.error_count
        task.progress = min(100, int((done_n + partial) / task.total * 100)) if task.total else 0

    def _fail(self, task: TaskInfo, err: AppError) -> None:
        task.status = "failed"
        task.last_error, task.error_hint = err.message, err.hint
        self._log(task, f"失败：{err.message}")
        db.update_task_status(task.id, "failed")

    # ── worker ──
    async def _worker_loop(self) -> None:
        while self._running:
            try:
                task = await asyncio.wait_for(self._queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            try:
                await self._process_task(task)
            except Exception as e:  # 兜底：一个任务炸了不能让队列停掉
                log.exception("任务 %s 异常", task.id)
                self._fail(task, classify(e))
                await self._push(task, with_items=True)

    async def _process_task(self, task: TaskInfo) -> None:
        if task.status == "cancelled":
            return
        task.status = "downloading"
        db.update_task_status(task.id, "downloading")
        await self._push(task, with_items=True)
        try:
            if task.engine == "fairplay":
                await self._run_fairplay(task)
            else:
                await self._run_gamdl(task)
        finally:
            db.update_task_meta(task.id, items=[i.to_dict() for i in task.items], last_error=task.last_error,
                                error_hint=task.error_hint)
            await self._push(task, with_items=True)
            await broadcast_to_task(task.id, {"type": "done"})

    # ── FairPlay ──
    async def _run_fairplay(self, task: TaskInfo) -> None:
        from amdl.converter import convert_downloaded_files, resolve_ffmpeg_executable
        from amdl.engine.fairplay import Cancelled, EngineOptions, FairPlayDownloader, SkipTrack
        from amdl.engine.quality import QualityPolicy
        from amdl.session import get_client

        from amdl.backends import manager_client, resolve

        cfg = load_config()
        ffmpeg = resolve_ffmpeg_executable(cfg.get("ffmpeg_path"))
        if not ffmpeg:
            self._fail(task, AppError("FFMPEG_MISSING", "找不到 ffmpeg"))
            return
        backend = await asyncio.to_thread(resolve, cfg)
        if backend["kind"] is None:
            self._fail(task, AppError("WRAPPER_OFFLINE", "解密服务没有在运行"))
            return
        if backend["region"] and not cfg.get("storefront"):
            cfg = {**cfg, "storefront": backend["region"]}   # 没设地区时跟随 wrapper 登录的账号
        client = get_client(cfg)
        loop = asyncio.get_running_loop()

        try:
            meta, jobs = await asyncio.to_thread(expand_source, client, task.source, task.selection, task.urls)
        except Exception as e:
            err = classify(e)
            self._fail(task, AppError(err.code, f"读取曲目列表失败：{err.message}", err.hint))
            return

        for k in ("title", "subtitle", "artwork"):
            if not getattr(task, k) and meta.get(k):
                setattr(task, k, meta[k])
        task.items = [Item(id=j.song_id, title=j.title, artist=j.artist, index=n + 1, kind=j.kind,
                           playlist=j.playlist) for n, j in enumerate(jobs)]
        task.total = len(task.items)
        db.update_task_meta(task.id, title=task.title, subtitle=task.subtitle, artwork=task.artwork,
                            items=[i.to_dict() for i in task.items])
        await self._push(task, with_items=True)
        if not jobs:
            self._fail(task, AppError("NOTHING_TO_DOWNLOAD", "没有可下载的曲目（可能都是 MV，或在你的地区不可用）"))
            return

        opts = EngineOptions.from_config(cfg, ffmpeg)
        if backend["kind"] == "manager":
            opts.manager = manager_client(cfg)
        self._log(task, f"解密方式：{'wrapper-manager（本机解密）' if opts.manager else '经典 wrapper'}")
        policy = QualityPolicy.from_settings(task.quality or cfg.get("quality"), task.atmos or cfg.get("atmos"))
        current: dict[str, Item] = {}

        def apply(ev: dict) -> None:
            if "log" in ev:
                self._log(task, ev["log"])
                return
            item = current.get(ev.get("track", ""))
            if item is None:
                return
            if ev.get("phase"):
                item.status = ev["phase"]
            if "progress" in ev:
                item.progress = float(ev["progress"])
            for src, dst in (("quality", "quality"), ("kind", "quality_kind"), ("reason", "reason"),
                             ("path", "path"), ("size", "size"), ("alac", "alac"), ("bytes", "bytes"),
                             ("estimatedBytes", "estimated")):
                if src in ev:
                    setattr(item, dst, ev[src])
            self._recount(task)
            asyncio.ensure_future(self._push_item(task, item))

        def on_event(ev: dict) -> None:
            loop.call_soon_threadsafe(apply, ev)

        dl = FairPlayDownloader(client, opts, policy, on_event, task._cancel)
        fatal: AppError | None = None
        for job, item in zip(jobs, task.items):
            if task._cancel.is_set():
                item.status = "cancelled"
                continue
            if fatal is not None:
                item.status, item.error, item.error_code, item.hint = "failed", fatal.message, fatal.code, fatal.hint
                continue
            current.clear()
            current[job.song_id] = item
            while True:
                item.attempts += 1
                try:
                    result = await asyncio.to_thread(dl.download, job)
                    if task.audio_format and result.get("path"):
                        new = await asyncio.to_thread(convert_downloaded_files, [result["path"]],
                                                      task.audio_format, "", ffmpeg, lambda m: self._log(task, m))
                        if new:
                            item.path = new[0]
                    item.error = item.error_code = item.hint = ""
                    self._log(task, f"✓ {item.title} — {item.quality}")
                    break
                except SkipTrack as e:
                    item.status, item.progress = "skipped", 1.0
                    item.error, item.error_code = str(e), "FILE_EXISTS"
                    item.hint = AppError("FILE_EXISTS", "").hint
                    self._log(task, f"跳过 {item.title}：{e}")
                    break
                except Cancelled:
                    item.status = "cancelled"
                    break
                except Exception as e:
                    err = classify(e)
                    if err.retryable and item.attempts <= len(self.retry_delays) and not task._cancel.is_set():
                        delay = self.retry_delays[item.attempts - 1]
                        self._log(task, f"↻ {item.title}：{err.message}，{delay} 秒后重试（第 {item.attempts} 次）")
                        item.status, item.progress, item.error = "queued", 0.0, err.message
                        await self._push_item(task, item)
                        await asyncio.sleep(delay)
                        continue
                    item.status, item.error, item.error_code, item.hint = "failed", err.message, err.code, err.hint
                    self._log(task, f"✗ {item.title}：{err.message}")
                    if err.fatal:
                        fatal = err
                    break
            self._recount(task)
            db.update_task_progress(task.id, task.progress, task.completed, task.total, task.error_count)
            await self._push_item(task, item)

        self._recount(task)
        if task._cancel.is_set():
            task.status = "cancelled" if self._running else "interrupted"
        elif task.completed == 0 and task.error_count:
            task.status = "failed"
        else:
            task.status = "completed"
            task.progress = 100
        if task.error_count:
            first = fatal or next((AppError(i.error_code or "INTERNAL", i.error, i.hint)
                                   for i in task.items if i.status == "failed"), None)
            task.last_error = f"{task.error_count} 首失败" + (f"：{first.message}" if first else "")
            task.error_hint = first.hint if first else ""
        db.update_task_status(task.id, task.status)
        db.update_task_progress(task.id, task.progress, task.completed, task.total, task.error_count)

    async def _push_item(self, task: TaskInfo, item: Item) -> None:
        await broadcast_to_task(task.id, {
            "type": "item", "item": item.to_dict(), "progress": task.progress,
            "completed": task.completed, "total": task.total, "error_count": task.error_count,
        })

    # ── gamdl（原来的逻辑，没有 wrapper 时用） ──
    async def _run_gamdl(self, task: TaskInfo) -> None:
        from amdl.core_downloader import _download_urls_async
        from gamdl.downloader.enums import DownloadMode
        from gamdl.interface.enums import CoverFormat, MusicVideoCodec, SongCodec, SyncedLyricsFormat

        cfg = load_config()
        task._async_cancel = asyncio.Event()

        def progress_callback(completed: int, total: int):
            task.progress = int(completed / total * 100) if total > 0 else 0
            task.completed, task.total = completed, total
            db.update_task_progress(task.id, task.progress, completed, total, task.error_count)
            asyncio.ensure_future(broadcast_to_task(task.id, {
                "type": "progress", "progress": task.progress, "completed": completed, "total": total}))

        def log_callback(msg: str):
            self._log(task, msg)

        cover_fmt = cfg.get("cover_format", "jpg")
        # 和 FairPlay 引擎一样按音质分子文件夹（gamdl 只下 AAC）。音乐视频共用同一套模板，有视频链接时不加
        aac_sub = "/AAC" if cfg.get("quality_subfolder", True) and \
            not any("/music-video/" in (u or "") for u in task.urls) else ""
        try:
            error_count = await _download_urls_async(
                urls=task.urls,
                cookies_path=Path(cfg.get("cookies_path") or ""),
                output_path=Path(task.output_path).resolve(),
                temp_path=Path(cfg.get("temp_path") or "./temp").resolve(),
                wvd_path=Path(cfg["wvd_path"]) if cfg.get("wvd_path") else None,
                ffmpeg_path=cfg.get("ffmpeg_path") or "ffmpeg",
                download_mode=DownloadMode(cfg.get("download_mode", "ytdlp")),
                codec_song=SongCodec(cfg.get("codec_song", "aac-web")),
                codec_music_video=MusicVideoCodec(cfg.get("codec_music_video", "h264")),
                cover_format=CoverFormat(cover_fmt),
                cover_size=int(cfg.get("cover_size") or 1200),
                synced_lyrics_format=SyncedLyricsFormat(cfg.get("synced_lyrics_format", "lrc")),
                truncate=cfg.get("truncate"),
                audio_format=task.audio_format,
                video_format=task.video_format,
                template_folder_album=cfg["template_folder_album"] + aac_sub,
                template_folder_compilation=cfg["template_folder_compilation"] + aac_sub,
                template_file_single_disc=cfg["template_file_single_disc"],
                template_file_multi_disc=cfg["template_file_multi_disc"],
                template_folder_no_album=cfg["template_folder_no_album"] + aac_sub,
                template_file_no_album=cfg["template_file_no_album"],
                template_file_playlist=cfg["template_file_playlist"],
                template_date=cfg.get("template_date", "%Y-%m-%dT%H:%M:%SZ"),
                exclude_tags=cfg.get("exclude_tags"),
                overwrite=bool(cfg.get("overwrite")),
                save_cover=bool(cfg.get("save_cover", True)),
                save_playlist=bool(cfg.get("save_playlist", True)),
                synced_lyrics_only=False,
                no_synced_lyrics=not cfg.get("download_lyrics", True),
                read_urls_as_txt=False,
                artist_media_type=cfg.get("artist_media_type", "all-albums"),
                language=cfg.get("language", "zh-Hans"),
                log_callback=log_callback,
                log_level="INFO",
                progress_callback=progress_callback,
                cancel_event=task._async_cancel,
            )
        except asyncio.CancelledError:
            task.status, task.last_error = "cancelled", "任务已取消"
            db.update_task_status(task.id, "cancelled")
            return
        except Exception as e:
            task.error_count += 1
            err = classify(e)
            self._fail(task, AppError(err.code, classify_download_error(e, task.logs), err.hint))
            return

        task.error_count = error_count
        if task._async_cancel.is_set():
            task.status = "cancelled"
        elif error_count == 0 or task.completed > 0:
            task.status, task.progress = "completed", 100
            if error_count:
                task.last_error = f"完成 {task.completed} 首，{error_count} 个错误（{_last_failure_line(task.logs)}）"
        else:
            task.status = "failed"
            task.last_error = classify_download_error(task.logs[-1] if task.logs else "下载失败", task.logs)
        db.update_task_status(task.id, task.status)
        db.update_task_progress(task.id, task.progress, task.completed, task.total, task.error_count)


# ── 把“来源”展开成逐曲列表（在线程里跑：会发网络请求） ────────────

def _clean_temp(temp_path: str | None, max_age: float = 3600) -> None:
    """启动时清掉上次留下的临时文件（超过 1 小时的）。"""
    if not temp_path:
        return
    p = Path(temp_path)
    if not p.is_dir():
        return
    now = time.time()
    for f in p.iterdir():
        try:
            if f.is_file() and f.suffix in (".mp4", ".m4a", ".part") and now - f.stat().st_mtime > max_age:
                f.unlink()
        except OSError:
            continue


def expand_source(client, source: dict | None, selection: list[str] | None,
                  urls: list[str] | None = None) -> tuple[dict, list]:
    from amdl.apple import collection_summary, parse_link, track_summary
    from amdl.engine.fairplay import TrackJob

    sources: list[dict] = []
    if source:
        sources.append(source)
    for u in urls or []:
        link = parse_link(u)
        if link and link.is_audio:
            sources.append({"type": link.kind, "id": link.id, "storefront": link.storefront,
                            "library": link.library, "song_id": link.song_id})

    meta: dict = {}
    jobs: list[TrackJob] = []
    seen: set[str] = set()
    wanted = set(selection or [])

    def add(tr: dict, kind: str, playlist: dict | None = None, index: int = 0) -> None:
        sid = str(tr.get("id") or "")
        if not sid or not sid.isdigit() or sid in seen or tr.get("isVideo"):
            return
        if wanted and sid not in wanted:
            return
        seen.add(sid)
        jobs.append(TrackJob(song_id=sid, kind=kind, playlist=playlist, playlist_index=index,
                             title=tr.get("name", ""), artist=tr.get("artist", "")))

    for src in sources:
        typ, sid, sf = src.get("type"), str(src.get("id")), src.get("storefront")
        if typ == "albums":
            raw = client.album(sid, sf)
            col = collection_summary(raw)
            only = src.get("song_id")
            for tr in col["tracks"]:
                if only and str(tr["id"]) != str(only):
                    continue
                add(tr, "single" if only else "album")
            meta.setdefault("title", col["name"])
            meta.setdefault("subtitle", col["artist"])
            meta.setdefault("artwork", col["artwork"])
        elif typ == "songs":
            raw = client.song(sid, sf)
            tr = track_summary(raw)
            add(tr, "single")
            meta.setdefault("title", tr["name"])
            meta.setdefault("subtitle", tr["artist"])
            meta.setdefault("artwork", tr["artwork"])
        elif typ == "playlists":
            raw = client.playlist(sid, sf, bool(src.get("library")))
            col = collection_summary(raw)
            slim = {"id": raw.get("id"), "attributes": raw.get("attributes") or {}}
            for n, tr in enumerate(col["tracks"], start=1):
                add(tr, "playlist", slim, n)
            meta.setdefault("title", col["name"])
            meta.setdefault("subtitle", col["artist"])
            meta.setdefault("artwork", col["artwork"])
        elif typ == "artists":
            art = client.artist(sid, sf)
            for al in art.get("albums") or []:
                try:
                    col = collection_summary(client.album(al["id"], sf))
                except Exception:
                    continue
                for tr in col["tracks"]:
                    add(tr, "album")
            a = art.get("attributes") or {}
            meta.setdefault("title", a.get("name", ""))
            meta.setdefault("subtitle", "全部专辑")
            meta.setdefault("artwork", (a.get("artwork") or {}).get("url", ""))
    if len(sources) > 1:
        meta["subtitle"] = f"{len(sources)} 个链接"
    return meta, jobs


task_manager = TaskManager()
