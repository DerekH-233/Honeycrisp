"""Apple Music 目录 API 客户端（amp-api.music.apple.com）。

只用标准库（urllib），不依赖 gamdl 的内部接口，这样两个下载引擎都能复用：
- 开发者令牌：从 music.apple.com 网页播放器的 JS 里读出来，按 JWT 的 exp 缓存到 ~/.honeycrisp/token.json
- 用户令牌：cookies.txt 里的 media-user-token
- 目录：搜索、专辑、歌单、单曲、艺人、歌词（TTML）、动态封面
"""
from __future__ import annotations

import base64
import logging
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Iterable

from amdl.appdirs import DATA_DIR

TOKEN_CACHE = DATA_DIR / "token.json"
AMP = "https://amp-api.music.apple.com"
WEB = "https://music.apple.com"
log = logging.getLogger("honeycrisp")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class AppleApiError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


# ── cookies ────────────────────────────────────────────────────

def read_cookies(path: str | Path) -> dict[str, str]:
    """读 Netscape 格式 cookies.txt，返回 {name: value}（只取 apple.com 的）。

    自己按 UTF-8 解析，不用 MozillaCookieJar：它按系统编码读文件，中文 Windows（GBK）上会炸；
    而且有些导出工具不写文件头、或者给 HttpOnly 的行加 “#HttpOnly_” 前缀。
    """
    out: dict[str, str] = {}
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    stripped = text.lstrip()
    if stripped.startswith(("[", "{")):
        # 有的扩展导出 JSON：[{"domain": ..., "name": ..., "value": ...}, ...]
        try:
            data = json.loads(stripped)
            items = data.get("cookies", []) if isinstance(data, dict) else data
            for c in items:
                if isinstance(c, dict) and "apple.com" in str(c.get("domain", "")) and c.get("name"):
                    out[str(c["name"])] = str(c.get("value", ""))
            return out
        except ValueError:
            pass
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("#HttpOnly_"):
            line = line[len("#HttpOnly_"):]
        if not line or line.startswith("#"):
            continue
        cols = line.split("\t")
        if len(cols) >= 7 and "apple.com" in cols[0]:
            out[cols[5]] = cols[6]
    return out


def _jwt_exp(token: str) -> float:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload)).get("exp", 0))
    except Exception:
        return 0.0


# ── HTTP ──────────────────────────────────────────────────────

def _http(url: str, headers: dict[str, str] | None = None, timeout: float = 20.0,
          retries: int = 3) -> bytes:
    req_headers = {"User-Agent": UA, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)
    last: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers=req_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            body = b""
            try:
                body = e.read()
            except Exception:
                pass
            if e.code in (429, 500, 502, 503, 504) and attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
                last = e
                continue
            msg = _error_text(body) or e.reason or "HTTP error"
            raise AppleApiError(f"HTTP {e.code}: {msg}", e.code) from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
            if attempt + 1 < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
    raise AppleApiError(f"网络错误: {last}")


def _error_text(body: bytes) -> str:
    try:
        j = json.loads(body)
        errs = j.get("errors") or []
        if errs:
            e = errs[0]
            return str(e.get("detail") or e.get("title") or e.get("code") or "")
    except Exception:
        pass
    return ""


_SCRIPT_RE = re.compile(r'/assets/[^"\'\s<>()]+?\.js')
_TOKEN_RE = re.compile(r'(eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)')


def _token_from_web() -> str:
    """从网页播放器的脚本里找开发者令牌。页面结构变过好几次，所以尽量宽松：
    先找 index 开头的脚本，再找其他脚本；令牌不要求带引号。"""
    last = ""
    for page in (f"{WEB}/us/browse", WEB):
        try:
            html = _http(page, timeout=20).decode("utf-8", "replace")
        except AppleApiError as e:
            last = str(e)
            continue
        scripts = list(dict.fromkeys(_SCRIPT_RE.findall(html)))
        scripts.sort(key=lambda s: (0 if "/index" in s else 1, len(s)))
        if not scripts:
            last = f"{page} 里没有脚本链接"
            continue
        for src in scripts[:12]:
            try:
                js = _http(WEB + src, timeout=30).decode("utf-8", "replace")
            except AppleApiError as e:
                last = str(e)
                continue
            for m in _TOKEN_RE.finditer(js):
                tok = m.group(1)
                if _jwt_exp(tok) > time.time():
                    return tok
        last = "脚本里没找到有效的开发者令牌"
    raise AppleApiError(f"获取开发者令牌失败：{last}")


