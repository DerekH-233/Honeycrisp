"""Apple enhancedHls 播放列表解析（移植自 cadence HlsVariants / KeyPlan）。

master playlist：每个 EXT-X-STREAM-INF 是一种音质（rendition），它的 AUDIO 组
（EXT-X-MEDIA）里带 SAMPLE-RATE / BIT-DEPTH / CHANNELS。

media playlist：EXT-X-MAP 是 init（moov），每个分段是一个 moof+mdat，通常全都是
同一个文件的不同 BYTERANGE。ALAC 播放列表里有不止一个 EXT-X-KEY：第一段用
prefetch key（skd://itunes.apple.com/P000000000/s1/e1，adamId 传 "0"），其余段
用真正的内容密钥。按段记录当时生效的 key，解密时逐段重放。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

PREFETCH_KEY = "skd://itunes.apple.com/P000000000/s1/e1"
FAIRPLAY_KEYFORMAT = "com.apple.streamingkeydelivery"

_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("([^"]*)"|[^,]*)')


def attributes(line: str) -> dict[str, str]:
    _, _, rest = line.partition(":")
    out: dict[str, str] = {}
    for m in _ATTR_RE.finditer(rest):
        out[m.group(1)] = m.group(3) if m.group(3) is not None else m.group(2)
    return out


# ── master ────────────────────────────────────────────────────

@dataclass
class HlsVariant:
    url: str
    codecs: str
    bandwidth: int
    group_id: str | None
    group: dict[str, str] = field(default_factory=dict)
    average_bandwidth: int = 0

    @property
    def channels(self) -> str:
        return self.group.get("CHANNELS", "")

    @property
    def alac(self) -> bool:
        return self.codecs.lower() == "alac"

    @property
    def aac_lc(self) -> bool:
        return self.codecs.lower() == "mp4a.40.2"

    @property
    def he_aac(self) -> bool:
        return self.codecs.lower() == "mp4a.40.5"

    @property
    def atmos(self) -> bool:
        return self.codecs.lower() == "ec-3"

    @property
    def binaural(self) -> bool:
        return "binaural" in self.channels.lower()

    @property
    def downmix(self) -> bool:
        return "downmix" in self.channels.lower()

    @property
    def stereo_mix(self) -> bool:
        return not self.atmos and not self.binaural and not self.downmix

    @property
    def bit_depth(self) -> int:
        try:
            return int(self.group.get("BIT-DEPTH", "0"))
        except ValueError:
            return 0

    @property
    def sample_rate(self) -> int:
        try:
            return int(self.group.get("SAMPLE-RATE", "0"))
        except ValueError:
            return 0


def parse_master(text: str, master_url: str) -> list[HlsVariant]:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    groups: dict[str, dict[str, str]] = {}
    for ln in lines:
        if ln.startswith("#EXT-X-MEDIA:") and "TYPE=AUDIO" in ln.upper():
            a = attributes(ln)
            if "GROUP-ID" in a:
                groups[a["GROUP-ID"]] = a
    out: list[HlsVariant] = []
    for i, ln in enumerate(lines):
        if not ln.startswith("#EXT-X-STREAM-INF"):
            continue
        a = attributes(ln)
        uri = next((x for x in lines[i + 1:] if not x.startswith("#")), None)
        if not uri:
            continue
        gid = a.get("AUDIO")
        out.append(HlsVariant(
            url=urljoin(master_url, uri),
            codecs=a.get("CODECS", ""),
            bandwidth=_int(a.get("BANDWIDTH")),
            group_id=gid,
            group=groups.get(gid or "", {}),
            average_bandwidth=_int(a.get("AVERAGE-BANDWIDTH")),
        ))
    return out


def _int(v: str | None) -> int:
    try:
        return int(v or 0)
    except ValueError:
        return 0


# ── media ─────────────────────────────────────────────────────

@dataclass
class ByteRange:
    url: str
    offset: int | None   # None = 整个文件
    length: int | None


@dataclass
class Segment:
    range: ByteRange
    key_uri: str


@dataclass
class MediaPlaylist:
    init: ByteRange | None
    segments: list[Segment]
    keys: list[str]          # 按首次出现顺序；prefetch key 总在第一个

    def adam_id_for(self, key_uri: str, track_id: str) -> str:
        return "0" if is_prefetch(key_uri) else track_id

    @property
    def single_file(self) -> str | None:
        """所有分段（含 init）都在同一个文件里时返回它的 URL。"""
        urls = {s.range.url for s in self.segments}
        if self.init:
            urls.add(self.init.url)
        return next(iter(urls)) if len(urls) == 1 else None


def is_prefetch(key_uri: str) -> bool:
    return "P000000000" in key_uri


def _byterange(value: str, prev_end: int) -> tuple[int, int]:
    length, _, off = value.partition("@")
    n = int(length)
    start = int(off) if off else prev_end
    return start, n


def parse_media(text: str, media_url: str) -> MediaPlaylist:
    init: ByteRange | None = None
    segments: list[Segment] = []
    keys: list[str] = []
    current_key = ""
    pending_range: str | None = None
    prev_end: dict[str, int] = {}

    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        if ln.startswith("#EXT-X-MAP:"):
            a = attributes(ln)
            url = urljoin(media_url, a.get("URI", ""))
            if "BYTERANGE" in a:
                s, n = _byterange(a["BYTERANGE"], 0)
                init = ByteRange(url, s, n)
                prev_end[url] = s + n
            else:
                init = ByteRange(url, None, None)
        elif ln.startswith("#EXT-X-KEY:"):
            a = attributes(ln)
            fmt = a.get("KEYFORMAT", "")
            uri = a.get("URI", "")
            if a.get("METHOD", "").upper() == "NONE":
                current_key = ""
            elif uri.startswith("skd://") and (not fmt or fmt == FAIRPLAY_KEYFORMAT):
                current_key = uri
                if uri not in keys:
                    keys.append(uri)
        elif ln.startswith("#EXT-X-BYTERANGE:"):
            # 偏移可能省略（接着上一段），要等下一行拿到 URI 才能算
            pending_range = ln.split(":", 1)[1].strip()
        elif not ln.startswith("#"):
            url = urljoin(media_url, ln)
            if pending_range is not None:
                s, n = _byterange(pending_range, prev_end.get(url, 0))
                prev_end[url] = s + n
                br = ByteRange(url, s, n)
            else:
                br = ByteRange(url, None, None)
            segments.append(Segment(br, current_key))
            pending_range = None

    if keys and not is_prefetch(keys[0]) and any(is_prefetch(k) for k in keys):
        keys.sort(key=lambda k: 0 if is_prefetch(k) else 1)
    return MediaPlaylist(init=init, segments=segments, keys=keys)
