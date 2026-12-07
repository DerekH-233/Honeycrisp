"""配置持久化管理 —— 读写 ~/.honeycrisp/config.json"""
from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any, Callable

from amdl.appdirs import DATA_DIR
from amdl.utils import normalize_path

CONFIG_DIR = DATA_DIR
CONFIG_PATH = CONFIG_DIR / "config.json"

DEFAULT_CONFIG: dict = {
    # ── 账户 ──
    "cookies_path": "",
    "language": "zh-Hans",
    "storefront": "",                      # 空 = 跟随账户
    # ── 下载引擎 ──
    "engine": "auto",                      # auto | fairplay | gamdl
    "decrypt_backend": "auto",             # auto | manager（HTTP+本机解密）| classic（TCP 10020）
    "manager_url": "127.0.0.1:8080",
    "local_launcher": "",                  # wrapper-manager-qemu.exe 的路径；设了就由 Honeycrisp 负责启动
    "local_autostart": True,
    "local_port": 0,                       # 0 = 按启动器类型自动（wrapper-lite 12340 / manager 8080）
    "local_memory": 1024,
    "local_smp": 2,
    "wrapper_host": "127.0.0.1",
    "wrapper_decrypt_port": 10020,
    "wrapper_m3u8_port": 20020,
    "wrapper_m3u8_from_device": True,
    "segment_concurrency": 6,
    # ── 音质 ──
    "quality": "alac:24:0",                # 上限；见 engine/quality.py
    "atmos": "off",                        # off | atmos | spatial
    "ask_quality": False,                  # 每次下载前弹出音质选择（默认不问，直接下）
    # ── 路径与命名 ──
    "output_path": str(Path.home() / "Music" / "Apple Music"),
    "temp_path": str(DATA_DIR / "temp"),
    "album_output_path": "",
    "playlist_output_path": "",
    "single_output_path": "",
    "album_folder_template": "{albumartist}/{album}",
    "album_file_template": "{track:02d} {title}",
    "album_file_template_multi_disc": "{disc}-{track:02d} {title}",
    "playlist_folder_template": "Playlists/{playlist}",
    "playlist_file_template": "{index:02d} {artist} - {title}",
    "single_folder_template": "{artist}/{album}",
    "single_file_template": "{track:02d} {title}",
    "drop_ep_single_suffix": False,
    "quality_subfolder": True,             # 每种音质一个子文件夹：Hi-Res Lossless / Dolby Atmos / AAC…
    "album_date": "full",                  # full | year | none
    "overwrite": False,
    # ── 歌词与封面 ──
    "download_lyrics": True,               # 另存歌词文件
    "embed_lyrics": True,
    "lyrics_format": "lrc",                # lrc | lrc-word | ttml | txt
    "embed_cover": True,
    "save_cover": True,                    # 另存 Cover.jpg
    "cover_size": 1400,
    "cover_format": "jpg",
    "save_motion_cover": False,            # 另存动态封面 Cover.mp4
    # ── 完整性 ──
    "check_alac": True,
    "repair_alac": True,
    # ── 下载后转换 ──
    "audio_format": None,
    "video_format": None,
    # ── 界面 ──
    "theme": "system",                     # system | dark | light
    # ── gamdl 回退引擎（没有 wrapper 时下载 AAC / MV） ──
    "wvd_path": "",
    "codec_song": "aac-web",
    "codec_music_video": "h264",
    "download_mode": "ytdlp",
    "synced_lyrics_format": "lrc",
    "save_playlist": True,
    "artist_media_type": "all-albums",
    "template_folder_album": "{album_artist}/{album}",
    "template_folder_compilation": "Compilations/{album}",
    "template_file_single_disc": "{track:02d} {title}",
    "template_file_multi_disc": "{disc}-{track:02d} {title}",
    "template_folder_no_album": "{artist}/Unknown Album",
    "template_file_no_album": "{title}",
    "template_file_playlist": "Playlists/{playlist_artist}/{playlist_title}",
    "truncate": None,
    "exclude_tags": None,
}

# 旧版本的键 → 新键（只在新键还没出现时迁移一次）
_MIGRATIONS = {
    "synced_lyrics_format": ("lyrics_format", lambda v: v if v in ("lrc", "ttml") else "lrc"),
}