def _token_from_gamdl() -> str:
    """装了 gamdl 时，用它的取令牌逻辑兜底（v1 一直在用，验证过能用）。"""
    try:
        import inspect

        from gamdl.api import AppleMusicApi  # type: ignore
    except Exception:
        return ""
    for name in ("get_token", "_get_token", "fetch_token", "get_developer_token"):
        fn = getattr(AppleMusicApi, name, None)
        if fn is None:
            continue
        try:
            res = fn() if isinstance(inspect.getattr_static(AppleMusicApi, name), (staticmethod, classmethod)) else None
            if inspect.isawaitable(res):
                import asyncio
                res = asyncio.run(res)
            if isinstance(res, str) and res.startswith("eyJ"):
                return res
        except Exception:
            continue
    return ""


def fetch_dev_token(force: bool = False) -> str:
    """开发者令牌：先用缓存，过期（或剩不到 1 天）再从网页播放器重新读，最后用 gamdl 兜底。"""
    if not force:
        try:
            cached = json.loads(TOKEN_CACHE.read_text(encoding="utf-8"))
            tok = cached.get("token", "")
            if tok and _jwt_exp(tok) - time.time() > 86400:
                return tok
        except Exception:
            pass
    try:
        token = _token_from_web()
    except AppleApiError as e:
        log.warning("网页取令牌失败：%s", e)
        token = _token_from_gamdl()
        if not token:
            raise
    try:
        TOKEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_CACHE.write_text(json.dumps({"token": token}), encoding="utf-8")
    except OSError:
        pass
    return token


def diagnose(cookies_path: str | Path, language: str = "zh-Hans") -> list[dict]:
    """一步一步检查 cookies，返回 [{step, ok, detail}]，在界面上逐条显示，哪一步坏了一目了然。"""
    steps: list[dict] = []

    def add(step: str, ok: bool, detail: str = "") -> bool:
        steps.append({"step": step, "ok": ok, "detail": detail})
        (log.info if ok else log.warning)("cookies 诊断 [%s] %s %s", step, "OK" if ok else "失败", detail)
        return ok

    p = Path(cookies_path)
    if not add("读取文件", p.is_file(), str(p) if p.is_file() else f"找不到文件：{p}"):
        return steps
    try:
        cookies = read_cookies(p)
    except Exception as e:
        add("解析 cookies", False, f"{e}")
        return steps
    apple = len(cookies)
    if not add("解析 cookies", apple > 0, f"找到 {apple} 个 apple.com 的 cookie" if apple else
               "文件里没有 apple.com 的 cookie：请在 music.apple.com 页面上导出，并选择 Netscape 格式"):
        return steps
    mut = cookies.get("media-user-token", "")
    if not add("登录令牌", bool(mut), f"media-user-token 长度 {len(mut)}" if mut else
               "缺少 media-user-token：导出时 music.apple.com 必须是已登录状态"):
        return steps
    try:
        tok = fetch_dev_token()
        add("连接 Apple", True, f"开发者令牌有效期到 {time.strftime('%Y-%m-%d', time.localtime(_jwt_exp(tok)))}")
    except AppleApiError as e:
        add("连接 Apple", False, f"{e}（检查网络 / 代理能否打开 music.apple.com）")
        return steps
    client = AppleMusicClient(p, language=language)
    try:
        info = client.account()
    except AppleApiError as e:
        hint = "cookies 已过期或不属于这个浏览器会话，请重新登录后再导出" if e.status in (401, 403) else ""
        add("验证账户", False, f"{e} {hint}".strip())
        return steps
    add("验证账户", True, f"商店地区：{info['storefront']}")
    add("订阅状态", bool(info["subscription"]), "订阅有效" if info["subscription"] else "这个账号没有有效的 Apple Music 订阅")
    return steps


# ── 客户端 ────────────────────────────────────────────────────

