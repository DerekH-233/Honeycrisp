"""Apple Music 链接解析。

支持：
  https://music.apple.com/cn/album/<slug>/1440857781
  https://music.apple.com/cn/album/<slug>/1440857781?i=1440857795   （专辑里的某一首）
  https://music.apple.com/cn/song/<slug>/1440857795
  https://music.apple.com/cn/playlist/<slug>/pl.xxxxxxxx
  https://music.apple.com/cn/artist/<slug>/159260351
  https://music.apple.com/cn/music-video/<slug>/1234567890
  https://music.apple.com/library/playlist/p.xxxxx              （资料库歌单）
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

KINDS = {
    "album": "albums",
    "song": "songs",
    "playlist": "playlists",
    "artist": "artists",
    "music-video": "music-videos",
    "station": "stations",
    "post": "uploaded-videos",
}


@dataclass(frozen=True)
class AppleLink:
    kind: str            # albums | songs | playlists | artists | music-videos | ...
    id: str
    storefront: str | None = None
    song_id: str | None = None   # album 链接上的 ?i=，表示只要这一首
    library: bool = False

    @property
    def is_audio(self) -> bool:
        return self.kind in ("albums", "songs", "playlists", "artists")


_ID_RE = re.compile(r"^(?:\d+|pl\.[\w-]+|p\.[\w-]+|i\.[\w-]+|l\.[\w-]+|ra\.[\w-]+)$")


def parse_link(url: str) -> AppleLink | None:
    """解析一个 Apple Music 链接；不是 Apple Music 链接返回 None。"""
    text = (url or "").strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    try:
        u = urlparse(text)
    except ValueError:
        return None
    host = (u.hostname or "").lower()
    if not (host == "music.apple.com" or host.endswith(".music.apple.com") or host == "beta.music.apple.com"):
        return None

    parts = [p for p in u.path.split("/") if p]
    if not parts:
        return None

    storefront: str | None = None
    if len(parts[0]) == 2 and parts[0].isalpha():
        storefront = parts[0].lower()
        parts = parts[1:]

    library = False
    if parts and parts[0] == "library":
        library = True
        parts = parts[1:]

    if not parts:
        return None
    kind = KINDS.get(parts[0])
    if not kind:
        return None

    # 最后一段才是 id（中间是 slug，可能缺省）
    ident = parts[-1]
    if not _ID_RE.match(ident):
        return None

    query = parse_qs(u.query)
    song_id = (query.get("i") or [None])[0]
    if kind == "albums" and song_id and song_id.isdigit():
        return AppleLink(kind="albums", id=ident, storefront=storefront, song_id=song_id, library=library)
    return AppleLink(kind=kind, id=ident, storefront=storefront, library=library or ident.startswith(("p.", "i.", "l.")))


def looks_like_link(text: str) -> bool:
    t = (text or "").strip().lower()
    return "music.apple.com" in t
