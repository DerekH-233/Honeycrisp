"""FairPlay 解密服务（wrapper）客户端。

wrapper（https://github.com/WorldObservationLog/wrapper）在 Linux / WSL2 / Docker 里
运行 Apple 安卓版的原生库，对外开两个 TCP 端口：

解密端口（默认 10020），一首歌一个连接：
    切换密钥：  [u8 len][adamId] [u8 len][keyUri]
    每个样本：  [u32 LE 长度][密文]   → 读回同样长度的明文
    换下一个密钥前：先发 4 个 0（长度 0 = 结束当前密钥上下文），再发新的 adamId/keyUri
    全部结束：  发 5 个 0
    prefetch key（P000000000）对应的 adamId 是 "0"。

m3u8 端口（默认 20020）：
    [u8 len][adamId] → 一行 enhancedHls 地址（\\n 结尾），拿不到时为空行
"""
from __future__ import annotations

import socket
import struct
from dataclasses import dataclass


class WrapperError(Exception):
    pass


@dataclass
class WrapperConfig:
    host: str = "127.0.0.1"
    decrypt_port: int = 10020
    m3u8_port: int = 20020
    timeout: float = 30.0

    @staticmethod
    def from_config(cfg: dict) -> "WrapperConfig":
        return WrapperConfig(
            host=str(cfg.get("wrapper_host") or "127.0.0.1"),
            decrypt_port=int(cfg.get("wrapper_decrypt_port") or 10020),
            m3u8_port=int(cfg.get("wrapper_m3u8_port") or 20020),
        )


def _port_open(host: str, port: int, timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe(cfg: WrapperConfig) -> dict:
    """检查两个端口是否在线（只建立 TCP 连接，不发数据）。"""
    return {
        "host": cfg.host,
        "decrypt_port": cfg.decrypt_port,
        "m3u8_port": cfg.m3u8_port,
        "decrypt": _port_open(cfg.host, cfg.decrypt_port),
        "m3u8": _port_open(cfg.host, cfg.m3u8_port),
    }


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(min(n - len(buf), 1 << 20))
        if not chunk:
            raise WrapperError("解密服务断开了连接（wrapper 可能崩溃或账号未登录）")
        buf.extend(chunk)
    return bytes(buf)


def get_m3u8(cfg: WrapperConfig, adam_id: str) -> str:
    """从设备拿 enhancedHls 地址；拿不到返回空串。"""
    try:
        with socket.create_connection((cfg.host, cfg.m3u8_port), timeout=cfg.timeout) as s:
            raw = adam_id.encode()
            s.sendall(bytes([len(raw)]) + raw)
            data = bytearray()
            while not data.endswith(b"\n"):
                chunk = s.recv(4096)
                if not chunk:
                    break
                data.extend(chunk)
            url = data.decode("utf-8", "replace").strip()
            return url if url.startswith("http") else ""
    except OSError:
        return ""


class DecryptSession:
    """一首歌的解密连接。用法：

        with DecryptSession(cfg) as d:
            plain = d.decrypt(sample, key_uri, adam_id)
    """

    def __init__(self, cfg: WrapperConfig):
        self.cfg = cfg
        self.sock: socket.socket | None = None
        self._key: tuple[str, str] | None = None

    def __enter__(self) -> "DecryptSession":
        try:
            self.sock = socket.create_connection((self.cfg.host, self.cfg.decrypt_port), timeout=self.cfg.timeout)
        except OSError as e:
            raise WrapperError(
                f"连不上解密服务 {self.cfg.host}:{self.cfg.decrypt_port}（{e}）。"
                "请确认 wrapper 已在 WSL2 / Docker 中启动并已登录。"
            ) from None
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return self

    def __exit__(self, *exc) -> None:
        if self.sock is not None:
            try:
                self.sock.sendall(b"\x00\x00\x00\x00\x00")
            except OSError:
                pass
            self.sock.close()
            self.sock = None

    def _switch_key(self, key_uri: str, adam_id: str) -> None:
        assert self.sock is not None
        if self._key is not None:
            self.sock.sendall(b"\x00\x00\x00\x00")
        aid = adam_id.encode()
        uri = key_uri.encode()
        if len(aid) > 255 or len(uri) > 255:
            raise WrapperError("adamId / keyUri 太长")
        self.sock.sendall(bytes([len(aid)]) + aid + bytes([len(uri)]) + uri)
        self._key = (key_uri, adam_id)

    def decrypt(self, sample: bytes | bytearray | memoryview, key_uri: str, adam_id: str) -> bytes:
        if self.sock is None:
            raise WrapperError("解密连接未打开")
        if self._key != (key_uri, adam_id):
            self._switch_key(key_uri, adam_id)
        n = len(sample)
        if n == 0:
            return b""
        try:
            self.sock.sendall(struct.pack("<I", n))
            self.sock.sendall(sample)
            return _recv_exact(self.sock, n)
        except socket.timeout:
            raise WrapperError("解密服务超时没有响应") from None
        except OSError as e:
            raise WrapperError(f"解密时连接出错：{e}") from None
