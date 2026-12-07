"""FairPlay 引擎的离线测试（不需要网络、不需要 Apple 账号）。

运行：python -m pytest tests  或  python tests/test_engine.py
需要 PATH 里有 ffmpeg（端到端那一项没有 ffmpeg 会跳过）。
"""
from __future__ import annotations

import hashlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from amdl.apple.urls import parse_link  # noqa: E402
from amdl.engine import alac, hls, lyrics, mp4, quality as q, templates as tpl  # noqa: E402
from amdl.engine.wrapper import DecryptSession, WrapperConfig  # noqa: E402

PREFETCH = hls.PREFETCH_KEY
CONTENT_KEY = "skd://itunes.apple.com/AAA/s1/e1"
XOR = 0x5A

MASTER = """#EXTM3U
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio-alac-stereo-44100-16",NAME="a",CHANNELS="2",SAMPLE-RATE="44100",BIT-DEPTH="16"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio-alac-stereo-96000-24",NAME="a",CHANNELS="2",SAMPLE-RATE="96000",BIT-DEPTH="24"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio-alac-stereo-192000-24",NAME="a",CHANNELS="2",SAMPLE-RATE="192000",BIT-DEPTH="24"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio-stereo-256",NAME="a",CHANNELS="2"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio-HE-stereo-64",NAME="a",CHANNELS="2"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio-atmos-2768",NAME="a",CHANNELS="16/JOC"
#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="audio-stereo-256-binaural",NAME="a",CHANNELS="2/-/BINAURAL"
#EXT-X-STREAM-INF:BANDWIDTH=1100000,AVERAGE-BANDWIDTH=900000,CODECS="alac",AUDIO="audio-alac-stereo-44100-16"
p1/prog.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=3500000,AVERAGE-BANDWIDTH=3000000,CODECS="alac",AUDIO="audio-alac-stereo-96000-24"
p2/prog.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=7000000,AVERAGE-BANDWIDTH=6000000,CODECS="alac",AUDIO="audio-alac-stereo-192000-24"
p3/prog.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=280000,AVERAGE-BANDWIDTH=260000,CODECS="mp4a.40.2",AUDIO="audio-stereo-256"
p4/prog.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=70000,CODECS="mp4a.40.5",AUDIO="audio-HE-stereo-64"
p5/prog.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=800000,AVERAGE-BANDWIDTH=768000,CODECS="ec-3",AUDIO="audio-atmos-2768"
p6/prog.m3u8
#EXT-X-STREAM-INF:BANDWIDTH=280000,CODECS="mp4a.40.2",AUDIO="audio-stereo-256-binaural"
p7/prog.m3u8
"""


# ── 纯逻辑 ────────────────────────────────────────────────────

def test_links():
    l = parse_link("https://music.apple.com/cn/album/x/1440857781?i=1440857795")
    assert l and l.kind == "albums" and l.id == "1440857781" and l.song_id == "1440857795" and l.storefront == "cn"
    assert parse_link("music.apple.com/us/playlist/today/pl.f4d106fed2bd41149aaacabb233eb5eb").kind == "playlists"
    assert parse_link("https://music.apple.com/us/song/1440857795").kind == "songs"
    assert parse_link("https://music.apple.com/library/playlist/p.AbCd123").library
    assert parse_link("https://example.com/album/1") is None


