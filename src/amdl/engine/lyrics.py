"""Apple TTML 歌词 → LRC / 逐字 LRC / 纯文本。"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

_NS_TT = "{http://www.w3.org/ns/ttml}"


def _parse_time(t: str | None) -> float | None:
    """'1:02.345' / '62.345' / '00:01:02.345' / '62.3s' → 秒"""
    if not t:
        return None
    t = t.strip()
    if t.endswith("ms"):
        return float(t[:-2]) / 1000
    if t.endswith("s"):
        return float(t[:-1])
    parts = t.split(":")
    try:
        nums = [float(p) for p in parts]
    except ValueError:
        return None
    sec = 0.0
    for n in nums:
        sec = sec * 60 + n
    return sec


def _stamp(sec: float) -> str:
    sec = max(0.0, sec)
    m = int(sec // 60)
    s = sec - m * 60
    return f"{m:02d}:{s:05.2f}"


def _text(el: ET.Element) -> str:
    return "".join(el.itertext())


def parse(ttml: str) -> tuple[list[dict], bool]:
    """返回 ([{begin, end, text, words:[{begin,text}]}], 是否带时间轴)"""
    if not ttml:
        return [], False
    try:
        root = ET.fromstring(ttml)
    except ET.ParseError:
        return [], False
    timed = (root.get("{http://www.w3.org/ns/ttml#parameter}timing") or root.get("itunes:timing") or "")
    lines: list[dict] = []
    for p in root.iter(f"{_NS_TT}p"):
        # 跳过翻译 / 背景人声（x-bg）里的嵌套 span 的重复内容：只取直接子 span 作为逐字
        words = []
        for span in p.findall(f"{_NS_TT}span"):
            role = span.get("{http://www.w3.org/ns/ttml#metadata}role") or ""
            if role == "x-bg":
                continue
            b = _parse_time(span.get("begin"))
            txt = _text(span)
            if b is not None:
                tail = span.tail or ""
                words.append({"begin": b, "text": txt + tail})
        text = re.sub(r"\s+", " ", _text(p)).strip() if not words else "".join(w["text"] for w in words).strip()
        lines.append({
            "begin": _parse_time(p.get("begin")),
            "end": _parse_time(p.get("end")),
            "text": text,
            "words": words,
        })
    has_time = any(ln["begin"] is not None for ln in lines) and timed.lower() != "none"
    return lines, has_time


def to_lrc(ttml: str, word_level: bool = False) -> str:
    lines, timed = parse(ttml)
    if not lines:
        return ""
    if not timed:
        return "\n".join(ln["text"] for ln in lines)
    out = []
    for ln in lines:
        if ln["begin"] is None:
            continue
        if word_level and ln["words"]:
            body = "".join(f"<{_stamp(w['begin'])}>{w['text']}" for w in ln["words"])
            out.append(f"[{_stamp(ln['begin'])}]{body}")
        else:
            out.append(f"[{_stamp(ln['begin'])}]{ln['text']}")
    return "\n".join(out)


def to_plain(ttml: str) -> str:
    lines, _ = parse(ttml)
    return "\n".join(ln["text"] for ln in lines)


def render(ttml: str, fmt: str) -> tuple[str, str]:
    """按设置渲染，返回 (内容, 扩展名)。fmt: lrc | lrc-word | ttml | txt"""
    if fmt == "ttml":
        return ttml, ".ttml"
    if fmt == "txt":
        return to_plain(ttml), ".txt"
    return to_lrc(ttml, word_level=(fmt == "lrc-word")), ".lrc"