_CHOICES = {
    "engine": {"auto", "fairplay", "gamdl"},
    "decrypt_backend": {"auto", "manager", "classic"},
    "theme": {"system", "dark", "light"},
    "atmos": {"off", "atmos", "spatial"},
    "album_date": {"full", "year", "none"},
    "lyrics_format": {"lrc", "lrc-word", "ttml", "txt"},
    "cover_format": {"jpg", "png"},
}


_lock = threading.RLock()


# ── 每个键的类型与取值范围（PUT /api/config 逐项校验） ─────────────────
def _choice(*vals: str) -> Callable[[Any], str | None]:
    return lambda v: None if v in vals else f"只能是 {' / '.join(vals)}"


def _int(lo: int, hi: int) -> Callable[[Any], str | None]:
    return lambda v: None if isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi else f"需要 {lo}~{hi} 的整数"


def _bool(v: Any) -> str | None:
    return None if isinstance(v, bool) else "需要 true / false"


def _str(max_len: int = 1024) -> Callable[[Any], str | None]:
    return lambda v: None if isinstance(v, str) and len(v) <= max_len else f"需要不超过 {max_len} 个字符的文本"


def _opt_str(v: Any) -> str | None:
    return None if v is None or (isinstance(v, str) and len(v) <= 64) else "需要文本或留空"


def _quality(v: Any) -> str | None:
    from amdl.engine.quality import RenditionSpec
    return None if isinstance(v, str) and RenditionSpec.parse(v) else "格式应为 alac:24:96000 或 aac:256"


def _storefront(v: Any) -> str | None:
    return None if isinstance(v, str) and (v == "" or (len(v) == 2 and v.isalpha())) else "两个字母的地区代码（如 cn、us），或留空"


def _template(v: Any) -> str | None:
    if not isinstance(v, str) or not v.strip():
        return "模板不能为空"
    if len(v) > 300 or ".." in v or v.strip().startswith(("/", "\\")) or re.match(r"^\s*[A-Za-z]:", v):
        return "模板只能是相对路径，不能包含 .. 或盘符"
    return None


SCHEMA: dict[str, Callable[[Any], str | None]] = {
    "cookies_path": _str(), "language": _choice("zh-Hans", "zh-Hant", "en-US", "en-GB", "ja", "ko"),
    "storefront": _storefront, "engine": _choice("auto", "fairplay", "gamdl"),
    "decrypt_backend": _choice("auto", "manager", "classic"), "manager_url": _str(255),
    "local_launcher": _str(), "local_autostart": _bool, "local_port": _int(0, 65535),
    "local_memory": _int(256, 8192), "local_smp": _int(1, 16),
    "wrapper_host": _str(255), "wrapper_decrypt_port": _int(1, 65535), "wrapper_m3u8_port": _int(1, 65535),
    "wrapper_m3u8_from_device": _bool, "segment_concurrency": _int(1, 16),
    "quality": _quality, "atmos": _choice("off", "atmos", "spatial"), "ask_quality": _bool,
    "output_path": _str(), "temp_path": _str(), "album_output_path": _str(), "playlist_output_path": _str(),
    "single_output_path": _str(),
    "album_folder_template": _template, "album_file_template": _template,
    "album_file_template_multi_disc": _template, "playlist_folder_template": _template,
    "playlist_file_template": _template, "single_folder_template": _template, "single_file_template": _template,
    "drop_ep_single_suffix": _bool, "quality_subfolder": _bool, "album_date": _choice("full", "year", "none"), "overwrite": _bool,
    "download_lyrics": _bool, "embed_lyrics": _bool, "lyrics_format": _choice("lrc", "lrc-word", "ttml", "txt"),
    "embed_cover": _bool, "save_cover": _bool, "cover_size": _int(100, 5000), "cover_format": _choice("jpg", "png"),
    "save_motion_cover": _bool, "check_alac": _bool, "repair_alac": _bool,
    "audio_format": lambda v: None if v in (None, "flac", "mp3", "wav", "aac", "ogg") else "不支持的格式",
    "video_format": _opt_str, "theme": _choice("dark", "light", "system"),
    "wvd_path": _str(), "codec_song": _str(64), "codec_music_video": _str(64), "download_mode": _str(32),
    "synced_lyrics_format": _str(16), "save_playlist": _bool, "artist_media_type": _str(32),
    **{k: _str(300) for k in ("template_folder_album", "template_folder_compilation", "template_file_single_disc",
                              "template_file_multi_disc", "template_folder_no_album", "template_file_no_album",
                              "template_file_playlist")},
    "truncate": lambda v: None if v is None or (isinstance(v, int) and v >= 0) else "需要非负整数或留空",
    "exclude_tags": _opt_str,
}