def test_quality_ladder():
    v = hls.parse_master(MASTER, "https://x/master.m3u8")
    assert len(v) == 7 and v[0].url == "https://x/p1/prog.m3u8"
    best = q.choose(v, q.QualityPolicy())
    assert best.kind == "alac" and best.rendition.sample_rate == 192000
    c96 = q.choose(v, q.QualityPolicy.from_settings("alac:24:96000", "off"))
    assert c96.rendition.sample_rate == 96000 and "上限内最好的" in c96.reason
    c48 = q.choose(v, q.QualityPolicy.from_settings("alac:24:48000", "off"))
    assert c48.rendition.sample_rate == 44100
    aac = q.choose(v, q.QualityPolicy.from_settings("aac:256", "off"))
    assert aac.kind == "aac" and aac.rendition.kbps == 256 and not aac.variant.binaural
    he = q.choose(v, q.QualityPolicy.from_settings("aac:64", "off"))
    assert he.rendition.family == q.HE_AAC
    at = q.choose(v, q.QualityPolicy.from_settings("alac:24:0", "atmos"))
    assert at.kind == "atmos" and at.codec == "ec-3" and at.rendition.kbps == 768
    sp = q.choose(v, q.QualityPolicy.from_settings("alac:24:0", "spatial"))
    assert sp.kind == "spatial" and sp.variant.binaural
    # 只有 AAC 的歌：无损上限回退到 AAC，并说明原因
    only_aac = [x for x in v if not x.alac]
    fb = q.choose(only_aac, q.QualityPolicy())
    assert fb.kind == "aac" and "没有无损" in fb.reason
    # 想要全景声但这首没有：回到立体声，并说明
    no_atmos = [x for x in v if not x.atmos]
    na = q.choose(no_atmos, q.QualityPolicy.from_settings("alac:24:0", "atmos"))
    assert na.kind == "alac" and "没有全景声" in na.reason
    assert q.RenditionSpec.parse("garbage") is None


def test_media_playlist_keys():
    text = f"""#EXTM3U
#EXT-X-MAP:URI="P1.mp4",BYTERANGE="700@0"
#EXT-X-KEY:METHOD=SAMPLE-AES,URI="{PREFETCH}",KEYFORMAT="com.apple.streamingkeydelivery",KEYFORMATVERSIONS="1"
#EXT-X-KEY:METHOD=SAMPLE-AES,URI="data:;base64,AAA",KEYFORMAT="urn:uuid:edef8ba9",KEYFORMATVERSIONS="1"
#EXTINF:6.0,
#EXT-X-BYTERANGE:1000@700
P1.mp4
#EXT-X-KEY:METHOD=SAMPLE-AES,URI="{CONTENT_KEY}",KEYFORMAT="com.apple.streamingkeydelivery",KEYFORMATVERSIONS="1"
#EXTINF:6.0,
#EXT-X-BYTERANGE:1200
P1.mp4
#EXTINF:6.0,
#EXT-X-BYTERANGE:900
P1.mp4
"""
    m = hls.parse_media(text, "https://cdn/x/prog.m3u8")
    assert m.init.offset == 0 and m.init.length == 700
    assert [(s.range.offset, s.range.length) for s in m.segments] == [(700, 1000), (1700, 1200), (2900, 900)]
    assert [s.key_uri for s in m.segments] == [PREFETCH, CONTENT_KEY, CONTENT_KEY]
    assert m.keys == [PREFETCH, CONTENT_KEY] and m.single_file == "https://cdn/x/P1.mp4"


def test_templates():
    v = tpl.TemplateValues(artist="A/B", album="X: Live - EP", title="T?", track=3, disc=2, date="2020-05-01",
                           codec="alac", bit_depth=24, sample_rate=96000)
    assert tpl.expand("{albumartist}/{album}", v) == "A／B/X_ Live - EP"
    assert tpl.expand("{disc}-{track:02d} {title} {quality}", v) == "2-03 T_ [ALAC] [24B-96kHz]"
    assert tpl.strip_ep_single("X - EP") == "X" and tpl.strip_ep_single("Y - Single") == "Y"
    assert tpl.expand("{year}/{nope}", v) == "2020/{nope}"
    assert tpl.sanitize("CON") == "_CON"


def test_lyrics():
    ttml = """<tt xmlns="http://www.w3.org/ns/ttml" xmlns:itunes="http://music.apple.com/lyric-ttml-internal" itunes:timing="Word"><body><div>
<p begin="0:01.000" end="0:03.000"><span begin="0:01.000" end="0:01.500">Hello</span> <span begin="0:01.600" end="0:02.000">world</span></p>
<p begin="1:02.250" end="1:04.000"><span begin="1:02.250" end="1:03.000">Bye</span></p>
</div></body></tt>"""
    assert lyrics.to_lrc(ttml).splitlines() == ["[00:01.00]Hello world", "[01:02.25]Bye"]
    assert lyrics.to_lrc(ttml, word_level=True).splitlines()[0] == "[00:01.00]<00:01.00>Hello <00:01.60>world"
    assert lyrics.to_plain(ttml) == "Hello world\nBye"


