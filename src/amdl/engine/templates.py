"""路径模板（专辑 / 歌单 / 单曲各一套，参考 cadence PathTemplate）。

可用变量：
  {artist} {albumartist} {album} {title} {track} {track:02d} {disc} {disc:02d}
  {disccount} {year} {date} {genre} {playlist} {playlistartist} {index} {index:02d}
  {codec} {bitdepth} {samplerate} {quality}
未知的花括号原样保留，写错了能一眼看出来。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

TOKENS = [
    "{artist}", "{albumartist}", "{album}", "{title}", "{track}", "{track:02d}",
    "{disc}", "{disc:02d}", "{disccount}", "{year}", "{date}", "{genre}",
    "{playlist}", "{playlistartist}", "{index}", "{index:02d}",
    "{codec}", "{bitdepth}", "{samplerate}", "{quality}",
]

_EP_SINGLE = re.compile(r"\s*-\s*(?:EP|Single)$", re.IGNORECASE)
_ILLEGAL = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def strip_ep_single(title: str) -> str:
    return _EP_SINGLE.sub("", title).rstrip()


@dataclass
class TemplateValues:
    artist: str = ""
    album_artist: str = ""
    album: str = ""
    title: str = ""
    track: int = 0
    disc: int = 0
    disc_count: int = 1
    date: str = ""
    genre: str = ""
    playlist: str = ""
    playlist_artist: str = ""
    index: int = 0
    codec: str = ""
    bit_depth: int = 0
    sample_rate: int = 0

    @property
    def year(self) -> str:
        return self.date[:4]

    @property
    def sample_rate_label(self) -> str:
        if self.sample_rate <= 0:
            return ""
        return f"{self.sample_rate / 1000:g}kHz"

    @property
    def bit_depth_label(self) -> str:
        return f"{self.bit_depth}B" if self.bit_depth > 0 else ""

    @property
    def quality_label(self) -> str:
        dr = "-".join(x for x in (self.bit_depth_label, self.sample_rate_label) if x)
        return " ".join(f"[{x}]" for x in (self.codec.upper(), dr) if x)


def sanitize(part: str, max_len: int = 120) -> str:
    s = _ILLEGAL.sub("_", part).strip().rstrip(". ")
    if s.upper().split(".")[0] in _RESERVED:
        s = "_" + s
    if len(s) > max_len:
        s = s[:max_len].rstrip(". ")
    return s or "_"


def expand(template: str, v: TemplateValues) -> str:
    def pad(n: int) -> str:
        return f"{n:02d}" if n > 0 else ""

    repl = {
        "{track:02d}": pad(v.track), "{disc:02d}": pad(v.disc), "{index:02d}": pad(v.index),
        "{track}": str(v.track) if v.track else "", "{disc}": str(v.disc) if v.disc else "",
        "{index}": str(v.index) if v.index else "", "{disccount}": str(v.disc_count or ""),
        "{albumartist}": v.album_artist or v.artist, "{artist}": v.artist, "{album}": v.album,
        "{title}": v.title, "{year}": v.year, "{date}": v.date, "{genre}": v.genre,
        "{playlistartist}": v.playlist_artist, "{playlist}": v.playlist,
        "{codec}": v.codec.upper(), "{bitdepth}": v.bit_depth_label,
        "{samplerate}": v.sample_rate_label, "{quality}": v.quality_label,
    }
    # 每段单独替换+清洗，这样变量值里的 “/” 不会意外多出一层目录
    parts = []
    for seg in template.replace("\\", "/").split("/"):
        out = seg
        for k in sorted(repl, key=len, reverse=True):
            if k in out:
                out = out.replace(k, repl[k].replace("/", "／"))
        out = re.sub(r"\s{2,}", " ", out).strip()
        out = re.sub(r"^[-_\s]+|[-_\s]+$", "", out) or out
        if out:
            parts.append(sanitize(out))
    return "/".join(parts)


def fit_path(base, folder: str, name: str, ext: str, limit: int = 240):
    """Windows 传统路径上限 260：超长时先缩文件名，再缩每一级文件夹名。"""
    from pathlib import Path

    base = Path(base)

    def build(f: str, n: str) -> Path:
        return base / f / f"{n}{ext}" if f else base / f"{n}{ext}"

    p = build(folder, name)
    if len(str(p)) <= limit:
        return p
    over = len(str(p)) - limit
    if len(name) - over >= 20:
        return build(folder, name[:len(name) - over].rstrip(". "))
    name = name[:20].rstrip(". ")
    parts = [x for x in folder.split("/") if x]
    for width in (60, 40, 24, 12):
        parts = [x if len(x) <= width else x[:width].rstrip(". ") for x in parts]
        p = build("/".join(parts), name)
        if len(str(p)) <= limit:
            return p
    return p
