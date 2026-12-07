"""最小的 fMP4 盒子处理：只做 FairPlay 解密需要的几件事。

- 读 init（moov）：每个 stsd 条目的原始编码（frma）、ALAC 配置（给完整性校验用）
- 去加密标记：enca → 原始编码（alac / ec-3 / mp4a），sinf / pssh 改名为 free
- 读分段（moof+mdat）：每个样本在缓冲区里的位置、它用的 sample_description_index
- 去分段里的加密盒子：senc / saiz / saio / sbgp / sgpd 改名为 free

所有修改都是“原地、等长”的（只改 4 字节类型或字段值），所以 trun 的 data_offset
等偏移量不用重算，解密后的样本直接写回原位置即可，再交给 ffmpeg 转成普通 m4a。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl", b"mvex", b"moof", b"traf",
              b"udta", b"edts", b"dinf", b"sinf", b"schi"}
ENCRYPTION_BOXES = {b"senc", b"saiz", b"saio", b"sbgp", b"sgpd", b"pssh", b"uuid"}
# 音频 SampleEntry：8 字节头之后还有 28 字节固定字段，子盒子从这里开始
AUDIO_ENTRY_FIXED = 28


@dataclass
class Box:
    type: bytes
    start: int       # 盒子起点（含头）
    header: int      # 头长度（8 或 16）
    end: int

    @property
    def payload(self) -> int:
        return self.start + self.header


def iter_boxes(buf: bytes | bytearray | memoryview, start: int, end: int):
    pos = start
    while pos + 8 <= end:
        size, typ = struct.unpack_from(">I4s", buf, pos)
        header = 8
        if size == 1:
            if pos + 16 > end:
                return
            size = struct.unpack_from(">Q", buf, pos + 8)[0]
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            return
        yield Box(bytes(typ), pos, header, pos + size)
        pos += size


def find(buf, start: int, end: int, *path: bytes) -> Box | None:
    box: Box | None = None
    s, e = start, end
    for name in path:
        box = next((b for b in iter_boxes(buf, s, e) if b.type == name), None)
        if box is None:
            return None
        s, e = box.payload, box.end
    return box


def _rename(buf: bytearray, box: Box, new: bytes = b"free") -> None:
    off = box.start + 4
    buf[off:off + 4] = new


def _full_flags(buf, box: Box) -> int:
    return struct.unpack_from(">I", buf, box.payload)[0] & 0xFFFFFF


# ── init ─────────────────────────────────────────────────────

@dataclass
class AlacConfig:
    max_block: int
    bits: int
    channels: int

    @property
    def full_escape_bytes(self) -> int:
        return (23 + self.max_block * self.channels * self.bits + 3 + 7) // 8


@dataclass
class InitInfo:
    codecs: list[str] = field(default_factory=list)   # 每个 stsd 条目解密后的编码
    encrypted: bool = False
    timescale: int = 0
    alac: AlacConfig | None = None

    @property
    def codec(self) -> str:
        return self.codecs[0] if self.codecs else ""


def patch_init(buf: bytearray) -> InitInfo:
    """原地去掉 init 里的加密标记，返回编码信息。"""
    info = InitInfo()
    moov = find(buf, 0, len(buf), b"moov")
    if moov is None:
        raise ValueError("init 分段里没有 moov")

    for b in list(iter_boxes(buf, moov.payload, moov.end)):
        if b.type == b"pssh":
            _rename(buf, b)

    for trak in [b for b in iter_boxes(buf, moov.payload, moov.end) if b.type == b"trak"]:
        mdhd = find(buf, trak.payload, trak.end, b"mdia", b"mdhd")
        if mdhd is not None:
            ver = buf[mdhd.payload]
            info.timescale = struct.unpack_from(">I", buf, mdhd.payload + (20 if ver == 1 else 12))[0]
        stsd = find(buf, trak.payload, trak.end, b"mdia", b"minf", b"stbl", b"stsd")
        if stsd is None:
            continue
        for entry in iter_boxes(buf, stsd.payload + 8, stsd.end):
            kids_start = entry.payload + AUDIO_ENTRY_FIXED
            codec = entry.type
            if entry.type in (b"enca", b"encv"):
                info.encrypted = True
                for kid in iter_boxes(buf, kids_start, entry.end):
                    if kid.type == b"sinf":
                        frma = find(buf, kid.payload, kid.end, b"frma")
                        if frma is not None:
                            codec = bytes(buf[frma.payload:frma.payload + 4])
                        _rename(buf, kid)
                buf[entry.start + 4:entry.start + 8] = codec
            info.codecs.append(codec.decode("latin-1"))
            if codec == b"alac" and info.alac is None:
                cookie = next((k for k in iter_boxes(buf, kids_start, entry.end) if k.type == b"alac"), None)
                if cookie is not None and cookie.payload + 4 + 24 <= cookie.end:
                    off = cookie.payload + 4
                    max_block = struct.unpack_from(">I", buf, off)[0]
                    bits, channels = buf[off + 5], buf[off + 9]
                    if max_block > 0 and bits in (16, 20, 24, 32) and 1 <= channels <= 8:
                        info.alac = AlacConfig(max_block, bits, channels)

    # 所有分段都改用第 1 个条目（两个条目解密后内容一样）
    trex = find(buf, moov.payload, moov.end, b"mvex", b"trex")
    if trex is not None and trex.payload + 16 <= trex.end:
        struct.pack_into(">I", buf, trex.payload + 8, 1)
    return info


# ── 分段 ─────────────────────────────────────────────────────

@dataclass
class SampleRun:
    description_index: int            # 1 起
    samples: list[tuple[int, int]]    # (偏移, 长度)，相对于传入的缓冲区


def parse_segment(buf: bytes | bytearray) -> list[SampleRun]:
    """找出缓冲区里所有 moof 的样本位置。"""
    runs: list[SampleRun] = []
    boxes = list(iter_boxes(buf, 0, len(buf)))
    for i, moof in enumerate(boxes):
        if moof.type != b"moof":
            continue
        mdat = next((b for b in boxes[i + 1:] if b.type == b"mdat"), None)
        for traf in (b for b in iter_boxes(buf, moof.payload, moof.end) if b.type == b"traf"):
            tfhd = find(buf, traf.payload, traf.end, b"tfhd")
            if tfhd is None:
                continue
            flags = _full_flags(buf, tfhd)
            p = tfhd.payload + 8      # version/flags + track_ID
            base = moof.start
            if flags & 0x01:
                base = struct.unpack_from(">Q", buf, p)[0]
                p += 8
            sdi = 1
            if flags & 0x02:
                sdi = struct.unpack_from(">I", buf, p)[0]
                p += 4
            if flags & 0x08:
                p += 4
            default_size = 0
            if flags & 0x10:
                default_size = struct.unpack_from(">I", buf, p)[0]
                p += 4

            next_data = mdat.payload if mdat is not None else moof.end + 8
            for trun in (b for b in iter_boxes(buf, traf.payload, traf.end) if b.type == b"trun"):
                tflags = _full_flags(buf, trun)
                count = struct.unpack_from(">I", buf, trun.payload + 4)[0]
                q = trun.payload + 8
                if tflags & 0x01:
                    data_off = struct.unpack_from(">i", buf, q)[0]
                    q += 4
                    pos = base + data_off
                else:
                    pos = next_data
                if tflags & 0x04:
                    q += 4
                samples: list[tuple[int, int]] = []
                for _ in range(count):
                    if tflags & 0x100:
                        q += 4
                    if tflags & 0x200:
                        size = struct.unpack_from(">I", buf, q)[0]
                        q += 4
                    else:
                        size = default_size
                    if tflags & 0x400:
                        q += 4
                    if tflags & 0x800:
                        q += 4
                    samples.append((pos, size))
                    pos += size
                next_data = pos
                if samples and samples[-1][0] + samples[-1][1] > len(buf):
                    raise ValueError("分段数据不完整：样本超出缓冲区")
                runs.append(SampleRun(sdi, samples))
    return runs


def strip_segment(buf: bytearray) -> None:
    """原地去掉分段里的加密盒子，并把 sample_description_index 统一成 1。"""
    for moof in (b for b in iter_boxes(buf, 0, len(buf)) if b.type == b"moof"):
        for b in iter_boxes(buf, moof.payload, moof.end):
            if b.type in ENCRYPTION_BOXES:
                _rename(buf, b)
        for traf in (b for b in iter_boxes(buf, moof.payload, moof.end) if b.type == b"traf"):
            for b in list(iter_boxes(buf, traf.payload, traf.end)):
                if b.type in ENCRYPTION_BOXES:
                    _rename(buf, b)
                elif b.type == b"tfhd":
                    flags = _full_flags(buf, b)
                    if flags & 0x02:
                        off = b.payload + 8 + (8 if flags & 0x01 else 0)
                        struct.pack_into(">I", buf, off, 1)