class AppleMusicClient:
    """线程安全的同步客户端；异步代码里用 asyncio.to_thread 调用。"""

    def __init__(self, cookies_path: str | Path | None = None, language: str = "zh-Hans",
                 storefront: str | None = None):
        self.cookies: dict[str, str] = read_cookies(cookies_path) if cookies_path else {}
        self.media_user_token = self.cookies.get("media-user-token", "")
        self.language = language or "zh-Hans"
        self._storefront = (storefront or "").lower() or None
        self._dev_token: str | None = None
        self._lock = threading.Lock()

    # ── 基础 ──
    @property
    def dev_token(self) -> str:
        with self._lock:
            if not self._dev_token:
                self._dev_token = fetch_dev_token()
            return self._dev_token

    def _headers(self) -> dict[str, str]:
        h = {
            "Authorization": f"Bearer {self.dev_token}",
            "Origin": WEB,
            "Referer": WEB + "/",
            "Accept": "application/json",
        }
        if self.media_user_token:
            h["media-user-token"] = self.media_user_token
            # HTTP 头只能是 latin-1：带中文等字符的 cookie 直接跳过，免得整个请求失败
            cookie = "; ".join(f"{k}={v}" for k, v in self.cookies.items() if k and v and f"{k}{v}".isascii())
            if cookie:
                h["Cookie"] = cookie
        return h

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict:
        q = dict(params or {})
        q.setdefault("l", self.language)
        url = AMP + path + ("?" + urllib.parse.urlencode(q, safe=",[]") if q else "")
        try:
            raw = _http(url, self._headers())
        except AppleApiError as e:
            if e.status == 401:
                # 开发者令牌被吊销了：强制刷新一次再试
                with self._lock:
                    self._dev_token = fetch_dev_token(force=True)
                raw = _http(url, self._headers())
            else:
                raise
        return json.loads(raw or b"{}")

    def _paginate(self, first: dict, limit_pages: int = 50) -> list[dict]:
        items = list(first.get("data") or [])
        nxt = first.get("next")
        pages = 0
        while nxt and pages < limit_pages:
            pages += 1
            path, _, query = nxt.partition("?")
            params = dict(urllib.parse.parse_qsl(query))
            page = self.get(path, params)
            items.extend(page.get("data") or [])
            nxt = page.get("next")
        return items

    # ── 账户 ──
    @property
    def storefront(self) -> str:
        if not self._storefront:
            sf = ""
            if self.media_user_token:
                try:
                    data = self.get("/v1/me/storefront").get("data") or []
                    sf = (data[0].get("id") if data else "") or ""
                except AppleApiError:
                    sf = ""
            self._storefront = (sf or "us").lower()
        return self._storefront

    def account(self) -> dict:
        """{'storefront': 'cn', 'subscription': True}"""
        if not self.media_user_token:
            raise AppleApiError("cookies 里没有 media-user-token，请在登录状态下重新导出 cookies")
        info = self.get("/v1/me/account", {"meta": "subscription"})
        active = bool(((info.get("meta") or {}).get("subscription") or {}).get("active"))
        return {"storefront": self.storefront, "subscription": active}

    # ── 目录 ──
    def search(self, term: str, types: Iterable[str] = ("songs", "albums", "playlists", "artists"),
               limit: int = 20, offset: int = 0) -> dict[str, list[dict]]:
        j = self.get(f"/v1/catalog/{self.storefront}/search", {
            "term": term, "types": ",".join(types), "limit": str(limit), "offset": str(offset),
        })
        results = j.get("results") or {}
        return {t: (results.get(t) or {}).get("data") or [] for t in types}

    def song(self, song_id: str, storefront: str | None = None) -> dict:
        j = self.get(f"/v1/catalog/{storefront or self.storefront}/songs/{song_id}", {
            "extend": "extendedAssetUrls", "include": "albums",
        })
        data = j.get("data") or []
        if not data:
            raise AppleApiError(f"找不到歌曲 {song_id}（可能在你账户所在地区不可用）", 404)
        return data[0]

    def album(self, album_id: str, storefront: str | None = None) -> dict:
        sf = storefront or self.storefront
        j = self.get(f"/v1/catalog/{sf}/albums/{album_id}", {
            "extend": "extendedAssetUrls,editorialVideo", "include": "tracks",
        })
        data = j.get("data") or []
        if not data:
            raise AppleApiError(f"找不到专辑 {album_id}", 404)
        album = data[0]
        tracks = (album.get("relationships") or {}).get("tracks") or {}
        if tracks.get("next"):
            tracks["data"] = self._paginate(tracks)
            tracks.pop("next", None)
        return album

    def playlist(self, playlist_id: str, storefront: str | None = None, library: bool = False) -> dict:
        if library or playlist_id.startswith(("p.", "i.", "l.")):
            j = self.get(f"/v1/me/library/playlists/{playlist_id}", {"include": "tracks", "extend": "catalogId"})
        else:
            j = self.get(f"/v1/catalog/{storefront or self.storefront}/playlists/{playlist_id}",
                         {"include": "tracks"})
        data = j.get("data") or []
        if not data:
            raise AppleApiError(f"找不到歌单 {playlist_id}", 404)
        pl = data[0]
        tracks = (pl.get("relationships") or {}).get("tracks") or {}
        if tracks.get("next"):
            tracks["data"] = self._paginate(tracks)
            tracks.pop("next", None)
        return pl

    def artist(self, artist_id: str, storefront: str | None = None) -> dict:
        sf = storefront or self.storefront
        j = self.get(f"/v1/catalog/{sf}/artists/{artist_id}")
        data = j.get("data") or []
        if not data:
            raise AppleApiError(f"找不到艺人 {artist_id}", 404)
        art = data[0]
        albums_first = self.get(f"/v1/catalog/{sf}/artists/{artist_id}/albums", {"limit": "100"})
        art["albums"] = self._paginate(albums_first)
        return art

    def lyrics_ttml(self, song_id: str, storefront: str | None = None) -> str:
        """逐字歌词优先，退回逐行；拿不到返回空串。需要 media-user-token。"""
        if not self.media_user_token:
            return ""
        sf = storefront or self.storefront
        for kind in ("syllable-lyrics", "lyrics"):
            try:
                j = self.get(f"/v1/catalog/{sf}/songs/{song_id}/{kind}", {"l[lyrics]": self.language})
            except AppleApiError:
                continue
            data = j.get("data") or []
            ttml = ((data[0].get("attributes") or {}).get("ttml") if data else "") or ""
            if ttml:
                return ttml
        return ""


