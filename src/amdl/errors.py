"""统一的错误模型：每个错误都有 错误码 + 一句人话 + 下一步该怎么做。

前端只认 code / message / hint，不再去猜英文异常文本。
"""
from __future__ import annotations

import errno
import logging
import socket
import urllib.error
from dataclasses import dataclass

log = logging.getLogger("honeycrisp")

# code: (HTTP 状态, 默认提示, 是否值得自动重试, 是否让整个任务停下)
_CODES: dict[str, tuple[int, str, bool, bool]] = {
    "COOKIES_MISSING": (400, "在设置里导入 cookies.txt（浏览器登录 music.apple.com 后导出）", False, True),
    "COOKIES_INVALID": (400, "重新导出 cookies.txt：需要 Netscape 格式，且包含 media-user-token", False, True),
    "COOKIES_EXPIRED": (401, "cookies 已过期，请在浏览器重新登录 music.apple.com 后再导出一次", False, True),
    "NO_SUBSCRIPTION": (402, "这个账号没有有效的 Apple Music 订阅", False, True),
    "WRAPPER_OFFLINE": (503, "启动 WSL2 / Docker 里的 wrapper，或在设置里把引擎改回「自动」", False, True),
    "FFMPEG_MISSING": (500, "把 ffmpeg.exe 放到 Honeycrisp.exe 旁边", False, True),
    "GHoneycrisp_MISSING": (500, "安装 gamdl，或部署 wrapper 使用 FairPlay 引擎", False, True),
    "NOT_FOUND": (404, "这首歌在你账户所在的地区不可用，或已下架", False, False),
    "NO_STREAM": (404, "这首歌只能试听或没有可下载的音频流", False, False),
    "DECRYPT_FAILED": (502, "检查 wrapper 是否已登录、账户地区是否和歌曲地区一致", True, False),
    "NETWORK": (502, "检查网络或代理，稍后重试", True, False),
    "DISK_FULL": (507, "下载目录所在磁盘空间不足，清理一下或换个目录", False, True),
    "PERMISSION": (403, "没有写入权限，请换一个下载目录", False, True),
    "PATH_INVALID": (400, "检查路径是否存在、是否拼写正确", False, False),
    "INVALID_LINK": (400, "请粘贴 music.apple.com 的专辑、歌曲、歌单或艺人链接", False, False),
    "INVALID_CONFIG": (422, "", False, False),
    "NOTHING_TO_DOWNLOAD": (400, "", False, False),
    "TASK_NOT_FOUND": (404, "", False, False),
    "TASK_BUSY": (409, "等它下载完或先取消", False, False),
    "CANCELLED": (499, "", False, True),
    "FILE_EXISTS": (200, "在设置里打开「覆盖已存在的文件」可以重新下载", False, False),
    "INTERNAL": (500, "查看日志（%USERPROFILE%\\.honeycrisp\\logs）或到 GitHub 反馈", False, False),
}


@dataclass
class AppError(Exception):
    code: str
    message: str
    hint: str = ""

    def __post_init__(self) -> None:
        super().__init__(self.message)
        if not self.hint:
            self.hint = _CODES.get(self.code, (500, "", False, False))[1]

    @property
    def status(self) -> int:
        return _CODES.get(self.code, (500,))[0]

    @property
    def retryable(self) -> bool:
        return _CODES.get(self.code, (0, "", False, False))[2]

    @property
    def fatal(self) -> bool:
        """出现这个错误时，后面的曲目也注定失败，整个任务停下。"""
        return _CODES.get(self.code, (0, "", False, False))[3]

    def to_dict(self) -> dict:
        return {"code": self.code, "message": self.message, "hint": self.hint}


def classify(exc: BaseException) -> AppError:
    """把任何异常翻译成 AppError。"""
    if isinstance(exc, AppError):
        return exc
    from amdl.apple.api import AppleApiError
    from amdl.engine.wrapper import WrapperError

    if isinstance(exc, WrapperError):
        msg = str(exc)
        if "连不上" in msg:
            return AppError("WRAPPER_OFFLINE", msg)
        return AppError("DECRYPT_FAILED", msg)
    if isinstance(exc, AppleApiError):
        if exc.status in (401, 403):
            return AppError("COOKIES_EXPIRED", "Apple 拒绝了请求（cookies 过期或无效）")
        if exc.status == 404:
            return AppError("NOT_FOUND", str(exc))
        if exc.status == 0 or exc.status >= 500 or exc.status == 429:
            return AppError("NETWORK", str(exc))
        return AppError("INTERNAL", str(exc))
    if isinstance(exc, (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError)):
        return AppError("NETWORK", f"网络错误：{exc}")
    if isinstance(exc, OSError):
        if exc.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", -1)) or getattr(exc, "winerror", 0) == 112:
            return AppError("DISK_FULL", "磁盘空间不足")
        if exc.errno in (errno.EACCES, errno.EPERM) or getattr(exc, "winerror", 0) == 5:
            return AppError("PERMISSION", f"没有写入权限：{getattr(exc, 'filename', '') or exc}")
        if exc.errno == errno.ENOENT:
            return AppError("PATH_INVALID", f"路径不存在：{getattr(exc, 'filename', '') or exc}")
        return AppError("INTERNAL", str(exc))
    text = str(exc)
    if "ffmpeg" in text.lower():
        return AppError("INTERNAL", text, "FFmpeg 处理失败，可能是文件损坏；重试一次，仍失败请反馈")
    log.exception("未分类的异常", exc_info=exc)
    return AppError("INTERNAL", text or exc.__class__.__name__)