def test_alac_tail():
    cfg = mp4.AlacConfig(max_block=4, bits=16, channels=2)
    n = cfg.full_escape_bytes                    # (23 + 128 + 3 + 7)//8 = 20
    end_bit = 23 + 4 * 2 * 16
    good = bytearray(n)
    for i in range(3):
        b = end_bit + i
        good[b // 8] |= 1 << (7 - b % 8)
    assert alac.inspect_tail(good[-4:], cfg) == alac.CLEAN
    bad = bytearray(good)
    bad[end_bit // 8] &= ~(1 << (7 - end_bit % 8)) & 0xFF
    bad[-1] |= 1
    assert alac.inspect_tail(bad[-4:], cfg) == alac.MISSING_END
    rep = alac.AlacReport()
    alac.check_sample(bad, cfg, rep, repair=True)
    assert bad == good and rep.repaired == 1 and rep.finish().status == alac.CLEAN


# ── 端到端：加密 → 假 wrapper 解密 → ffmpeg ─────────────────────

class FakeWrapper:
    """按真实协议实现的假解密服务：XOR 0x5A，并记录每个密钥解了多少个样本。"""

    def __init__(self):
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen()
        self.port = self.srv.getsockname()[1]
        self.used: dict[tuple[str, str], int] = {}
        self.clean_close = False
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _read(self, c, n):
        b = b""
        while len(b) < n:
            x = c.recv(n - len(b))
            if not x:
                raise EOFError
            b += x
        return b

    def _serve(self):
        c, _ = self.srv.accept()
        try:
            while True:
                n = self._read(c, 1)[0]
                if n == 0:                      # 结束当前密钥（4 个 0）之后再来一个 0：整首结束
                    self.clean_close = True
                    return
                adam = self._read(c, n).decode()
                uri = self._read(c, self._read(c, 1)[0]).decode()
                while True:
                    size = struct.unpack("<I", self._read(c, 4))[0]
                    if size == 0:
                        break
                    data = self._read(c, size)
                    self.used[(adam, uri)] = self.used.get((adam, uri), 0) + 1
                    c.sendall(bytes(x ^ XOR for x in data))
        except EOFError:
            pass
        finally:
            c.close()


def _box(typ: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", 8 + len(payload)) + typ + payload


def _grow_parents(buf: bytearray, path_starts: list[int], delta: int) -> None:
    for s in path_starts:
        size = struct.unpack_from(">I", buf, s)[0]
        struct.pack_into(">I", buf, s, size + delta)


def _encrypt_init(init: bytearray) -> bytearray:
    """alac 条目 → enca，并在条目里加 sinf/frma（像 Apple 的文件那样）。"""
    moov = mp4.find(init, 0, len(init), b"moov")
    trak = mp4.find(init, moov.payload, moov.end, b"trak")
    mdia = mp4.find(init, trak.payload, trak.end, b"mdia")
    minf = mp4.find(init, mdia.payload, mdia.end, b"minf")
    stbl = mp4.find(init, minf.payload, minf.end, b"stbl")
    stsd = mp4.find(init, stbl.payload, stbl.end, b"stsd")
    entry = next(mp4.iter_boxes(init, stsd.payload + 8, stsd.end))
    assert entry.type == b"alac"
    sinf = _box(b"sinf", _box(b"frma", b"alac") + _box(b"schm", b"\0\0\0\0cbcs\0\x01\0\0"))
    out = bytearray(init[:entry.end]) + sinf + init[entry.end:]
    _grow_parents(out, [moov.start, trak.start, mdia.start, minf.start, stbl.start, stsd.start, entry.start], len(sinf))
    out[entry.start + 4:entry.start + 8] = b"enca"
    return out


def _encrypt_segment(seg: bytearray) -> bytearray:
    """样本 XOR，traf 里加一个 senc，并修正 trun 的 data_offset。"""
    runs = mp4.parse_segment(seg)
    for r in runs:
        for off, size in r.samples:
            seg[off:off + size] = bytes(x ^ XOR for x in seg[off:off + size])
    moof = mp4.find(seg, 0, len(seg), b"moof")
    traf = mp4.find(seg, moof.payload, moof.end, b"traf")
    senc = _box(b"senc", b"\0\0\0\0" + struct.pack(">I", 0))
    out = bytearray(seg[:traf.end]) + senc + seg[traf.end:]
    _grow_parents(out, [moof.start, traf.start], len(senc))
    trun = mp4.find(out, moof.payload, moof.end + len(senc), b"traf", b"trun")
    flags = struct.unpack_from(">I", out, trun.payload)[0] & 0xFFFFFF
    if flags & 1:
        off = trun.payload + 8
        struct.pack_into(">i", out, off, struct.unpack_from(">i", out, off)[0] + len(senc))
    return out


def _pcm_md5(ffmpeg: str, path: Path) -> str:
    raw = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-f", "s16le", "-"], capture_output=True, check=True).stdout
    return hashlib.md5(raw).hexdigest()


def test_end_to_end_decrypt():
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        print("skip: no ffmpeg")
        return
    from amdl.engine import fairplay

    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        src = d / "src.mp4"
        subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
                        "-ac", "2", "-ar", "44100", "-c:a", "alac", "-frag_duration", "1000000",
                        "-movflags", "+frag_keyframe+empty_moov+default_base_moof", str(src)], check=True)
        data = src.read_bytes()
        boxes = list(mp4.iter_boxes(data, 0, len(data)))
        moov = next(b for b in boxes if b.type == b"moov")
        init = _encrypt_init(bytearray(data[:moov.end]))
        segs, cur = [], None
        for b in boxes:
            if b.type == b"moof":
                cur = bytearray(data[b.start:b.end])
            elif b.type == b"mdat" and cur is not None:
                cur += data[b.start:b.end]
                segs.append(_encrypt_segment(cur))
                cur = None
        assert len(segs) >= 3

        blob = bytes(init) + b"".join(bytes(s) for s in segs)
        enc = d / "enc.mp4"
        enc.write_bytes(blob)
        lines = ["#EXTM3U", f'#EXT-X-MAP:URI="enc.mp4",BYTERANGE="{len(init)}@0"']
        pos = len(init)
        for i, s in enumerate(segs):
            key = PREFETCH if i == 0 else CONTENT_KEY
            lines.append(f'#EXT-X-KEY:METHOD=SAMPLE-AES,URI="{key}",KEYFORMAT="com.apple.streamingkeydelivery"')
            lines += ["#EXTINF:1.0,", f"#EXT-X-BYTERANGE:{len(s)}@{pos}", "enc.mp4"]
            pos += len(s)
        media = hls.parse_media("\n".join(lines), f"file://{d}/prog.m3u8")

        def local_fetch(r):
            raw = enc.read_bytes()
            return raw[r.offset:r.offset + r.length] if r.length else raw

        fairplay.fetch = local_fetch
        fw = FakeWrapper()
        opts = fairplay.EngineOptions(output_path=d, temp_path=d, ffmpeg=ffmpeg, segment_concurrency=3,
                                      wrapper=WrapperConfig("127.0.0.1", fw.port, 1))
        events = []
        dl = fairplay.FairPlayDownloader(client=None, opts=opts, policy=q.QualityPolicy(), on_event=events.append)
        out = d / "dec.mp4"
        report = alac.AlacReport()
        dl._fetch_and_decrypt("1440857795", media, out, report, 0)
        final = d / "final.m4a"
        fairplay._run_ffmpeg(ffmpeg, ["-i", str(out), "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart", str(final)])

        assert _pcm_md5(ffmpeg, final) == _pcm_md5(ffmpeg, src), "解密后音频和原始音频不一致"
        n0 = len(mp4.parse_segment(bytearray(segs[0]))[0].samples)
        assert fw.used[("0", PREFETCH)] == n0, "第一段应该用 prefetch key、adamId 0"
        assert fw.used[("1440857795", CONTENT_KEY)] > 0
        fw.thread.join(2)
        assert fw.clean_close
        assert events and events[-1]["progress"] == 1
        # 加密盒子都没了，编码也恢复成 alac
        dec = out.read_bytes()
        assert b"enca" not in dec and b"senc" not in dec and b"sinf" not in dec
        assert alac.check_file(final) is not None


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
