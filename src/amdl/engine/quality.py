"""音质梯度 + 自动回退（移植自 cadence QualityPlanner）。

音质上限写成短字符串：
  alac:24:96000   无损，位深 ≤24，采样率 ≤96 kHz（0 = 不限）
  aac:256 / aac:128 / aac:64(HE-AAC)
杜比全景声是另一条轴：off | atmos（E-AC-3 JOC）| spatial（Apple 的双耳渲染 AAC）。

回退顺序：同一家族往下找 → 同一家族往上找最接近的 → 换家族
（无损 → AAC 256 → 128 → HE-AAC 64；AAC 上限但没有 AAC → 最小的无损）。
只要有无损，无损上限就不会掉到 AAC。每次选择都附带一句“为什么”。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from amdl.engine.hls import HlsVariant

LOSSLESS, AAC_LC, HE_AAC, ATMOS = "lossless", "aac", "he-aac", "atmos"
_ORDER = {HE_AAC: 0, AAC_LC: 1, LOSSLESS: 2, ATMOS: 3}

ATMOS_OFF, ATMOS_DOLBY, ATMOS_SPATIAL = "off", "atmos", "spatial"


class NoRenditionError(Exception):
    pass


@dataclass(frozen=True)
class RenditionSpec:
    family: str
    bit_depth: int = 0
    sample_rate: int = 0
    kbps: int = 0

    def format(self) -> str:
        if self.family == LOSSLESS:
            return f"alac:{self.bit_depth}:{self.sample_rate}"
        return f"aac:{self.kbps}"

    @staticmethod
    def parse(text: str | None) -> "RenditionSpec | None":
        p = (text or "").strip().lower().split(":")
        try:
            if len(p) == 3 and p[0] == "alac":
                bd, sr = int(p[1]), int(p[2])
                if 8 <= bd <= 32 and sr >= 0:
                    return RenditionSpec(LOSSLESS, bd, sr)
            if len(p) == 2 and p[0] == "aac":
                k = int(p[1])
                if 1 <= k <= 64:
                    return RenditionSpec(HE_AAC, kbps=64)
                if 65 <= k <= 320:
                    return RenditionSpec(AAC_LC, kbps=256 if k > 192 else 128)
        except ValueError:
            pass
        return None


BEST = RenditionSpec(LOSSLESS, 24, 0)

LADDER: list[RenditionSpec] = [
    BEST,
    RenditionSpec(LOSSLESS, 24, 192_000),
    RenditionSpec(LOSSLESS, 24, 96_000),
    RenditionSpec(LOSSLESS, 24, 48_000),
    RenditionSpec(LOSSLESS, 24, 44_100),
    RenditionSpec(LOSSLESS, 16, 44_100),
    RenditionSpec(AAC_LC, kbps=256),
    RenditionSpec(AAC_LC, kbps=128),
    RenditionSpec(HE_AAC, kbps=64),
]


@dataclass(frozen=True)
class QualityPolicy:
    ceiling: RenditionSpec = BEST
    atmos: str = ATMOS_OFF

    @staticmethod
    def from_settings(quality: str | None, atmos: str | None) -> "QualityPolicy":
        a = (atmos or ATMOS_OFF).lower()
        if a not in (ATMOS_OFF, ATMOS_DOLBY, ATMOS_SPATIAL):
            a = ATMOS_OFF
        return QualityPolicy(RenditionSpec.parse(quality) or BEST, a)


@dataclass
class Rendition:
    variant: HlsVariant
    family: str
    bit_depth: int
    sample_rate: int
    kbps: int

    @property
    def spec(self) -> RenditionSpec:
        if self.family == LOSSLESS:
            return RenditionSpec(LOSSLESS, self.bit_depth, self.sample_rate)
        return RenditionSpec(self.family, kbps=self.kbps)

    def estimated_bytes(self, duration_ms: int) -> int:
        bps = self.variant.average_bandwidth or self.variant.bandwidth
        return 0 if duration_ms <= 0 or bps <= 0 else bps * duration_ms // 8000

    def to_dict(self) -> dict:
        return {
            "family": self.family,
            "bitDepth": self.bit_depth,
            "sampleRate": self.sample_rate,
            "kbps": self.kbps,
            "label": describe(self),
            "spec": self.spec.format() if self.family != ATMOS else f"atmos:{self.kbps}",
        }


@dataclass
class QualityChoice:
    variant: HlsVariant
    codec: str          # alac | aac | ec-3
    kind: str           # alac | aac | atmos | spatial
    rendition: Rendition | None
    reason: str

    @property
    def label(self) -> str:
        if self.rendition:
            return describe(self.rendition)
        return "空间音频（双耳）AAC" if self.kind == "spatial" else self.kind.upper()

    @property
    def extension(self) -> str:
        return ".m4a"


def folder_name(policy: QualityPolicy, choice: QualityChoice) -> str:
    """同一首歌下不同音质时放进不同的子文件夹，互不覆盖。英文名。

    按“选的音质”命名，不按每首实际拿到的规格：选「最高无损」时，同一张专辑里有的 24/96、有的 24/48，
    仍然放在同一个 Hi-Res Lossless 文件夹里。全景声 / 空间音频 / AAC 按实际拿到的类型命名
    （例如选了全景声，但这首没有全景声版本、回退成了无损，就放进无损的文件夹，不会贴错标签）。
    """
    if choice.kind == ATMOS:
        return "Dolby Atmos"
    if choice.kind == "spatial":
        return "Spatial Audio"
    c = policy.ceiling
    if choice.kind != "alac" or c.family != LOSSLESS:
        return "AAC"
    if not c.sample_rate:
        return "Hi-Res Lossless" if c.bit_depth >= 24 else f"Lossless {c.bit_depth}-bit"
    name = "Hi-Res Lossless" if c.sample_rate > 48_000 else "Lossless"
    return f"{name} {c.bit_depth}-bit {c.sample_rate / 1000:g}kHz"


def nominal_kbps(v: HlsVariant) -> int:
    bps = v.average_bandwidth or v.bandwidth
    if v.atmos:
        return int(round(bps / 1000.0 / 64)) * 64
    m = re.search(r"stereo-(\d+)", v.group_id or "")
    if m:
        return int(m.group(1))
    if bps >= 180_000:
        return 256
    if bps >= 100_000:
        return 128
    return 64


def _rendition(v: HlsVariant) -> Rendition | None:
    if v.alac:
        return Rendition(v, LOSSLESS, v.bit_depth, v.sample_rate, 0)
    if v.aac_lc:
        return Rendition(v, AAC_LC, 0, 0, nominal_kbps(v))
    if v.he_aac:
        return Rendition(v, HE_AAC, 0, 0, 64)
    return None


def _rank(r: Rendition) -> tuple:
    return (_ORDER[r.family], r.sample_rate, r.bit_depth, r.kbps, r.variant.average_bandwidth)


def renditions(variants: list[HlsVariant]) -> list[Rendition]:
    """普通立体声的所有档位，好的在前（双耳/降混是另一个混音，不列出）。"""
    rs = [r for r in (_rendition(v) for v in variants if v.stereo_mix) if r]
    return sorted(rs, key=_rank, reverse=True)


def atmos_renditions(variants: list[HlsVariant]) -> list[Rendition]:
    rs = [Rendition(v, ATMOS, 0, 0, nominal_kbps(v)) for v in variants if v.atmos]
    return sorted(rs, key=lambda r: r.kbps, reverse=True)


def spatial_variants(variants: list[HlsVariant]) -> list[HlsVariant]:
    return sorted([v for v in variants if v.aac_lc and v.binaural], key=lambda v: v.bandwidth, reverse=True)


def describe(r: Rendition) -> str:
    if r.family == LOSSLESS:
        khz = r.sample_rate / 1000.0
        khz_s = f"{khz:g}"
        return f"ALAC {r.bit_depth}-bit/{khz_s} kHz"
    if r.family == AAC_LC:
        return f"AAC {r.kbps} kbps"
    if r.family == HE_AAC:
        return f"HE-AAC {r.kbps} kbps"
    return f"Dolby Atmos {r.kbps} kbps"


def offered(variants: list[HlsVariant]) -> list[dict]:
    """这首歌提供的全部档位（给前端画“可用音质”）。"""
    out = [r.to_dict() for r in atmos_renditions(variants)]
    if spatial_variants(variants):
        out.append({"family": "spatial", "bitDepth": 0, "sampleRate": 0, "kbps": 256,
                    "label": "空间音频（双耳）AAC", "spec": "spatial"})
    out.extend(r.to_dict() for r in renditions(variants))
    return out


def choose(variants: list[HlsVariant], policy: QualityPolicy) -> QualityChoice:
    if policy.atmos == ATMOS_DOLBY:
        at = atmos_renditions(variants)
        if at:
            r = at[0]
            return QualityChoice(r.variant, "ec-3", "atmos", r,
                                 f"要求杜比全景声，这首有（{r.kbps} kbps）")
    elif policy.atmos == ATMOS_SPATIAL:
        sp = spatial_variants(variants)
        if sp:
            return QualityChoice(sp[0], "aac", "spatial", None, "要求空间音频（双耳），这首有")

    allr = renditions(variants)
    if not allr:
        raise NoRenditionError("播放列表里没有可用的音质")
    c = policy.ceiling
    offer = ", ".join(describe(r) for r in allr)
    prefix = ""
    if policy.atmos != ATMOS_OFF:
        prefix = "这首没有全景声混音；"

    def done(r: Rendition, how: str) -> QualityChoice:
        codec = "alac" if r.family == LOSSLESS else "aac"
        return QualityChoice(r.variant, codec, codec, r,
                             f"{prefix}上限 {c.format()}；这首提供 [{offer}] → {describe(r)}（{how}）")

    lossless = [r for r in allr if r.family == LOSSLESS]
    aac = [r for r in allr if r.family in (AAC_LC, HE_AAC)]
    if c.family in (LOSSLESS, ATMOS):
        eligible = [r for r in lossless
                    if r.bit_depth <= c.bit_depth and (c.sample_rate == 0 or r.sample_rate <= c.sample_rate)]
        if eligible:
            return done(max(eligible, key=_rank), "上限内最好的")
        if lossless:
            return done(min(lossless, key=_rank), "上限内没有，取最接近的无损")
        if aac:
            return done(max(aac, key=_rank), "这首没有无损，取最好的 AAC")
    else:
        limit = 64 if c.family == HE_AAC else c.kbps
        within = [r for r in aac if r.kbps <= limit]
        if within:
            return done(max(within, key=_rank), "上限内最好的")
        if aac:
            return done(min(aac, key=_rank), "上限内没有，取最接近的 AAC")
        if lossless:
            return done(min(lossless, key=_rank), "这首没有 AAC，取最小的无损")
    raise NoRenditionError("播放列表里没有可用的音质")
