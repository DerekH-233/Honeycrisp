"""Core download API — thin wrapper around gamdl's embedding API.

Can be called from:
- CLI (click → core_downloader)
- GUI (QThread → core_downloader)

All Apple Music API / download / decryption / tagging is handled by gamdl.
Honeycrisp adds: logging callback, progress callback, and post-download format conversion.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import sys
from pathlib import Path
from typing import Callable

# gamdl 用“抛异常”来表示“这条跳过，不算失败”（文件已存在、被过滤规则排除、
# 只下歌词模式等）。以前这里一律当成失败，于是重新下载同一批歌曲时，
# 明明文件都在本地，任务却显示“已完成 + 一堆错误”。
_SKIP_EXCEPTIONS = {
    "GamdlDownloaderMediaFileExistsError",
    "GamdlDownloaderSyncedLyricsOnlyError",
    "GamdlInterfaceFlatFilterExcludedError",
}

from gamdl.api import AppleMusicApi
from gamdl.downloader import (
    AppleMusicBaseDownloader,
    AppleMusicDownloader,
    AppleMusicMusicVideoDownloader,
    AppleMusicSongDownloader,
    AppleMusicUploadedVideoDownloader,
    DownloadMode,
)
from gamdl.interface import (
    AppleMusicBaseInterface,
    AppleMusicInterface,
    AppleMusicMusicVideoInterface,
    AppleMusicSongInterface,
    AppleMusicUploadedVideoInterface,
    CoverFormat,
    MusicVideoCodec,
    SongCodec,
    SyncedLyricsFormat,
    UploadedVideoQuality,
)


# ── Monkey-patch: 绕过 gamdl 的 multiprocessing（PyInstaller 不兼容）──
def _patch_gamdl_downloader():
    """将 gamdl 的 multiprocessing 下载替换为 asyncio.to_thread 直接调用"""
    from gamdl.downloader.base import _download_ytdlp_process

    async def _fixed_download(self, stream_url: str, download_path: str) -> None:
        result_queue = queue.Queue()

        def _run():
            _download_ytdlp_process(stream_url, download_path, self.silent, result_queue)

        await asyncio.to_thread(_run)

        try:
            status, error_repr, error_traceback = result_queue.get_nowait()
        except queue.Empty:
            return

        if status == "error":
            raise RuntimeError(f"yt-dlp failed: {error_repr}\n{error_traceback}")

    AppleMusicBaseDownloader._download_ytdlp_async = _fixed_download

_patch_gamdl_downloader()

# ── type aliases ──────────────────────────────────────────────
LogCallback = Callable[[str], None]


# ── in-memory logger that pipes to a GUI/text callback ───────
class CallbackHandler(logging.Handler):
    """logging Handler that emits formatted records to a callback."""

    def __init__(self, callback: LogCallback, level: int = logging.DEBUG) -> None:
        super().__init__(level)
        self.callback = callback

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.callback(msg)
        except Exception:
            self.handleError(record)


def _setup_logger(
    name: str,
    level: str = "INFO",
    callback: LogCallback | None = None,
) -> logging.Logger:
    """Configure a logger; routes to callback if given, else stdout."""
    logger = logging.getLogger(name)
    logger.setLevel(level)
    logger.handlers.clear()

    if callback:
        handler = CallbackHandler(callback)
        handler.setFormatter(logging.Formatter("%(message)s"))
    else:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("[%(levelname)s] %(message)s"))
    logger.addHandler(handler)
    return logger


# ── main download orchestrator ───────────────────────────────
def download_urls(
    *,
    # required
    urls: list[str],
    cookies_path: Path,
    # optional – paths
    output_path: Path = Path("./Apple Music"),
    temp_path: Path = Path("./temp"),
    wvd_path: Path | None = None,
    # optional – binaries
    nm3u8dlre_path: str = "N_m3u8DL-RE",
    ffmpeg_path: str = "ffmpeg",
    # optional – modes
    download_mode: DownloadMode = DownloadMode.YTDLP,
    # optional – codec / format
    codec_song: SongCodec = SongCodec.AAC_WEB,
    codec_music_video: MusicVideoCodec = MusicVideoCodec.H264,
    quality_post: UploadedVideoQuality = UploadedVideoQuality.BEST,
    synced_lyrics_format: SyncedLyricsFormat = SyncedLyricsFormat.LRC,
    cover_format: CoverFormat = CoverFormat.JPG,
    cover_size: int = 1200,
    truncate: int | None = None,
    # optional – conversion
    audio_format: str | None = None,
    video_format: str | None = None,
    # optional – templates
    template_folder_album: str = "{album_artist}/{album}",
    template_folder_compilation: str = "Compilations/{album}",
    template_file_single_disc: str = "{track:02d} {title}",
    template_file_multi_disc: str = "{disc}-{track:02d} {title}",
    template_folder_no_album: str = "{artist}/Unknown Album",
    template_file_no_album: str = "{title}",
    template_file_playlist: str = "Playlists/{playlist_artist}/{playlist_title}",
    template_date: str = "%Y-%m-%dT%H:%M:%SZ",
    exclude_tags: str | None = None,
    # optional – booleans
    overwrite: bool = False,
    save_cover: bool = False,
    save_playlist: bool = False,
    synced_lyrics_only: bool = False,
    no_synced_lyrics: bool = False,
    disable_music_video_skip: bool = False,
    read_urls_as_txt: bool = False,
    artist_media_type: str = "all-albums",
    no_exceptions: bool = True,
    # optional – API
    language: str = "en-US",
    # optional – logging (if not provided, writes to stdout)
    log_callback: LogCallback | None = None,
    log_level: str = "INFO",
    # optional – progress tracking
    progress_callback: Callable[[int, int], None] | None = None,
) -> int:
    """Download tracks from Apple Music URLs via gamdl.

    Returns the number of errors encountered (0 = success).

    Note: mp4decrypt_path, mp4box_path, and remux_mode are no longer needed
    as gamdl handles everything internally.
    """
    return asyncio.run(
        _download_urls_async(
            urls=urls,
            cookies_path=cookies_path,
            output_path=output_path,
            temp_path=temp_path,
            wvd_path=wvd_path,
            nm3u8dlre_path=nm3u8dlre_path,
            ffmpeg_path=ffmpeg_path,
            download_mode=download_mode,
            codec_song=codec_song,
            codec_music_video=codec_music_video,
            quality_post=quality_post,
            synced_lyrics_format=synced_lyrics_format,
            cover_format=cover_format,
            cover_size=cover_size,
            truncate=truncate,
            audio_format=audio_format,
            video_format=video_format,
            template_folder_album=template_folder_album,
            template_folder_compilation=template_folder_compilation,
            template_file_single_disc=template_file_single_disc,
            template_file_multi_disc=template_file_multi_disc,
            template_folder_no_album=template_folder_no_album,
            template_file_no_album=template_file_no_album,
            template_file_playlist=template_file_playlist,
            template_date=template_date,
            exclude_tags=exclude_tags,
            overwrite=overwrite,
            save_cover=save_cover,
            save_playlist=save_playlist,
            synced_lyrics_only=synced_lyrics_only,
            no_synced_lyrics=no_synced_lyrics,
            read_urls_as_txt=read_urls_as_txt,
            no_exceptions=no_exceptions,
            language=language,
            log_callback=log_callback,
            log_level=log_level,
            progress_callback=progress_callback,
            artist_media_type=artist_media_type,
        )
    )


async def _download_urls_async(
    *,
    urls: list[str],
    cookies_path: Path,
    output_path: Path = Path("./Apple Music"),
    temp_path: Path = Path("./temp"),
    wvd_path: Path | None = None,
    nm3u8dlre_path: str = "N_m3u8DL-RE",
    ffmpeg_path: str = "ffmpeg",
    download_mode: DownloadMode = DownloadMode.YTDLP,
    codec_song: SongCodec = SongCodec.AAC_WEB,
    codec_music_video: MusicVideoCodec = MusicVideoCodec.H264,
    quality_post: UploadedVideoQuality = UploadedVideoQuality.BEST,
    synced_lyrics_format: SyncedLyricsFormat = SyncedLyricsFormat.LRC,
    cover_format: CoverFormat = CoverFormat.JPG,
    cover_size: int = 1200,
    truncate: int | None = None,
    audio_format: str | None = None,
    video_format: str | None = None,
    template_folder_album: str = "{album_artist}/{album}",
    template_folder_compilation: str = "Compilations/{album}",
    template_file_single_disc: str = "{track:02d} {title}",
    template_file_multi_disc: str = "{disc}-{track:02d} {title}",
    template_folder_no_album: str = "{artist}/Unknown Album",
    template_file_no_album: str = "{title}",
    template_file_playlist: str = "Playlists/{playlist_artist}/{playlist_title}",
    template_date: str = "%Y-%m-%dT%H:%M:%SZ",
    exclude_tags: str | None = None,
    overwrite: bool = False,
    save_cover: bool = False,
    save_playlist: bool = False,
    synced_lyrics_only: bool = False,
    no_synced_lyrics: bool = False,
    read_urls_as_txt: bool = False,
    artist_media_type: str = "all-albums",
    no_exceptions: bool = True,
    language: str = "en-US",
    log_callback: LogCallback | None = None,
    log_level: str = "INFO",
    progress_callback: Callable[[int, int], None] | None = None,
    cancel_event: asyncio.Event | None = None,
) -> int:
    """Async implementation of download_urls using gamdl embedding API."""
    logger = _setup_logger("amdl.core", log_level, log_callback)

    # ── normalize path types & make absolute ──────────────
    temp_path = Path(temp_path).resolve()
    output_path = Path(output_path).resolve()
    temp_path.mkdir(parents=True, exist_ok=True)
    output_path.mkdir(parents=True, exist_ok=True)
    logger.info(f"输出目录: {output_path}")

    # ── expand txt files ─────────────────────────────────
    if read_urls_as_txt:
        expanded: list[str] = []
        for u in urls:
            p = Path(u)
            if p.exists():
                expanded.extend(p.read_text(encoding="utf-8").splitlines())
            else:
                expanded.append(u)
        urls = expanded

    # ── parse exclude_tags ───────────────────────────────
    exclude_tags_list: list[str] | None = None
    if exclude_tags:
        exclude_tags_list = [t.strip().lower() for t in exclude_tags.split(",") if t.strip()]

    # ── initialise gamdl API ─────────────────────────────
    try:
        apple_music_api = await AppleMusicApi.create_from_netscape_cookies(
            cookies_path=str(cookies_path),
            language=language,
        )
    except Exception as e:
        logger.critical(f"Failed to initialise Apple Music API: {e}")
        return 1

    if not apple_music_api.active_subscription:
        logger.critical("No active Apple Music subscription found — cannot download")
        return 1

    # ── auto-detect WVD 文件 ───────────────────────────────
    resolved_wvd = str(wvd_path) if wvd_path else None
    if not resolved_wvd:
        import sys
        for candidate in [
            Path(sys.executable).parent / "device.wvd" if getattr(sys, "frozen", False) else None,
            Path.cwd() / "device.wvd",
        ]:
            if candidate and candidate.exists():
                resolved_wvd = str(candidate)
                logger.info(f"Auto-detected WVD: {resolved_wvd}")
                break

    # ── build gamdl interface stack ──────────────────────
    base_interface = await AppleMusicBaseInterface.create(
        apple_music_api=apple_music_api,
        cover_format=cover_format,
        cover_size=cover_size,
        wvd_path=resolved_wvd,
    )

    # 艺术家下载范围（默认全部专辑）
    from gamdl.interface.enums import ArtistMediaType
    def _pick_artist_media_type(types, metadata):
        for t in types:
            if t.value == artist_media_type:
                return t
        return types[0]

    song_interface = AppleMusicSongInterface(
        base=base_interface,
        synced_lyrics_format=synced_lyrics_format,
        codec_priority=[codec_song],
    )
    music_video_interface = AppleMusicMusicVideoInterface(
        base=base_interface,
        codec_priority=[codec_music_video],
    )
    uploaded_video_interface = AppleMusicUploadedVideoInterface(
        base=base_interface,
        quality=quality_post,
    )

    interface = AppleMusicInterface(
        song=song_interface,
        music_video=music_video_interface,
        uploaded_video=uploaded_video_interface,
    )
    # 艺术家下载：设回调（选范围 + 返回全部条目）
    interface.artist_select_media_type_function = _pick_artist_media_type
    interface.artist_select_items_function = lambda media_type, items: items

    # ── build gamdl downloader stack ─────────────────────
    base_downloader = AppleMusicBaseDownloader(
        interface=interface,
        output_path=str(output_path),
        temp_path=str(temp_path),
        nm3u8dlre_path=nm3u8dlre_path,
        ffmpeg_path=ffmpeg_path,
        download_mode=download_mode,
        album_folder_template=template_folder_album,
        compilation_folder_template=template_folder_compilation,
        no_album_folder_template=template_folder_no_album,
        playlist_folder_template=template_file_playlist,
        single_disc_file_template=template_file_single_disc,
        multi_disc_file_template=template_file_multi_disc,
        no_album_file_template=template_file_no_album,
        playlist_file_template="{playlist_title}",
        date_tag_template=template_date,
        exclude_tags=exclude_tags_list,
        truncate=truncate,
    )

    song_downloader = AppleMusicSongDownloader(base=base_downloader)
    mv_downloader = AppleMusicMusicVideoDownloader(base=base_downloader)
    uv_downloader = AppleMusicUploadedVideoDownloader(base=base_downloader)

    downloader = AppleMusicDownloader(
        song=song_downloader,
        music_video=mv_downloader,
        uploaded_video=uv_downloader,
        overwrite=overwrite,
        save_cover=save_cover,
        save_playlist=save_playlist,
        no_synced_lyrics=no_synced_lyrics,
        synced_lyrics_only=synced_lyrics_only,
    )

    # ── collect all download items first for progress ────
    all_items: list = []
    skipped_count = 0
    error_count = 0
    for url in urls:
        logger.info(f'Parsing "{url}"')
        try:
            async for item in downloader.get_download_item_from_url(url):
                # 专辑/播放列表的“容器条目”不产生任何文件（例如带 ?i= 的单曲链接
                # 会同时解析出它所属的专辑）。gamdl 自己的命令行也会直接跳过；
                # 以前这里当成“路径未生成”的错误，于是下载成功的任务也报错。
                if getattr(item.media, "partial", False):
                    skipped_count += 1
                    continue
                all_items.append(item)
        except Exception as e:
            error_count += 1
            logger.error(f'Failed to parse "{url}": {e}', exc_info=not no_exceptions)
            continue

    parse_errors = error_count
    downloaded_files: list[str] = []
    total_tracks = len(all_items) if all_items else 1
    error_count = 0
    completed = 0

    # ── download each item ───────────────────────────────
    for item in all_items:
        # 检查取消信号
        if cancel_event and cancel_event.is_set():
            logger.info("Download cancelled by user")
            break

        # 跳过错误项
        if item.media.error:
            error_count += 1
            logger.error(f'解析失败: {item.media.error}')
            continue

        # 没有可写出路径的条目（例如编码失败）：算作“跳过”，不算失败
        if not item.final_path:
            skipped_count += 1
            logger.warning('Skipping item with no final_path (possibly encoding error)')
            continue

        meta = item.media.media_metadata
        title = meta.get("attributes", {}).get("name", "unknown") if isinstance(meta, dict) else "unknown"
        logger.info(f'Downloading "{title}"')

        try:
            await downloader.download(item)
            completed += 1
            if getattr(item, "final_path", None):
                downloaded_files.append(str(item.final_path))
            if progress_callback:
                progress_callback(completed, total_tracks)
        except Exception as e:
            # gamdl 用异常表示“跳过”：文件已存在时抛 MediaFileExistsError。
            # 以前这里一律算失败，于是重新下载同一批歌曲会显示“已完成 + 一堆错误”。
            if type(e).__name__ in _SKIP_EXCEPTIONS:
                skipped_count += 1
                completed += 1
                if getattr(item, "final_path", None):
                    downloaded_files.append(str(item.final_path))
                logger.info(f'Skipping "{title}": {e}')
                if progress_callback:
                    progress_callback(completed, total_tracks)
                continue
            error_count += 1
            logger.error(f'Failed to download "{title}": {e}', exc_info=not no_exceptions)

    # ── format conversion (post-processing) ────────────
    if audio_format or video_format:
        try:
            from amdl.converter import convert_downloaded_files, resolve_ffmpeg_executable
            exe = resolve_ffmpeg_executable(ffmpeg_path)
            if not exe:
                logger.warning("格式转换需要 FFmpeg，但未找到。请安装 FFmpeg 并添加到 PATH，或在设置中指定路径。")
                logger.warning("下载地址: https://ffmpeg.org/download.html")
            else:
                logger.info(f"开始格式转换 (FFmpeg: {exe})...")
                convert_downloaded_files(
                    downloaded_files,
                    audio_format or "",
                    video_format or "",
                    exe,
                    logger.info if log_callback else (lambda m: None),
                )
        except Exception as e:
            logger.error(f"格式转换失败: {e}", exc_info=not no_exceptions)

    if skipped_count:
        logger.info(f"{skipped_count} 个条目已跳过（本地已存在或无需下载）")
    error_count += parse_errors
    if parse_errors:
        logger.error(f"{parse_errors} 个链接解析失败，未能加入本次任务")
    logger.info(f"Done ({error_count} error(s))")
    return error_count
