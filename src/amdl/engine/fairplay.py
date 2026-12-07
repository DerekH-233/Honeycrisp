"""FairPlay 下载流水线（参考 cadence EngineDownloader / DownloadEngine）。

一首歌：
  拿新鲜的 enhancedHls 地址（设备优先，其次 API）
  → master 选音质（上限 + 自动回退，并记下原因）
  → media playlist → init + 分段（每段记下当时的密钥）
  → 分段并发下载，按顺序“到一段解一段”：样本发给 wrapper 解密，写回原位，
    ALAC 顺手做转义帧校验/修复，去掉加密盒子后追加到临时文件
  → ffmpeg 转成普通 m4a → 写标签 → 封面 / 歌词 / 动态封面另存
网络下载和解密是重叠进行的，不用等整个加密包下完。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from amdl.appdirs import DATA_DIR
from amdl.apple.api import AppleApiError, AppleMusicClient, _http, artwork_url, motion_cover_url
from amdl.engine import hls, lyrics as lyr, mp4, quality as q, templates as tpl
from amdl.engine.alac import AlacReport, check_sample
from amdl.engine.decrypt import DecryptBackendError, HttpBackend, TcpBackend
from amdl.engine.wrapper import WrapperConfig, WrapperError, get_m3u8
from amdl.engine.wrapper_http import WrapperHttp
from amdl.errors import AppError

EventCallback = Callable[[dict], None]


class Cancelled(Exception):
    pass


class SkipTrack(Exception):
    """不算失败的跳过（文件已存在等）。"""


# ── 选项 ──────────────────────────────────────────────────────

@dataclass
class EngineOptions:
    output_path: Path
    temp_path: Path
    ffmpeg: str = "ffmpeg"
    album_output_path: str = ""
    playlist_output_path: str = ""
    single_output_path: str = ""
    album_folder_template: str = "{albumartist}/{album}"
    album_file_template: str = "{track:02d} {title}"
    album_file_template_multi_disc: str = "{disc}-{track:02d} {title}"
    playlist_folder_template: str = "Playlists/{playlist}"
    playlist_file_template: str = "{index:02d} {artist} - {title}"
    single_folder_template: str = "{artist}/{album}"
    single_file_template: str = "{track:02d} {title}"
    drop_ep_single_suffix: bool = False
    quality_subfolder: bool = True      # 每种音质单独一个子文件夹（Hi-Res Lossless / Dolby Atmos / AAC…），互不覆盖
    album_date: str = "full"
    embed_cover: bool = True
    save_cover_file: bool = True
    cover_size: int = 1400
    cover_format: str = "jpg"
    save_motion_cover: bool = False
    embed_lyrics: bool = True
    save_lyrics_file: bool = True
    lyrics_format: str = "lrc"
    check_alac: bool = True
    repair_alac: bool = True
    overwrite: bool = False
    m3u8_from_device: bool = True
    segment_concurrency: int = 6
    wrapper: WrapperConfig = field(default_factory=WrapperConfig)
    # 设了就用 wrapper-manager（HTTP + 本机 temari 解密），否则用经典 TCP wrapper
    manager: WrapperHttp | None = None
    language: str = "zh-Hans"

    @staticmethod
    def from_config(cfg: dict, ffmpeg: str) -> "EngineOptions":
        def b(key: str, default: bool) -> bool:
            v = cfg.get(key, default)
            return bool(default if v is None else v)

        return EngineOptions(
            output_path=Path(cfg.get("output_path") or Path.home() / "Music" / "Apple Music"),
            temp_path=Path(cfg.get("temp_path") or DATA_DIR / "temp"),
            ffmpeg=ffmpeg,
            album_output_path=cfg.get("album_output_path") or "",
            playlist_output_path=cfg.get("playlist_output_path") or "",
            single_output_path=cfg.get("single_output_path") or "",
            album_folder_template=cfg.get("album_folder_template") or "{albumartist}/{album}",
            album_file_template=cfg.get("album_file_template") or "{track:02d} {title}",
            album_file_template_multi_disc=cfg.get("album_file_template_multi_disc") or "{disc}-{track:02d} {title}",
            playlist_folder_template=cfg.get("playlist_folder_template") or "Playlists/{playlist}",
            playlist_file_template=cfg.get("playlist_file_template") or "{index:02d} {artist} - {title}",
            single_folder_template=cfg.get("single_folder_template") or "{artist}/{album}",
            single_file_template=cfg.get("single_file_template") or "{track:02d} {title}",
            drop_ep_single_suffix=b("drop_ep_single_suffix", False),
            quality_subfolder=b("quality_subfolder", True),
            album_date=cfg.get("album_date") or "full",
            embed_cover=b("embed_cover", True),
            save_cover_file=b("save_cover", True),
            cover_size=int(cfg.get("cover_size") or 1400),
            cover_format=cfg.get("cover_format") or "jpg",
            save_motion_cover=b("save_motion_cover", False),
            embed_lyrics=b("embed_lyrics", True),
            save_lyrics_file=b("download_lyrics", True),
            lyrics_format=cfg.get("lyrics_format") or "lrc",
            check_alac=b("check_alac", True),
            repair_alac=b("repair_alac", True),
            overwrite=b("overwrite", False),
            m3u8_from_device=b("wrapper_m3u8_from_device", True),
            segment_concurrency=max(1, min(16, int(cfg.get("segment_concurrency") or 6))),
            wrapper=WrapperConfig.from_config(cfg),
            language=cfg.get("language") or "zh-Hans",
        )


@dataclass
class TrackJob:
    song_id: str
    kind: str = "album"                # album | playlist | single
    playlist: dict | None = None       # 歌单原始 JSON（kind == playlist 时）
    playlist_index: int = 0
    title: str = ""
    artist: str = ""


# ── 网络 ──────────────────────────────────────────────────────

def fetch(r: hls.ByteRange) -> bytes:
    headers = {}
    if r.offset is not None and r.length:
        headers["Range"] = f"bytes={r.offset}-{r.offset + r.length - 1}"
    data = _http(r.url, headers, timeout=60, retries=4)
    if r.length and len(data) > r.length:
        # 服务器忽略了 Range（返回了整个文件）
        data = data[r.offset or 0:(r.offset or 0) + r.length]
    return data


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _ensure_space(target_dir: Path, temp_dir: Path, estimated: int) -> None:
    """解密要在临时目录放一份、成品再放一份：两边都要够。"""
    need = max(estimated * 3 // 2, 64 * 1024 * 1024)
    for d in (target_dir, temp_dir):
        probe = d
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        try:
            free = shutil.disk_usage(probe).free
        except OSError:
            continue
        if free < need:
            raise AppError("DISK_FULL", f"{probe} 所在磁盘只剩 {free // 1024 // 1024} MB，"
                                        f"这首大约需要 {need // 1024 // 1024} MB")


def _run_ffmpeg(ffmpeg: str, args: list[str]) -> None:
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        proc = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-y", *args],
                              capture_output=True, creationflags=flags, timeout=900)
    except FileNotFoundError:
        raise AppError("FFMPEG_MISSING", f"找不到 ffmpeg：{ffmpeg}") from None
    except subprocess.TimeoutExpired:
        raise AppError("INTERNAL", "FFmpeg 处理超时（15 分钟）") from None
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-3:]
        raise RuntimeError("FFmpeg 失败：" + " | ".join(tail))


# ── 下载器 ────────────────────────────────────────────────────

class FairPlayDownloader:
    def __init__(self, client: AppleMusicClient, opts: EngineOptions, policy: q.QualityPolicy,
                 on_event: EventCallback, cancel: threading.Event | None = None):
        self.client = client
        self.opts = opts
        self.policy = policy
        self.emit = on_event
        self.cancel = cancel or threading.Event()
        self._albums: dict[str, dict] = {}
        self._covers: dict[str, bytes] = {}
        self._done_folders: set[str] = set()
        self.backend = HttpBackend(opts.manager) if opts.manager else TcpBackend(opts.wrapper)

    # ── 工具 ──
    def _check_cancel(self) -> None:
        if self.cancel.is_set():
            raise Cancelled()

    def _album(self, album_id: str) -> dict | None:
        if not album_id:
            return None
        if album_id not in self._albums:
            try:
                self._albums[album_id] = self.client.album(album_id)
            except AppleApiError:
                self._albums[album_id] = {}
        return self._albums[album_id] or None

    def _cover(self, template: str) -> bytes | None:
        if not template:
            return None
        if template not in self._covers:
            try:
                self._covers[template] = _http(artwork_url(template, self.opts.cover_size, self.opts.cover_format))
            except AppleApiError:
                self._covers[template] = b""
        return self._covers[template] or None

    def _base_dir(self, kind: str) -> Path:
        custom = {"album": self.opts.album_output_path, "playlist": self.opts.playlist_output_path,
                  "single": self.opts.single_output_path}.get(kind) or ""
        return Path(custom) if custom else self.opts.output_path

    def _target(self, job: TrackJob, song: dict, album: dict | None, choice: q.QualityChoice) -> Path:
        a = song.get("attributes") or {}
        al = (album or {}).get("attributes") or {}
        album_name = a.get("albumName") or al.get("name") or ""
        if self.opts.drop_ep_single_suffix:
            album_name = tpl.strip_ep_single(album_name)
        discs = 1
        rel = ((album or {}).get("relationships") or {}).get("tracks") or {}
        if rel.get("data"):
            discs = max(((t.get("attributes") or {}).get("discNumber") or 1) for t in rel["data"])
        r = choice.rendition
        pa = (job.playlist or {}).get("attributes") or {}
        values = tpl.TemplateValues(
            artist=a.get("artistName", ""), album_artist=al.get("artistName", "") or a.get("artistName", ""),
            album=album_name, title=a.get("name", ""), track=a.get("trackNumber") or 0,
            disc=a.get("discNumber") or 0, disc_count=discs, date=a.get("releaseDate") or al.get("releaseDate", ""),
            genre=(a.get("genreNames") or [""])[0], playlist=pa.get("name", ""),
            playlist_artist=pa.get("curatorName", ""), index=job.playlist_index,
            codec=choice.kind, bit_depth=r.bit_depth if r else 0, sample_rate=r.sample_rate if r else 0,
        )
        if job.kind == "playlist":
            folder_t, file_t = self.opts.playlist_folder_template, self.opts.playlist_file_template
        elif job.kind == "single":
            folder_t, file_t = self.opts.single_folder_template, self.opts.single_file_template
        else:
            folder_t = self.opts.album_folder_template
            file_t = self.opts.album_file_template_multi_disc if discs > 1 else self.opts.album_file_template
        folder = tpl.expand(folder_t, values)
        if self.opts.quality_subfolder:
            sub = tpl.sanitize(q.folder_name(self.policy, choice))
            folder = f"{folder}/{sub}" if folder else sub
        name = tpl.expand(file_t, values).replace("/", "_") or tpl.sanitize(values.title or job.song_id)
        return tpl.fit_path(self._base_dir(job.kind), folder, name, choice.extension)

    # ── 主流程 ──
    def download(self, job: TrackJob) -> dict:
        t0 = time.time()
        sid = job.song_id
        self.emit({"track": sid, "phase": "resolving", "progress": 0})
        song = self.client.song(sid)
        a = song.get("attributes") or {}
        album_rel = ((song.get("relationships") or {}).get("albums") or {}).get("data") or []
        album = self._album(album_rel[0]["id"]) if album_rel else None

        master_url = ""
        if self.opts.manager is not None:
            master_url = self.opts.manager.m3u8(sid)
        elif self.opts.m3u8_from_device:
            master_url = get_m3u8(self.opts.wrapper, sid)
        if not master_url:
            master_url = (a.get("extendedAssetUrls") or {}).get("enhancedHls") or ""
        if not master_url:
            raise AppError("NO_STREAM", "这首歌没有可下载的音频流（可能未在你的地区上架，或只能试听）")

        master = _http(master_url, timeout=30).decode("utf-8", "replace")
        variants = hls.parse_master(master, master_url)
        try:
            choice = q.choose(variants, self.policy)
        except q.NoRenditionError as e:
            raise AppError("NO_STREAM", str(e)) from None
        self.emit({"track": sid, "phase": "resolving", "quality": choice.label, "kind": choice.kind,
                   "reason": choice.reason, "offered": q.offered(variants)})

        target = self._target(job, song, album, choice)
        if target.exists() and not self.opts.overwrite:
            raise SkipTrack(f"文件已存在：{target}")
        est = choice.rendition.estimated_bytes(a.get("durationInMillis") or 0) if choice.rendition else 0
        _ensure_space(target.parent, self.opts.temp_path, est)
        self._check_cancel()

        media_text = _http(choice.variant.url, timeout=30).decode("utf-8", "replace")
        media = hls.parse_media(media_text, choice.variant.url)
        self.opts.temp_path.mkdir(parents=True, exist_ok=True)
        tmp = self.opts.temp_path / f"{sid}.{uuid.uuid4().hex[:8]}.mp4"
        remuxed = tmp.with_suffix(".m4a")
        report = AlacReport()
        try:
            self._fetch_and_decrypt(sid, media, tmp, report, est)
            self._check_cancel()

            self.emit({"track": sid, "phase": "remuxing", "progress": 1})
            # .m4a 默认用 ffmpeg 的 ipod 封装，它不支持杜比全景声的 E-AC-3：全景声改用标准 mp4 封装（扩展名不变）
            mux = ["-f", "mp4"] if choice.codec == "ec-3" else []
            _run_ffmpeg(self.opts.ffmpeg, ["-i", str(tmp), "-map", "0:a:0", "-c", "copy",
                                           "-movflags", "+faststart", *mux, str(remuxed)])

            self.emit({"track": sid, "phase": "tagging", "progress": 1})
            art_t = (a.get("artwork") or {}).get("url") or ((album or {}).get("attributes") or {}).get("artwork", {}).get("url", "")
            cover = self._cover(art_t) if (self.opts.embed_cover or self.opts.save_cover_file) else None
            ttml = ""
            if (self.opts.embed_lyrics or self.opts.save_lyrics_file) and a.get("hasLyrics", True):
                try:
                    ttml = (self.opts.manager.lyrics(sid, self.opts.language) if self.opts.manager else "") \
                        or self.client.lyrics_ttml(sid)
                except Exception:
                    ttml = ""
            embedded = lyr.to_lrc(ttml) if (ttml and self.opts.embed_lyrics) else ""
            from amdl.engine.tagger import write_tags
            write_tags(remuxed, song, album, cover=cover if self.opts.embed_cover else None,
                       cover_format=self.opts.cover_format, lyrics=embedded, album_date=self.opts.album_date,
                       playlist=job.playlist, playlist_index=job.playlist_index,
                       extra={"HONEYCRISP_QUALITY": choice.label})

            target.parent.mkdir(parents=True, exist_ok=True)
            # 先挪到目标旁边的 .part，再原子替换：中途断电也不会留下半个 m4a
            part = target.with_name(target.name + ".part")
            shutil.move(str(remuxed), str(part))
            os.replace(part, target)

            if ttml and self.opts.save_lyrics_file:
                body, ext = lyr.render(ttml, self.opts.lyrics_format)
                if body:
                    _atomic_write(target.with_suffix(ext), body.encode("utf-8"))
            folder_key = str(target.parent)
            if folder_key not in self._done_folders:
                self._done_folders.add(folder_key)
                if self.opts.save_cover_file and cover and job.kind != "playlist":
                    cpath = target.parent / f"Cover.{self.opts.cover_format}"
                    if not cpath.exists() or self.opts.overwrite:
                        _atomic_write(cpath, cover)
                if self.opts.save_motion_cover and album and job.kind != "playlist":
                    self._save_motion(album, target.parent)
        finally:
            for p in (tmp, remuxed, target.with_name(target.name + ".part")):
                try:
                    p.unlink()
                except OSError:
                    pass

        alac = report.finish().to_dict() if choice.kind == "alac" and self.opts.check_alac else None
        result = {"track": sid, "phase": "done", "progress": 1, "path": str(target),
                  "size": target.stat().st_size, "quality": choice.label, "kind": choice.kind,
                  "reason": choice.reason, "alac": alac, "seconds": round(time.time() - t0, 1)}
        self.emit(result)
        return result

    def _save_motion(self, album: dict, folder: Path) -> None:
        url = motion_cover_url(album)
        if not url:
            return
        out = folder / "Cover.mp4"
        if out.exists() and not self.opts.overwrite:
            return
        try:
            master = _http(url, timeout=30).decode("utf-8", "replace")
            # 取码率最高的视频流
            best, best_bw = url, -1
            for v in hls.parse_master(master, url):
                if v.bandwidth > best_bw:
                    best, best_bw = v.url, v.bandwidth
            _run_ffmpeg(self.opts.ffmpeg, ["-i", best, "-c", "copy", "-an", str(out)])
        except Exception as e:  # 动态封面失败不影响歌曲
            self.emit({"log": f"动态封面保存失败：{e}"})

    def _fetch_and_decrypt(self, sid: str, media: hls.MediaPlaylist, out: Path,
                           report: AlacReport, est_bytes: int) -> None:
        keys = media.keys
        if not media.segments:
            raise AppError("NO_STREAM", "播放列表里没有分段")

        # 没有 EXT-X-MAP：整个文件一次性拿下来，再从里面切出 init 和各个 moof
        if media.init is None:
            whole = bytearray(fetch(media.segments[0].range))
            moov = mp4.find(whole, 0, len(whole), b"moov")
            if moov is None:
                raise AppError("DECRYPT_FAILED", "音频文件里没有 moov（文件不完整）")
            init_buf = bytearray(whole[:moov.end])
            seg_bufs = [(bytearray(whole[moov.end:]), media.segments[0].key_uri)]
            seg_iter = iter(seg_bufs)
            total = 1
            futures: deque = deque()
        else:
            init_buf = bytearray(fetch(media.init))
            total = len(media.segments)
            seg_iter = None
            futures = deque()

        info = mp4.patch_init(init_buf)
        alac_cfg = info.alac if (self.opts.check_alac and info.codec == "alac") else None
        downloaded = 0
        last_emit = 0.0

        with open(out, "wb") as f:
            f.write(init_buf)
            pool = ThreadPoolExecutor(max_workers=self.opts.segment_concurrency) if seg_iter is None else None
            try:
                next_submit = 0

                def pump() -> None:
                    nonlocal next_submit
                    window = self.opts.segment_concurrency * 2
                    while pool is not None and next_submit < total and len(futures) < window:
                        seg = media.segments[next_submit]
                        futures.append((pool.submit(fetch, seg.range), seg.key_uri))
                        next_submit += 1

                backend = self.backend if (info.encrypted or keys) else None
                if backend is not None:
                    try:
                        backend.open()
                    except DecryptBackendError as e:
                        raise AppError("DECRYPT_FAILED", str(e)) from None
                try:
                    for i in range(total):
                        self._check_cancel()
                        if seg_iter is not None:
                            buf, seg_key = next(seg_iter)
                        else:
                            pump()
                            fut, seg_key = futures.popleft()
                            fut_typed: Future = fut
                            buf = bytearray(fut_typed.result())
                            pump()
                        downloaded += len(buf)

                        runs = mp4.parse_segment(buf)
                        if backend is not None:
                            for run in runs:
                                key = seg_key or (keys[run.description_index - 1]
                                                  if 0 < run.description_index <= len(keys) else (keys[-1] if keys else ""))
                                if not key:
                                    continue
                                adam = "0" if hls.is_prefetch(key) else sid
                                cipher = [bytes(buf[off:off + size]) for off, size in run.samples]
                                try:
                                    plains = backend.decrypt(cipher, key, adam)
                                except DecryptBackendError as e:
                                    raise AppError("DECRYPT_FAILED", str(e)) from None
                                if len(plains) != len(cipher):
                                    raise AppError("DECRYPT_FAILED", "解密返回的样本数量不对")
                                for (off, size), p in zip(run.samples, plains):
                                    if len(p) != size:
                                        raise AppError("DECRYPT_FAILED", "解密后的样本长度不对")
                                    plain = bytearray(p)
                                    if alac_cfg is not None:
                                        check_sample(plain, alac_cfg, report, self.opts.repair_alac)
                                    buf[off:off + size] = plain
                        elif alac_cfg is not None:
                            for run in runs:
                                for off, size in run.samples:
                                    s = bytearray(buf[off:off + size])
                                    check_sample(s, alac_cfg, report, self.opts.repair_alac)
                                    buf[off:off + size] = s
                        mp4.strip_segment(buf)
                        f.write(buf)

                        now = time.time()
                        if now - last_emit > 0.25 or i == total - 1:
                            last_emit = now
                            self.emit({"track": sid, "phase": "downloading", "progress": (i + 1) / total,
                                       "bytes": downloaded, "estimatedBytes": est_bytes})
                finally:
                    if backend is not None:
                        backend.close()
            finally:
                if pool is not None:
                    for fut, _ in futures:
                        fut.cancel()
                    pool.shutdown(wait=False, cancel_futures=True)


__all__ = ["FairPlayDownloader", "EngineOptions", "TrackJob", "Cancelled", "SkipTrack",
           "WrapperError", "AppleApiError"]
