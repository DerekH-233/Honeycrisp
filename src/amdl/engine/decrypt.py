"""解密后端：同一个接口，两种实现。

- TcpBackend：经典 wrapper（10020 端口），样本一个个发过去解密。
- HttpBackend：wrapper-manager / wrapper-lite（HTTP），从 /key 拿模板，用 temari 在本机批量解密。

流水线只管调用 ``open(track_id)`` / ``decrypt(samples, key_uri, adam_id)`` / ``close()``。
"""
from __future__ import annotations

import threading
from typing import Any

from amdl.engine.hls import PREFETCH_KEY
from amdl.engine.wrapper import DecryptSession, WrapperConfig
from amdl.engine.wrapper_http import ManagerError, WrapperHttp


class DecryptBackendError(Exception):
    pass


class TcpBackend:
    name = "classic"

    def __init__(self, cfg: WrapperConfig):
        self.cfg = cfg
        self._session: DecryptSession | None = None

    def open(self) -> None:
        self._session = DecryptSession(self.cfg).__enter__()

    def decrypt(self, samples: list[bytes], key_uri: str, adam_id: str) -> list[bytes]:
        assert self._session is not None
        return [self._session.decrypt(s, key_uri, adam_id) for s in samples]

    def close(self) -> None:
        if self._session is not None:
            self._session.__exit__(None, None, None)
            self._session = None


def _load_temari():
    try:
        import temari  # type: ignore
    except ImportError:
        raise DecryptBackendError(
            "缺少 temari 解密库：请运行 pip install temari（打包版已自带）") from None
    return temari


class HttpBackend:
    """模板按 (adamId, keyUri) 缓存；prefetch 的模板和歌曲无关，全程只取一次。"""
    name = "manager"

    def __init__(self, client: WrapperHttp):
        self.client = client
        self._temari: Any = None
        self._templates: dict[tuple[str, str], object] = {}
        self._lock = threading.Lock()

    def open(self) -> None:
        if self._temari is None:
            self._temari = _load_temari()

    def _template(self, key_uri: str, adam_id: str):
        key = ("0", PREFETCH_KEY) if key_uri == PREFETCH_KEY else (adam_id, key_uri)
        with self._lock:
            t = self._templates.get(key)
        if t is not None:
            return t
        try:
            body = self.client.key_json(*key)
        except ManagerError as e:
            raise DecryptBackendError(f"取解密模板失败：{e}") from None
        try:
            t = self._temari.Temari.from_json(body)
        except Exception as e:
            raise DecryptBackendError(f"解密模板无效：{e}") from None
        with self._lock:
            self._templates[key] = t
            # 只保留 prefetch + 最近几首，避免长歌单把内存吃满
            if len(self._templates) > 16:
                for k in list(self._templates)[:-8]:
                    if k[1] != PREFETCH_KEY:
                        old = self._templates.pop(k)
                        try:
                            old.close()  # type: ignore[attr-defined]
                        except Exception:
                            pass
        return t

    def decrypt(self, samples: list[bytes], key_uri: str, adam_id: str) -> list[bytes]:
        if not samples:
            return []
        t = self._template(key_uri, adam_id)
        try:
            return list(t.decrypt_par(samples))  # type: ignore[attr-defined]
        except Exception as e:
            raise DecryptBackendError(f"本地解密失败：{e}") from None

    def close(self) -> None:
        pass  # 模板跨歌曲复用，进程退出时释放

    def shutdown(self) -> None:
        with self._lock:
            for t in self._templates.values():
                try:
                    t.close()  # type: ignore[attr-defined]
                except Exception:
                    pass
            self._templates.clear()
