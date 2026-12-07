"""Honeycrisp FastAPI 后端 —— 搜索/浏览、双引擎下载队列、WebSocket 实时推送"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, Query, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from amdl import __version__, db
from amdl.apple import (AppleApiError, AppleMusicClient, artist_summary, collection_summary,
                        parse_link, track_summary)
from amdl.config_manager import CONFIG_PATH, DEFAULT_CONFIG, load_config, save_config
from amdl.config_manager import update_config as _update_config
from amdl.appdirs import DATA_DIR
from amdl.errors import AppError, classify
from amdl.engine import quality as q
from amdl.engine.wrapper import WrapperConfig, probe
from amdl.task_manager import register_ws, task_manager, unregister_ws
from amdl.utils import normalize_path


@asynccontextmanager
async def lifespan(app: FastAPI):
    from amdl import logs
    path = logs.setup()
    log.info("Honeycrisp %s 启动，日志：%s", __version__, path)
    await task_manager.start()
    cfg = _with_launcher(load_config())
    if cfg.get("local_launcher") and cfg.get("local_autostart", True):
        # 放到后台线程：wrapper-manager 第一次启动可能要一两分钟，不能挡住界面
        import threading
        threading.Thread(target=_start_instance, args=(cfg,), daemon=True).start()
    yield
    await task_manager.stop()
    from amdl.engine.local_instance import instance
    await asyncio.to_thread(instance.stop)


app = FastAPI(
    title="Honeycrisp API",
    description="Honeycrisp API —— 搜索浏览、FairPlay / gamdl 双引擎、实时进度",
    version=__version__,
    docs_url="/docs",
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    # 只信任本机页面（桌面壳 http://127.0.0.1:<端口>、开发时 localhost:3000）
    allow_origins=[],
    allow_origin_regex=r"^http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


log = logging.getLogger("honeycrisp")


@app.exception_handler(AppError)
async def app_error_handler(request: Any, exc: AppError) -> JSONResponse:
    # detail 保留给旧前端；新前端读 error.{code,message,hint}
    return JSONResponse(status_code=exc.status if exc.status >= 400 else 400,
                        content={"detail": exc.message, "error": exc.to_dict()})


_region: dict[str, str] = {"value": ""}


def _client() -> AppleMusicClient:
    """没设地区、也没 cookies 时，跟随 wrapper 登录账号的地区。"""
    from amdl.session import get_client
    cfg = load_config()
    if not cfg.get("storefront") and _region["value"]:
        cfg = {**cfg, "storefront": _region["value"]}
    return get_client(cfg)


async def _backend(cfg: dict) -> dict:
    from amdl.backends import resolve
    b = await asyncio.to_thread(resolve, cfg)
    if b["region"]:
        _region["value"] = b["region"]
    return b


def _with_launcher(cfg: dict) -> dict:
    """设置里没填启动器时，自动用随 Honeycrisp 一起带的那个（找到就记进设置）。"""
    from amdl.engine.local_instance import find_launcher
    found = find_launcher(cfg.get("local_launcher") or "")
    if found and found != cfg.get("local_launcher"):
        _update_config({"local_launcher": found})
        cfg = {**cfg, "local_launcher": found}
    return cfg


def _start_instance(cfg: dict) -> dict:
    from amdl.engine.local_instance import instance
    st = instance.start(cfg["local_launcher"], int(cfg.get("local_port") or 0),
                        int(cfg.get("local_memory") or 1024), int(cfg.get("local_smp") or 2))
    if st["state"] == "ready" and cfg.get("manager_url") != f"127.0.0.1:{st['port']}":
        _update_config({"manager_url": f"127.0.0.1:{st['port']}"})
    return st


async def _call(fn, *args, **kwargs):
    """在线程里调 Apple API，并把错误翻译成 HTTP 错误。"""
    try:
        return await asyncio.to_thread(fn, *args, **kwargs)
    except AppleApiError as e:
        raise classify(e) from None


def _gamdl_available() -> bool:
    try:
        import gamdl  # noqa: F401
        return True
    except ImportError:
        return False


def _ffmpeg() -> str | None:
    from amdl.converter import resolve_ffmpeg_executable
    return resolve_ffmpeg_executable(load_config().get("ffmpeg_path"))


# ═══════════════════════════════════════════════════════════════
# 系统
# ═══════════════════════════════════════════════════════════════

@app.get("/api/health", tags=["system"])
async def health_check():
    return {"status": "ok", "version": __version__}


@app.get("/api/version", tags=["system"])
async def get_version():
    return {"version": __version__}


@app.get("/api/status", tags=["system"])
async def get_status():
    cfg = load_config()
    b = await _backend(cfg)
    return {"backend": b, "ffmpeg": bool(_ffmpeg()), "gamdl": _gamdl_available()}


_account_cache: dict[str, Any] = {"key": None, "at": 0.0, "value": None}


async def _account_status(cfg: dict, force: bool = False) -> dict:
    """cookies 检测结果（按文件路径+修改时间缓存 10 分钟，避免每次刷新都打 Apple）。"""
    path = cfg.get("cookies_path") or ""
    if not path:
        return {"ok": False, **AppError("COOKIES_MISSING", "还没有导入 cookies").to_dict()}
    p = Path(path)
    if not p.is_file():
        return {"ok": False, **AppError("COOKIES_MISSING", f"cookies 文件不存在：{path}").to_dict()}
    key = (str(p), p.stat().st_mtime, cfg.get("language"))
    c = _account_cache
    if not force and c["key"] == key and time.time() - c["at"] < 600 and c["value"]:
        return c["value"]
    client = AppleMusicClient(p, language=cfg.get("language") or "zh-Hans")
    if not client.media_user_token:
        value = {"ok": False, **AppError("COOKIES_INVALID", "cookies 里没有 media-user-token（可能没登录就导出了）").to_dict()}
    else:
        try:
            info = await asyncio.to_thread(client.account)
            sf = info["storefront"]
            name, emoji = _STOREFRONTS.get(sf, (sf.upper(), ""))
            if info["subscription"]:
                value = {"ok": True, "storefront": sf, "storefront_name": name, "storefront_emoji": emoji,
                         "subscription": True}
            else:
                value = {"ok": False, "storefront": sf, "storefront_name": name, "subscription": False,
                         **AppError("NO_SUBSCRIPTION", "cookies 有效，但这个账号没有有效的订阅").to_dict()}
        except Exception as e:
            err = classify(e)
            value = {"ok": False, **err.to_dict()}
            if err.code == "NETWORK":       # 网络问题不缓存，下次再试
                return value
    c.update(key=key, at=time.time(), value=value)
    return value


def _dir_status(path: str) -> dict:
    p = Path(path or "")
    probe = p
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        return {"ok": False, "path": str(p), **AppError("PATH_INVALID", f"下载目录不可用：{p}").to_dict()}
    if not os.access(probe, os.W_OK):
        return {"ok": False, "path": str(p), "free": free,
                **AppError("PERMISSION", f"没有权限写入：{p}").to_dict()}
    if free < 200 * 1024 * 1024:
        return {"ok": False, "path": str(p), "free": free,
                **AppError("DISK_FULL", f"磁盘只剩 {free // 1024 // 1024} MB").to_dict()}
    return {"ok": True, "path": str(p), "free": free}


@app.get("/api/ready", tags=["system"])
async def ready(force: bool = False):
    """首页用的就绪清单：能不能下、能下到什么音质、缺什么。

    有 wrapper（任意一种）时 cookies 是可选的：歌曲信息、播放列表、歌词都能从 wrapper 拿。
    只有回退到 gamdl（AAC）时 cookies 才是必需的。"""
    from amdl.engine.local_instance import instance

    from amdl.engine.local_instance import flavor_of

    cfg = _with_launcher(load_config())
    b = await _backend(cfg)
    account = await _account_status(cfg, force)
    output = _dir_status(cfg.get("output_path") or "")
    ffmpeg = bool(_ffmpeg())
    engine = cfg.get("engine", "auto")
    lossless_backend = b["kind"] is not None
    effective = engine if engine != "auto" else ("fairplay" if lossless_backend else "gamdl")
    if effective == "fairplay":
        engine_ok = lossless_backend and ffmpeg
        account_needed = False
    else:
        engine_ok = _gamdl_available()
        account_needed = True
    can = bool(output["ok"] and engine_ok and (account.get("ok") or not account_needed))
    return {
        "can_download": can,
        "lossless": effective == "fairplay" and lossless_backend and ffmpeg,
        "engine": engine, "effective_engine": effective, "account_needed": account_needed,
        "backend": b, "instance": instance.status(),
        # 本机带了解密服务但还没登录 Apple ID：首页直接给登录框
        "service": {"available": bool(cfg.get("local_launcher")), "flavor": flavor_of(cfg.get("local_launcher") or ""),
                    "signed_in": lossless_backend},
        "log_dir": str(DATA_DIR / "logs"),
        "account": account, "output": output, "ffmpeg": ffmpeg, "gamdl": _gamdl_available(),
        "quality": cfg.get("quality"), "atmos": cfg.get("atmos"), "theme": cfg.get("theme", "system"),
        # 兼容旧前端
        "wrapper": {**b["classic"], "decrypt": lossless_backend},
    }


PRESETS = [
    {"id": "best", "quality": "alac:24:0", "atmos": "off"},
    {"id": "cd", "quality": "alac:16:44100", "atmos": "off"},
    {"id": "atmos", "quality": "alac:24:0", "atmos": "atmos"},
    {"id": "aac", "quality": "aac:256", "atmos": "off"},
]


@app.get("/api/quality/presets", tags=["system"])
async def quality_presets():
    return PRESETS


@app.get("/api/gamdl/options", tags=["system"])
async def gamdl_options():
    """gamdl 回退引擎可选的编码（没装 gamdl 时返回空）。"""
    try:
        from gamdl.interface.enums import MusicVideoCodec, SongCodec
    except ImportError:
        return {"available": False, "codec_song": [], "codec_music_video": []}
    return {"available": True, "codec_song": [c.value for c in SongCodec],
            "codec_music_video": [c.value for c in MusicVideoCodec]}


@app.get("/api/quality/ladder", tags=["system"])
async def quality_ladder():
    def label(s: q.RenditionSpec) -> str:
        if s.family == q.LOSSLESS:
            if s.sample_rate == 0:
                return "最高无损（ALAC 24-bit，不限采样率）"
            return f"ALAC {s.bit_depth}-bit / {s.sample_rate / 1000:g} kHz"
        if s.family == q.HE_AAC:
            return "HE-AAC 64 kbps"
        return f"AAC {s.kbps} kbps"
    return [{"value": s.format(), "label": label(s), "family": s.family} for s in q.LADDER]


# ═══════════════════════════════════════════════════════════════
# 账户 / Cookies
# ═══════════════════════════════════════════════════════════════

_STOREFRONTS = {
    "us": ("美国", "🇺🇸"), "cn": ("中国", "🇨🇳"), "jp": ("日本", "🇯🇵"), "tw": ("台湾", "🇹🇼"),
    "hk": ("香港", "🇭🇰"), "gb": ("英国", "🇬🇧"), "fr": ("法国", "🇫🇷"), "de": ("德国", "🇩🇪"),
    "kr": ("韩国", "🇰🇷"), "ca": ("加拿大", "🇨🇦"), "au": ("澳大利亚", "🇦🇺"), "sg": ("新加坡", "🇸🇬"),
    "in": ("印度", "🇮🇳"), "br": ("巴西", "🇧🇷"), "mx": ("墨西哥", "🇲🇽"), "es": ("西班牙", "🇪🇸"),
    "it": ("意大利", "🇮🇹"), "nl": ("荷兰", "🇳🇱"), "se": ("瑞典", "🇸🇪"), "no": ("挪威", "🇳🇴"),
    "dk": ("丹麦", "🇩🇰"), "fi": ("芬兰", "🇫🇮"), "ru": ("俄罗斯", "🇷🇺"), "tr": ("土耳其", "🇹🇷"),
    "za": ("南非", "🇿🇦"), "nz": ("新西兰", "🇳🇿"), "my": ("马来西亚", "🇲🇾"), "th": ("泰国", "🇹🇭"),
}


class CookiesCheckRequest(BaseModel):
    cookies_path: str = Field(..., description="Netscape 格式 cookies.txt 路径")
    language: str = Field(default="zh-Hans")


@app.post("/api/cookies/check", tags=["cookies"])
async def check_cookies(req: CookiesCheckRequest):
    """逐步诊断：读取文件 → 解析 → 登录令牌 → 连接 Apple → 验证账户 → 订阅。"""
    from amdl.apple.api import diagnose

    normalized = normalize_path(req.cookies_path)
    if not normalized:
        return {"valid": False, "error": "路径为空", "subscription": False, "steps": []}
    steps = await asyncio.to_thread(diagnose, normalized, req.language)
    failed = next((x for x in steps if not x["ok"]), None)
    _account_cache.update(key=None, value=None)
    sf = next((x["detail"].split("：")[-1] for x in steps if x["step"] == "验证账户" and x["ok"]), None)
    name, emoji = _STOREFRONTS.get(sf or "", ((sf or "").upper(), ""))
    sub = any(x["step"] == "订阅状态" and x["ok"] for x in steps)
    valid = failed is None or failed["step"] == "订阅状态"
    return {"valid": valid, "error": None if valid else f"{failed['step']}：{failed['detail']}",
            "subscription": sub, "storefront": sf, "storefront_name": name if sf else None,
            "storefront_emoji": emoji if sf else None, "steps": steps}


@app.post("/api/cookies/upload", tags=["cookies"])
async def upload_cookies(file: UploadFile):
    if not file.filename or not (file.filename.endswith(".txt") or "cookie" in file.filename.lower()):
        raise AppError("COOKIES_INVALID", "请上传 .txt 格式的 cookies 文件")
    target_dir = DATA_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    save_path = target_dir / "cookies.txt"
    data = await file.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise AppError("COOKIES_INVALID", "文件太大了，不像是 cookies.txt")
    if b"apple.com" not in data:
        raise AppError("COOKIES_INVALID", "文件里没有 apple.com 的 cookies")
    try:
        save_path.write_bytes(data)
    except Exception as e:
        raise classify(e) from None
    return {"path": str(save_path), "filename": file.filename}


# ═══════════════════════════════════════════════════════════════
# 搜索 / 浏览
# ═══════════════════════════════════════════════════════════════

@app.get("/api/search", tags=["catalog"])
async def search(q_: str = Query(default="", alias="q"), types: str = "songs,albums,playlists,artists",
                 limit: int = 20, offset: int = 0):
    term = q_.strip()
    if not term:
        return {"songs": [], "albums": [], "playlists": [], "artists": []}
    wanted = [t for t in types.split(",") if t in ("songs", "albums", "playlists", "artists")]
    res = await _call(_client().search, term, wanted, max(1, min(limit, 50)), max(0, offset))
    return {
        "songs": [track_summary(x) for x in res.get("songs", [])],
        "albums": [collection_summary(x, with_tracks=False) for x in res.get("albums", [])],
        "playlists": [collection_summary(x, with_tracks=False) for x in res.get("playlists", [])],
        "artists": [artist_summary(x) for x in res.get("artists", [])],
    }


@app.get("/api/resolve", tags=["catalog"])
async def resolve(url: str):
    """把链接变成前端可以跳转的目标：{type, id, storefront, song_id, library}"""
    link = parse_link(url)
    if link is None:
        raise AppError("INVALID_LINK", "不是 Apple Music 链接")
    return {"type": link.kind, "id": link.id, "storefront": link.storefront, "song_id": link.song_id,
            "library": link.library, "audio": link.is_audio}


@app.get("/api/catalog/{kind}/{item_id}", tags=["catalog"])
async def catalog(kind: str, item_id: str, storefront: str | None = None, library: bool = False):
    c = _client()
    if kind == "albums":
        return collection_summary(await _call(c.album, item_id, storefront))
    if kind == "playlists":
        return collection_summary(await _call(c.playlist, item_id, storefront, library))
    if kind == "songs":
        raw = await _call(c.song, item_id, storefront)
        return {**track_summary(raw), "albumId": (((raw.get("relationships") or {}).get("albums") or {})
                                                  .get("data") or [{}])[0].get("id")}
    if kind == "artists":
        return artist_summary(await _call(c.artist, item_id, storefront))
    raise AppError("INVALID_LINK", f"不支持的类型：{kind}")


@app.get("/api/qualities/{song_id}", tags=["catalog"])
async def song_qualities(song_id: str):
    """这首歌实际提供哪些音质（读 master playlist）。"""
    from amdl.apple.api import _http
    from amdl.engine import hls
    from amdl.engine.wrapper import get_m3u8

    cfg = load_config()
    url = ""
    b = await _backend(cfg)
    if b["kind"] == "manager":
        from amdl.backends import manager_client
        url = await asyncio.to_thread(manager_client(cfg).m3u8, song_id)
    elif cfg.get("wrapper_m3u8_from_device", True):
        url = await asyncio.to_thread(get_m3u8, WrapperConfig.from_config(cfg), song_id)
    if not url:
        raw = await _call(_client().song, song_id)
        url = ((raw.get("attributes") or {}).get("extendedAssetUrls") or {}).get("enhancedHls") or ""
    if not url:
        return {"offered": [], "error": "这首歌没有可下载的音频流"}
    try:
        text = (await asyncio.to_thread(_http, url)).decode("utf-8", "replace")
    except AppleApiError as e:
        return {"offered": [], "error": str(e)}
    return {"offered": q.offered(hls.parse_master(text, url))}


# ═══════════════════════════════════════════════════════════════
# 下载
# ═══════════════════════════════════════════════════════════════

_ID = r"^(\d{1,20}|(pl|p|i|l|ra)\.[\w-]{1,100})$"


class Source(BaseModel):
    type: Literal["albums", "songs", "playlists", "artists"]
    id: str = Field(pattern=_ID)
    storefront: str | None = Field(default=None, pattern=r"^[a-z]{2}$")
    library: bool = False
    song_id: str | None = Field(default=None, pattern=r"^\d{1,20}$")


class DownloadRequest(BaseModel):
    source: Source | None = None
    urls: list[str] = Field(default_factory=list, max_length=200)
    tracks: list[str] | None = Field(default=None, max_length=5000, description="只下载这些歌曲 id（勾选）")
    quality: str | None = None
    atmos: Literal["off", "atmos", "spatial"] | None = None
    engine: Literal["auto", "fairplay", "gamdl"] | None = None
    title: str = Field(default="", max_length=300)
    subtitle: str = Field(default="", max_length=300)
    artwork: str = Field(default="", max_length=1000)


def _web_url(kind: str, ident: str, sf: str, song_id: str | None = None) -> str:
    seg = {"albums": "album", "songs": "song", "playlists": "playlist", "artists": "artist",
           "music-videos": "music-video"}.get(kind, kind)
    url = f"https://music.apple.com/{sf}/{seg}/_/{ident}"
    return url + (f"?i={song_id}" if song_id else "")


@app.post("/api/downloads", tags=["download"])
async def create_download(req: DownloadRequest):
    """粘贴链接 / 详情页下载都走这里。没给音质就用设置里的默认值。"""
    cfg = load_config()
    urls = [u.strip() for u in req.urls if u.strip()]
    if not req.source and not urls:
        raise AppError("NOTHING_TO_DOWNLOAD", "没有要下载的内容", "粘贴一个 Apple Music 链接试试")
    links = []
    for u in urls:
        link = parse_link(u)
        if link is None:
            raise AppError("INVALID_LINK", f"不是 Apple Music 链接：{u[:120]}")
        links.append(link)
    if req.tracks is not None:
        if not req.tracks:
            raise AppError("NOTHING_TO_DOWNLOAD", "一首都没选")
        if any(not re.fullmatch(r"\d{1,20}", t) for t in req.tracks):
            raise AppError("INVALID_LINK", "曲目 id 格式不对")

    out = _dir_status(cfg.get("output_path") or "")
    if not out["ok"]:
        raise AppError(out["code"], out["message"])

    engine = (req.engine or cfg.get("engine") or "auto").lower()
    b = await _backend(cfg)
    if engine == "auto":
        engine = "fairplay" if b["kind"] else "gamdl"
    if engine == "fairplay" and not b["kind"]:
        raise AppError("WRAPPER_OFFLINE", "解密服务没有在运行（wrapper-manager 和经典 wrapper 都连不上）")
    account = await _account_status(cfg)
    if engine == "gamdl" and not account.get("ok"):
        raise AppError(account.get("code") or "COOKIES_INVALID", account.get("message") or "cookies 不可用")
    if engine == "fairplay" and not _ffmpeg():
        raise AppError("FFMPEG_MISSING", "找不到 ffmpeg")
    if engine == "gamdl" and not _gamdl_available():
        raise AppError("GHoneycrisp_MISSING", "解密服务不在线，而 gamdl 没有安装，暂时没法下载")

    quality = req.quality or cfg.get("quality") or "alac:24:0"
    if q.RenditionSpec.parse(quality) is None:
        raise AppError("INVALID_CONFIG", f"无效的音质：{quality}")
    atmos = req.atmos or cfg.get("atmos") or "off"
    created, duplicates = [], []

    def maybe_create(**kw) -> None:
        """同样的下载已经在排队 / 进行中，就不再重复建任务。"""
        from amdl.task_manager import TaskInfo
        fingerprint = TaskInfo(id="", **{k: kw[k] for k in ("engine", "quality", "atmos", "source",
                                                              "selection", "urls") if k in kw}).key
        existing = task_manager.find_active(fingerprint)
        if existing:
            duplicates.append(existing.to_dict(with_items=False))
            return
        t = task_manager.create_task(**kw)
        task_manager.enqueue_task(t.id)
        created.append(t.to_dict())

    if engine == "fairplay":
        audio_urls = [u for u, lk in zip(urls, links) if lk.is_audio]
        video_urls = [u for u, lk in zip(urls, links) if not lk.is_audio]
        if req.source or audio_urls:
            maybe_create(engine="fairplay", title=req.title, subtitle=req.subtitle, artwork=req.artwork,
                         kind=(req.source.type if req.source else "links"), quality=quality, atmos=atmos,
                         source=req.source.model_dump() if req.source else None, selection=req.tracks,
                         urls=audio_urls)
        if video_urls:
            if not _gamdl_available():
                raise AppError("GHoneycrisp_MISSING", "MV 需要 gamdl 引擎下载，但 gamdl 没有安装")
            maybe_create(engine="gamdl", title="音乐视频", subtitle=f"{len(video_urls)} 个链接",
                         kind="links", urls=video_urls, quality="", atmos="off")
    else:
        sf = (req.source.storefront if req.source else None) or cfg.get("storefront") or account.get("storefront") or "us"
        if req.source:
            s_ = req.source
            gurls = ([_web_url("songs", tid, sf) for tid in req.tracks] if req.tracks
                     else [_web_url(s_.type, s_.id, sf, s_.song_id)])
        else:
            gurls = urls
        maybe_create(engine="gamdl", title=req.title or f"{len(gurls)} 个链接", subtitle=req.subtitle,
                     artwork=req.artwork, kind=(req.source.type if req.source else "links"), quality="aac",
                     atmos="off", urls=gurls)
    return {"engine": engine, "tasks": created, "duplicates": duplicates}


@app.get("/api/tasks", tags=["tasks"])
async def list_tasks(status: str | None = None, limit: int = 100):
    return task_manager.list_tasks(status=status, limit=limit)


@app.get("/api/tasks/{task_id}", tags=["tasks"])
async def get_task(task_id: str, include_logs: bool = False):
    task = task_manager.get_task(task_id)
    if task:
        d = task.to_dict()
        if include_logs:
            d["logs"] = task.logs
        return d
    row = db.get_task(task_id)
    if not row:
        raise AppError("TASK_NOT_FOUND", "任务不存在")
    if not include_logs:
        row.pop("logs", None)
    return row


@app.get("/api/tasks/{task_id}/logs", tags=["tasks"])
async def get_task_logs(task_id: str, limit: int = 500):
    task = task_manager.get_task(task_id)
    if task:
        return {"logs": task.logs[-limit:]}
    row = db.get_task(task_id)
    if not row:
        raise AppError("TASK_NOT_FOUND", "任务不存在")
    return {"logs": (row.get("logs") or [])[-limit:]}


@app.delete("/api/tasks/{task_id}", tags=["tasks"])
async def delete_task(task_id: str):
    task_manager.delete_task(task_id)
    return {"deleted": True}


@app.post("/api/tasks/{task_id}/cancel", tags=["tasks"])
async def cancel_task(task_id: str):
    if not await task_manager.cancel_task(task_id):
        raise AppError("TASK_NOT_FOUND", "任务不存在或已经结束")
    return {"cancelled": True}


@app.post("/api/tasks/{task_id}/retry", tags=["tasks"])
async def retry_task(task_id: str):
    """失败的重试 / 中断的继续（重启后也能继续）。"""
    return task_manager.retry(task_id).to_dict()


@app.websocket("/api/ws")
async def ws_all(ws: WebSocket):
    """所有任务的事件（下载页用）。连上先推一次当前快照。"""
    await ws.accept()
    register_ws("*", ws)
    try:
        await ws.send_text(json.dumps({"type": "snapshot", "tasks": task_manager.list_tasks(limit=100)},
                                      ensure_ascii=False))
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        unregister_ws("*", ws)


@app.websocket("/api/ws/{task_id}")
async def ws_task(ws: WebSocket, task_id: str):
    await ws.accept()
    register_ws(task_id, ws)
    task = task_manager.get_task(task_id)
    if task:
        await ws.send_text(json.dumps({"type": "task", "task_id": task_id, "task": task.to_dict()},
                                      ensure_ascii=False))
        for line in task.logs[-100:]:
            await ws.send_text(json.dumps({"type": "log", "task_id": task_id, "message": line},
                                          ensure_ascii=False))
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        unregister_ws(task_id, ws)


# ═══════════════════════════════════════════════════════════════
# 历史
# ═══════════════════════════════════════════════════════════════

@app.get("/api/history", tags=["history"])
async def get_history(limit: int = 100):
    return task_manager.list_tasks(limit=limit)


@app.delete("/api/history", tags=["history"])
async def clear_history():
    for task_id in list(task_manager._tasks.keys()):
        await task_manager.cancel_task(task_id)
    task_manager._tasks.clear()
    return {"deleted": db.clear_history()}


# ═══════════════════════════════════════════════════════════════
# 配置
# ═══════════════════════════════════════════════════════════════

@app.get("/api/config", tags=["config"])
async def get_config():
    return load_config()


@app.put("/api/config", tags=["config"])
async def update_config(updates: dict[str, Any]):
    """逐项校验后保存；值为 null 表示恢复这一项的默认值。"""
    cfg = _update_config(updates)
    from amdl.session import reset
    reset()
    if "cookies_path" in updates or "language" in updates:
        _account_cache.update(key=None, value=None)
    return cfg


@app.get("/api/config/path", tags=["config"])
async def get_config_path():
    return {"path": str(CONFIG_PATH)}


@app.post("/api/config/reset", tags=["config"])
async def reset_config():
    keep = {k: load_config().get(k) for k in ("cookies_path", "output_path")}
    save_config({**DEFAULT_CONFIG, **{k: v for k, v in keep.items() if v}})
    return load_config()


@app.post("/api/wrapper/test", tags=["system"])
async def test_wrapper(cfg: dict[str, Any] | None = None):
    merged = {**load_config(), **(cfg or {})}
    return await _backend(merged)


@app.get("/api/instance", tags=["wrapper"])
async def instance_status():
    from amdl.engine.local_instance import instance
    return instance.status()


@app.post("/api/instance/start", tags=["wrapper"])
async def instance_start():
    """启动本机的 wrapper-manager-qemu.exe，等到它能响应为止（最长 4 分钟）。"""
    cfg = _with_launcher(load_config())
    if not cfg.get("local_launcher"):
        raise AppError("PATH_INVALID", "还没有解密服务", "在「无损与全景声」里点「一键安装解密服务」")
    st = await asyncio.to_thread(_start_instance, cfg)
    if st["state"] == "failed":
        raise AppError("WRAPPER_OFFLINE", st["error"] or "启动失败",
                       "打开 Windows 功能里的「Windows 虚拟机监控程序平台」可以大幅加快启动；详情看日志")
    return st


class InstallRequest(BaseModel):
    dir: str | None = Field(default=None, max_length=500)
    source: str | None = Field(default=None, max_length=1000)   # 用户自己下载的 zip 或 wrapper-lite-qemu.exe


@app.post("/api/instance/install", tags=["wrapper"])
async def instance_install(req: InstallRequest):
    """一键下载官方 wrapper-lite Windows 包（自带 QEMU）并解压，然后把启动器路径写进设置。"""
    from amdl.engine.local_instance import LoginError, instance

    target = normalize_path(req.dir) if req.dir else None
    source = normalize_path(req.source) if req.source else None
    try:
        r = await asyncio.to_thread(instance.install, target, source)
    except LoginError as e:
        if source:
            raise AppError("BAD_INPUT", str(e), "选择官方的 wrapper-lite-qemu-windows-x86_64.zip，或解压后的 wrapper-lite-qemu.exe") from None
        raise AppError("NETWORK", str(e), "可以在浏览器里打开官方下载页手动下载，再点「选择已下载的文件」") from None
    _update_config({"local_launcher": r["launcher"], "local_port": 0, "decrypt_backend": "auto"})
    return r


@app.post("/api/instance/stop", tags=["wrapper"])
async def instance_stop():
    from amdl.engine.local_instance import instance
    await asyncio.to_thread(instance.stop)
    return instance.status()


class ManagerLogin(BaseModel):
    username: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, pattern=r"^\d{6}$")


@app.post("/api/manager/login", tags=["wrapper"])
async def manager_login(req: ManagerLogin):
    """在 wrapper-manager 上登录 Apple ID（需要订阅）。密码只转发给本机的 wrapper，Honeycrisp 不保存。
    第一次调用如果返回 need_code，让用户输入手机上收到的 6 位验证码再调一次。"""
    from amdl.backends import manager_client
    from amdl.engine.local_instance import LoginError, flavor_of, instance
    from amdl.engine.wrapper_http import ManagerError

    cfg = _with_launcher(load_config())
    if cfg.get("local_launcher") and flavor_of(cfg["local_launcher"]) == "lite":
        # wrapper-lite：在虚拟机控制台里登录，第二次调用把验证码写进去
        try:
            if req.code:
                return await asyncio.to_thread(instance.lite_code, req.code)
            return await asyncio.to_thread(instance.lite_login, cfg["local_launcher"], req.username.strip(),
                                           req.password, int(cfg.get("local_port") or 0),
                                           int(cfg.get("local_memory") or 1024), int(cfg.get("local_smp") or 2))
        except LoginError as e:
            raise AppError("COOKIES_INVALID", f"登录失败：{e}", "检查 Apple ID、密码和验证码；详情在「启动器输出」里") from None
        finally:
            _region["value"] = ""

    client = manager_client(cfg)
    try:
        r = await asyncio.to_thread(client.login, req.username.strip(), req.password, req.code)
    except ManagerError as e:
        if e.status == 404:
            raise AppError("WRAPPER_OFFLINE", "这个 wrapper 不支持在 Honeycrisp 里登录（它是 wrapper-lite）",
                           "wrapper-lite 需要在它自己那边用 --login 登录") from None
        msg = str(e)
        raise AppError("COOKIES_INVALID" if "password" in msg.lower() or "auth" in msg.lower() else "WRAPPER_OFFLINE",
                       f"登录失败：{msg}", "检查 Apple ID、密码和验证码；连续失败请稍后再试") from None
    return r


@app.post("/api/manager/logout", tags=["wrapper"])
async def manager_logout(body: dict[str, str]):
    from amdl.backends import manager_client
    from amdl.engine.wrapper_http import ManagerError
    try:
        await asyncio.to_thread(manager_client(load_config()).logout, body.get("username", ""))
    except ManagerError as e:
        raise AppError("WRAPPER_OFFLINE", f"退出失败：{e}") from None
    return {"ok": True}


# ═══════════════════════════════════════════════════════════════
# 工具：ALAC 完整性检查 / 清理 / 更新
# ═══════════════════════════════════════════════════════════════

class AlacCheckRequest(BaseModel):
    path: str
    repair: bool = False


@app.post("/api/alac/check", tags=["tools"])
async def alac_check(req: AlacCheckRequest):
    """检查（可选修复）一个 m4a，或一个文件夹里所有 m4a 的 ALAC 转义帧。"""
    from amdl.engine.alac import check_file

    p = Path(normalize_path(req.path) or "")
    if not req.path.strip() or not p.exists():
        raise AppError("PATH_INVALID", f"路径不存在：{p}")
    files = [p] if p.is_file() else sorted(p.rglob("*.m4a"))[:2000]

    def run() -> list[dict]:
        out = []
        for f in files:
            try:
                r = check_file(f, repair=req.repair)
            except Exception as e:
                out.append({"path": str(f), "status": "error", "error": str(e)})
                continue
            if r is not None:
                out.append({"path": str(f), **r.to_dict()})
        return out

    results = await asyncio.to_thread(run)
    bad = [r for r in results if r.get("status") not in ("clean",)]
    return {"checked": len(results), "problems": len(bad), "results": bad[:500]}


@app.post("/api/cleanup", tags=["system"])
async def cleanup(clear_output: bool = False):
    config = load_config()
    temp_path = Path(config.get("temp_path", "./temp"))
    output_path = Path(config.get("output_path", "./Apple Music"))
    results = {"temp_deleted": 0, "output_deleted": 0}
    if temp_path.exists():
        for f in temp_path.glob("*"):
            try:
                if f.is_dir():
                    shutil.rmtree(f, ignore_errors=True)
                else:
                    f.unlink()
                results["temp_deleted"] += 1
            except Exception:
                pass
    if clear_output:
        resolved = output_path.expanduser().resolve()
        home = Path.home().resolve()
        if resolved in {Path(resolved.anchor), home, home.parent}:
            raise AppError("PATH_INVALID", f"为了安全，拒绝清空过宽的目录：{resolved}")
        if output_path.exists():
            count = 0
            for f in output_path.rglob("*"):
                if f.is_file():
                    try:
                        f.unlink()
                        count += 1
                    except Exception:
                        pass
            for d in sorted(output_path.rglob("*"), reverse=True):
                if d.is_dir() and d != output_path:
                    try:
                        d.rmdir()
                    except Exception:
                        pass
            results["output_deleted"] = count
    return {"success": True, **results}


@app.get("/api/update/check", tags=["system"])
async def check_update():
    import urllib.request

    try:
        req = urllib.request.Request("https://api.github.com/repos/DerekH-233/Honeycrisp/releases/latest",
                                     headers={"User-Agent": "Honeycrisp"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            latest = json.loads(resp.read().decode()).get("tag_name", "").lstrip("v")
    except Exception:
        return {"current": __version__, "latest": None, "has_update": False,
                "error": "检查失败，请检查网络连接", "release_url": "https://github.com/DerekH-233/Honeycrisp/releases"}
    newer = _version_newer(latest, __version__)
    return {"current": __version__, "latest": latest, "has_update": newer, "error": None,
            "release_url": f"https://github.com/DerekH-233/Honeycrisp/releases/tag/v{latest}" if newer else None}


def _version_newer(latest: str, current: str) -> bool:
    try:
        return [int(x) for x in latest.split(".")] > [int(x) for x in current.split(".")]
    except (ValueError, AttributeError):
        return False


@app.exception_handler(Exception)
async def global_exception_handler(request: Any, exc: Exception) -> JSONResponse:
    log.exception("未处理的异常：%s", getattr(request, "url", ""), exc_info=exc)
    err = classify(exc)
    return JSONResponse(status_code=err.status if err.status >= 400 else 500,
                        content={"detail": err.message, "error": err.to_dict()})



# ═══════════════════════════════════════════════════════════════
# 界面：后端直接提供 gui/out 的静态页面（同一个端口，不再单独起前端服务器）
# ═══════════════════════════════════════════════════════════════

def mount_gui(gui_dir: Path) -> None:
    """在所有 API 路由之后注册；/detail?type=… 这种干净地址映射到 detail.html。"""
    from fastapi.responses import FileResponse

    root = gui_dir.resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    async def gui(full_path: str):
        if full_path.startswith("api/"):
            return JSONResponse(status_code=404, content={"detail": "Not Found"})
        clean = full_path.strip("/")
        candidates = [root / clean] if clean and "." in Path(clean).name else []
        candidates += [root / f"{clean}.html", root / clean / "index.html"] if clean else [root / "index.html"]
        for c in candidates:
            try:
                c = c.resolve()
            except OSError:
                continue
            if c.is_file() and (c == root or root in c.parents):
                headers = {"Cache-Control": "no-cache"} if c.suffix == ".html" else \
                    {"Cache-Control": "public, max-age=31536000, immutable"}
                return FileResponse(c, headers=headers)
        nf = root / "404.html"
        return FileResponse(nf, status_code=404) if nf.is_file() else JSONResponse(status_code=404, content={})