# ── 结果整理成前端好用的形状 ────────────────────────────────────

def artwork_url(template: str | None, size: int | str = 1400, fmt: str = "jpg") -> str:
    if not template:
        return ""
    if isinstance(size, str) and "x" in size:
        w, h = size.split("x", 1)
    else:
        w = h = str(size)
    return template.replace("{w}", w).replace("{h}", h).replace("{f}", fmt).replace("{c}", "")


def _attrs(item: dict) -> dict:
    return item.get("attributes") or {}


def track_summary(item: dict, album: dict | None = None) -> dict:
    a = _attrs(item)
    play = a.get("playParams") or {}
    catalog_id = play.get("catalogId") or (item.get("id") if str(item.get("id", "")).isdigit() else "")
    album_attrs = _attrs(album) if album else {}
    return {
        "id": catalog_id or item.get("id"),
        "type": item.get("type", "songs"),
        "name": a.get("name", ""),
        "artist": a.get("artistName", ""),
        "album": a.get("albumName", album_attrs.get("name", "")),
        "disc": a.get("discNumber") or 1,
        "track": a.get("trackNumber") or 0,
        "durationMs": a.get("durationInMillis") or 0,
        "isrc": a.get("isrc", ""),
        "artwork": (a.get("artwork") or album_attrs.get("artwork") or {}).get("url", ""),
        "traits": a.get("audioTraits") or [],
        "hasLyrics": bool(a.get("hasLyrics")),
        "hasTimeSyncedLyrics": bool(a.get("hasTimeSyncedLyrics")),
        "explicit": a.get("contentRating") == "explicit",
        "releaseDate": a.get("releaseDate", ""),
        "genre": (a.get("genreNames") or [""])[0],
        "playable": bool(play) and item.get("type") != "music-videos",
        "isVideo": item.get("type") == "music-videos",
    }


def collection_summary(item: dict, with_tracks: bool = True) -> dict:
    a = _attrs(item)
    kind = item.get("type", "")
    out = {
        "id": item.get("id"),
        "type": kind,
        "name": a.get("name", ""),
        "artist": a.get("artistName") or a.get("curatorName", ""),
        "artwork": (a.get("artwork") or {}).get("url", ""),
        "releaseDate": a.get("releaseDate", "") or a.get("lastModifiedDate", ""),
        "trackCount": a.get("trackCount") or 0,
        "traits": a.get("audioTraits") or [],
        "label": a.get("recordLabel", ""),
        "copyright": a.get("copyright", ""),
        "isCompilation": bool(a.get("isCompilation")),
        "isSingle": bool(a.get("isSingle")),
        "genre": (a.get("genreNames") or [""])[0],
        "description": ((a.get("editorialNotes") or a.get("description") or {}).get("standard")
                        or (a.get("editorialNotes") or a.get("description") or {}).get("short") or ""),
        "motion": bool(a.get("editorialVideo")),
    }
    if with_tracks:
        rel = ((item.get("relationships") or {}).get("tracks") or {}).get("data") or []
        album_ctx = item if kind == "albums" else None
        out["tracks"] = [track_summary(t, album_ctx) for t in rel]
        if not out["trackCount"]:
            out["trackCount"] = len(out["tracks"])
    return out


def artist_summary(item: dict) -> dict:
    a = _attrs(item)
    return {
        "id": item.get("id"),
        "type": "artists",
        "name": a.get("name", ""),
        "artwork": (a.get("artwork") or {}).get("url", ""),
        "genre": (a.get("genreNames") or [""])[0],
        "albums": [collection_summary(x, with_tracks=False) for x in item.get("albums") or []],
    }


def motion_cover_url(album: dict) -> str:
    """专辑的动态封面（HLS m3u8）；没有返回空串。"""
    ev = _attrs(album).get("editorialVideo") or {}
    for key in ("motionDetailSquare", "motionSquareVideo1x1", "motionDetailTall"):
        url = (ev.get(key) or {}).get("video")
        if url:
            return url
    return ""
