"""wrapper-manager / wrapper-lite 的 HTTP 客户端。

这是 WorldObservationLog 现在推荐的方式（AppleMusicDecrypt v3 用的就是它）：
wrapper 不再逐个样本帮你解密，而是在 /key 返回一份“解密模板”，样本在本机用
temari（MIT，Rust 编译的库）解密，速度随 CPU 核数提升。

接口（全部是 JSON 信封 {"code":0,"msg":"SUCCESS","data":{...}}，code=2 表示登录需要双重认证码）：
    GET  /status                      → {status, regions, clientCount, ready}（manager）或 {regions}（lite）
    GET  /m3u8?adamId=                → {m3u8}
    GET  /key?adamId=&uri=            → 解密模板（交给 temari.Temari.from_json）
    GET  /lyrics?adamId=&language=&syllable=0|1 → {lyrics}
    POST /login  {username,password[,code]}     （仅 manager）
    POST /logout {username}                     （仅 manager）
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass


class ManagerError(Exception):
    def __init__(self, msg: str, code: int = -1, status: int = 0):
        super().__init__(msg)
        self.code = code
        self.status = status


NEED_2FA = 2
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_DEFAULT = urllib.request.build_opener()


@dataclass
class WrapperHttp:
    url: str = "127.0.0.1:8080"
    timeout: float = 30.0

    @property
    def base(self) -> str:
        u = self.url.strip().rstrip("/")
        return u if u.startswith(("http://", "https://")) else f"http://{u}"

    def _call(self, method: str, path: str, params: dict | None = None, body: dict | None = None,
              timeout: float | None = None) -> dict:
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method,
                                     headers={"Content-Type": "application/json"} if data else {})
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        # 系统代理（Clash 之类）可能连 127.0.0.1 也代理，本机服务一律直连
        opener = _DIRECT if host in ("127.0.0.1", "localhost", "::1") or host.startswith("192.168.") else _DEFAULT
        try:
            with opener.open(req, timeout=timeout or self.timeout) as r:
                raw, status = r.read(), r.status
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise ManagerError(f"这个 wrapper 不支持 {path}（HTTP 404）", status=404) from None
            raw, status = e.read(), e.code
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            reason = getattr(e, "reason", e)
            raise ManagerError(f"连不上 wrapper {self.base}：{reason}") from None
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            raise ManagerError(f"wrapper 返回的不是 JSON（HTTP {status}）", status=status) from None
        code = payload.get("code", -1) if isinstance(payload, dict) else -1
        if code != 0:
            raise ManagerError(str(payload.get("msg") or f"wrapper 错误 {code}"), code=code, status=status)
        data = payload.get("data")
        return data if isinstance(data, dict) else {}

    # ── 查询 ──
    def status(self, timeout: float = 3.0) -> dict:
        return self._call("GET", "/status", timeout=timeout)

    def probe(self) -> dict:
        """{online, ready, manager, regions, accounts, error}"""
        try:
            st = self.status()
        except ManagerError as e:
            return {"online": False, "ready": False, "manager": False, "regions": [], "accounts": 0, "error": str(e)}
        regions = st.get("regions") or []
        manager = "clientCount" in st or "ready" in st
        ready = bool(st.get("ready")) if manager else bool(regions)
        if manager and not ready and regions:
            ready = True
        return {"online": True, "ready": ready, "manager": manager, "regions": regions,
                "accounts": int(st.get("clientCount") or len(regions)), "error": ""}

    def m3u8(self, adam_id: str) -> str:
        try:
            return str(self._call("GET", "/m3u8", {"adamId": adam_id}, timeout=15).get("m3u8") or "")
        except ManagerError:
            return ""

    def key_json(self, adam_id: str, uri: str) -> str:
        return json.dumps(self._call("GET", "/key", {"adamId": adam_id, "uri": uri}))

    def lyrics(self, adam_id: str, language: str, syllable: bool = True) -> str:
        try:
            data = self._call("GET", "/lyrics", {"adamId": adam_id, "language": language,
                                                  "syllable": "1" if syllable else "0"})
        except ManagerError:
            return ""
        return str(data.get("lyrics") or "")

    # ── 账号（只有 wrapper-manager 有） ──
    def login(self, username: str, password: str, code: str | None = None) -> dict:
        """返回 {"done": True} 或 {"need_code": True}。密码只转发给本机的 wrapper，Honeycrisp 不保存。"""
        body = {"username": username, "password": password}
        if code:
            body["code"] = code
        try:
            self._call("POST", "/login", body=body, timeout=180)
            return {"done": True}
        except ManagerError as e:
            if e.code == NEED_2FA:
                return {"need_code": True}
            raise

    def logout(self, username: str) -> None:
        self._call("POST", "/logout", body={"username": username})
