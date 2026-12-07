"""ALAC 转义帧完整性校验与修复（移植自 cadence AlacIntegrity）。

Apple 的 ALAC 流里，“转义帧”（未压缩帧）比原始 PCM 多 4 字节。cbcs 只加密完整的
16 字节块，所以转义帧末尾那几个字节是明文；有的文件在这里打包错了：
  - MISSING_END：结尾的 3 位 END 标记（111）不对
  - DIRTY_PADDING：END 之后的填充位不是 0
这两种都会让解码器在这一帧报错或爆音。修复办法是把 END 置为 111、填充位清零。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from pathlib import Path

from amdl.engine.mp4 import AlacConfig, find, iter_boxes

CLEAN, MISSING_END, DIRTY_PADDING = "clean", "missing_end", "dirty_padding"


def inspect_tail(tail: bytes | bytearray, cfg: AlacConfig) -> str:
    if len(tail) < 4:
        return MISSING_END
    packet_len = cfg.full_escape_bytes
    tail_start = packet_len - 4
    end_bit = 23 + cfg.max_block * cfg.channels * cfg.bits
    total_bits = packet_len * 8

    def bit(abs_bit: int) -> int:
        return (tail[abs_bit // 8 - tail_start] >> (7 - abs_bit % 8)) & 1

    if not (bit(end_bit) and bit(end_bit + 1) and bit(end_bit + 2)):
        return MISSING_END
    for b in range(end_bit + 3, total_bits):
        if bit(b):
            return DIRTY_PADDING
    return CLEAN


def repair_tail(tail: bytearray, cfg: AlacConfig) -> bool:
    packet_len = cfg.full_escape_bytes
    tail_start = packet_len - 4
    end_bit = 23 + cfg.max_block * cfg.channels * cfg.bits
    total_bits = packet_len * 8
    changed = False

    def set_bit(abs_bit: int, one: bool) -> None:
        nonlocal changed
        idx = abs_bit // 8 - tail_start
        mask = 1 << (7 - abs_bit % 8)
        cur = tail[idx]
        nxt = (cur | mask) if one else (cur & ~mask & 0xFF)
        if nxt != cur:
            tail[idx] = nxt
            changed = True

    for i in range(3):
        set_bit(end_bit + i, True)
    for b in range(end_bit + 3, total_bits):
        set_bit(b, False)
    return changed


@dataclass
class AlacReport:
    status: str = CLEAN
    frames: int = 0
    escape_frames: int = 0
    missing_end: int = 0
    dirty_padding: int = 0
    repaired: int = 0

    def add(self, result: str, repaired: bool) -> None:
        if result == CLEAN:
            return
        if repaired:
            self.repaired += 1
        elif result == MISSING_END:
            self.missing_end += 1
        else:
            self.dirty_padding += 1

    def finish(self) -> "AlacReport":
        if self.missing_end:
            self.status = MISSING_END
        elif self.dirty_padding:
            self.status = DIRTY_PADDING
        else:
            self.status = CLEAN
        return self

    def to_dict(self) -> dict:
        return dict(self.__dict__)


def check_sample(sample: bytearray, cfg: AlacConfig | None, report: AlacReport, repair: bool) -> None:
    """解密流水线里逐帧调用：只看大小等于转义帧的样本。"""
    report.frames += 1
    if cfg is None or len(sample) != cfg.full_escape_bytes or len(sample) < 4:
        return
    report.escape_frames += 1
    tail = sample[-4:]
    result = inspect_tail(tail, cfg)
    fixed = False
    if result != CLEAN and repair:
        fixed = repair_tail(tail, cfg)
        if fixed:
            sample[-4:] = tail
    report.add(result, fixed)


def check_file(path: str | Path, repair: bool = False) -> AlacReport | None:
    """检查（可选修复）一个已经下载好的普通 m4a（非分段）。不是 ALAC 返回 None。"""
    p = Path(path)
    data = p.read_bytes()
    moov = find(data, 0, len(data), b"moov")
    if moov is None:
        return None
    stbl = find(data, moov.payload, moov.end, b"trak", b"mdia", b"minf", b"stbl")
    if stbl is None:
        return None
    stsd = find(data, stbl.payload, stbl.end, b"stsd")
    cfg: AlacConfig | None = None
    if stsd is not None:
        for entry in iter_boxes(data, stsd.payload + 8, stsd.end):
            if entry.type != b"alac":
                continue
            cookie = next((k for k in iter_boxes(data, entry.payload + 28, entry.end) if k.type == b"alac"), None)
            if cookie is not None:
                off = cookie.payload + 4
                cfg = AlacConfig(struct.unpack_from(">I", data, off)[0], data[off + 5], data[off + 9])
            break
    if cfg is None:
        return None
    stsz = find(data, stbl.payload, stbl.end, b"stsz")
    stsc = find(data, stbl.payload, stbl.end, b"stsc")
    stco = find(data, stbl.payload, stbl.end, b"stco")
    co64 = find(data, stbl.payload, stbl.end, b"co64")
    if stsz is None or stsc is None or (stco is None and co64 is None):
        return None
    fixed_size, count = struct.unpack_from(">II", data, stsz.payload + 4)
    sizes = [fixed_size] * count if fixed_size else list(
        struct.unpack_from(f">{count}I", data, stsz.payload + 12))
    if stco is not None:
        n = struct.unpack_from(">I", data, stco.payload + 4)[0]
        offsets = list(struct.unpack_from(f">{n}I", data, stco.payload + 8))
    else:
        n = struct.unpack_from(">I", data, co64.payload + 4)[0]  # type: ignore[union-attr]
        offsets = list(struct.unpack_from(f">{n}Q", data, co64.payload + 8))  # type: ignore[union-attr]
    n_stsc = struct.unpack_from(">I", data, stsc.payload + 4)[0]
    stsc_rows = [struct.unpack_from(">III", data, stsc.payload + 8 + i * 12) for i in range(n_stsc)]

    report = AlacReport()
    patches: list[tuple[int, bytes]] = []
    idx = 0
    for chunk_i, off in enumerate(offsets):
        chunk_no = chunk_i + 1
        spc = 1
        for first, per, _ in reversed(stsc_rows):
            if chunk_no >= first:
                spc = per
                break
        for _ in range(spc):
            if idx >= count:
                break
            sz = sizes[idx]
            report.frames += 1
            if sz == cfg.full_escape_bytes and sz >= 4:
                report.escape_frames += 1
                tail = bytearray(data[off + sz - 4:off + sz])
                result = inspect_tail(tail, cfg)
                fixed = False
                if result != CLEAN and repair and repair_tail(tail, cfg):
                    patches.append((off + sz - 4, bytes(tail)))
                    fixed = True
                report.add(result, fixed)
            off += sz
            idx += 1
    if patches:
        with open(p, "r+b") as f:
            for pos, b in patches:
                f.seek(pos)
                f.write(b)
    return report.finish()