LABELS = {"output_path": "下载目录", "cookies_path": "cookies 文件", "quality": "音质",
          "wrapper_decrypt_port": "解密端口", "wrapper_m3u8_port": "m3u8 端口"}


def validate_updates(updates: dict[str, Any]) -> dict[str, Any]:
    """逐项校验；有错就抛 AppError(INVALID_CONFIG)，消息里写明是哪一项、为什么。"""
    from amdl.errors import AppError

    clean: dict[str, Any] = {}
    for key, value in updates.items():
        if key not in DEFAULT_CONFIG:
            raise AppError("INVALID_CONFIG", f"未知配置项：{key}")
        if value is None and key not in ("audio_format", "video_format", "truncate", "exclude_tags"):
            clean[key] = DEFAULT_CONFIG[key]          # null = 恢复默认
            continue
        if isinstance(value, str) and key.endswith("_path"):
            value = normalize_path(value) or ""
        check = SCHEMA.get(key)
        problem = check(value) if check else None
        if problem:
            raise AppError("INVALID_CONFIG", f"{LABELS.get(key, key)}：{problem}")
        clean[key] = value
    return clean


def update_config(updates: dict[str, Any]) -> dict:
    with _lock:
        current = load_config()
        current.update(validate_updates(updates))
        save_config(current)
        return current


def load_config() -> dict:
    """加载配置，如果文件不存在则返回默认配置。自动修复无效的旧配置值。"""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
        return dict(DEFAULT_CONFIG)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return dict(DEFAULT_CONFIG)

    merged = dict(DEFAULT_CONFIG)
    for old, (new, fn) in _MIGRATIONS.items():
        if old in data and new not in data:
            data[new] = fn(data[old])
    merged.update(data)
    return _validate_and_fix(merged)


def _validate_and_fix(config: dict) -> dict:
    """检查配置值是否有效，无效则重置为默认值"""
    changed = False

    for key, allowed in _CHOICES.items():
        if config.get(key) not in allowed:
            config[key] = DEFAULT_CONFIG[key]
            changed = True

    from amdl.engine.quality import RenditionSpec
    if RenditionSpec.parse(config.get("quality")) is None:
        config["quality"] = DEFAULT_CONFIG["quality"]
        changed = True

    for key in ("wrapper_decrypt_port", "wrapper_m3u8_port", "segment_concurrency", "cover_size",
                "local_port", "local_memory", "local_smp"):
        try:
            config[key] = int(config.get(key) or DEFAULT_CONFIG[key])
        except (TypeError, ValueError):
            config[key] = DEFAULT_CONFIG[key]
            changed = True

    try:
        from gamdl.downloader.enums import DownloadMode
        from gamdl.interface.enums import CoverFormat, MusicVideoCodec, SongCodec, SyncedLyricsFormat
    except ImportError:
        pass
    else:
        for key, enum in (("codec_song", SongCodec), ("codec_music_video", MusicVideoCodec),
                          ("synced_lyrics_format", SyncedLyricsFormat), ("download_mode", DownloadMode)):
            if config.get(key) not in {c.value for c in enum}:
                config[key] = DEFAULT_CONFIG[key]
                changed = True
        if config.get("cover_format") not in {c.value for c in CoverFormat}:
            config["cover_format"] = DEFAULT_CONFIG["cover_format"]
            changed = True

    # 路径规范化
    for key in ("output_path", "temp_path", "cookies_path", "wvd_path", "local_launcher",
                "album_output_path", "playlist_output_path", "single_output_path"):
        raw = config.get(key)
        if raw:
            fixed = normalize_path(raw)
            if fixed and fixed != raw:
                config[key] = fixed
                changed = True

    if changed:
        save_config(config)

    return config


def save_config(config: dict) -> None:
    """保存配置到文件（先写临时文件再替换，避免写一半就断电导致配置损坏）"""
    with _lock:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        tmp_path = CONFIG_PATH.with_suffix(".json.tmp")
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, CONFIG_PATH)


def get_config_path() -> Path:
    return CONFIG_PATH
