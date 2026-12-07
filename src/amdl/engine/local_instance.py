"""本机的解密服务（QEMU 版）：Honeycrisp 负责下载、启动、登录、退出时关掉。

支持两种官方启动器：
- wrapper-lite-qemu.exe（WorldObservationLog/wrapper 的 lite 分支）：一个包里自带 QEMU、内核和虚拟机系统，
  单账号，默认端口 12340。登录时在虚拟机控制台里输入验证码 —— Honeycrisp 把你填的验证码写进它的控制台。
- wrapper-manager-qemu.exe（WorldObservationLog/wrapper-manager）：多账号，HTTP /login，端口 8080。

Windows 上用 WHPX 加速，没有时自动退回纯软件模拟（能用但慢）。
"""
from __future__ import annotations

import base64
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile
from collections import deque
from pathlib import Path

from amdl.appdirs import DATA_DIR as APP_DATA
from amdl.engine.wrapper_http import WrapperHttp

log = logging.getLogger("honeycrisp")
DATA_DIR = APP_DATA / "wrapper-data"
VM_LOG = APP_DATA / "logs" / "wrapper-vm.log"   # 虚拟机的全部输出
DEFAULT_INSTALL_DIR = APP_DATA / "wrapper-lite"
# wrapper 项目已从 WorldObservationLog 转到 SyngUp 名下；旧地址在 nightly.link 上是 404，留着当备用
LITE_ZIP_URLS = [
    "https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite/wrapper-lite-qemu-windows-x86_64.zip",
    "https://nightly.link/WorldObservationLog/wrapper/workflows/build-lite/lite/wrapper-lite-qemu-windows-x86_64.zip",
]
LITE_ZIP_URL = LITE_ZIP_URLS[0]
# 官方下载页（nightly.link 转发 GitHub Actions 的构建产物）：自动下载失败时让用户在浏览器里手动下载
LITE_PAGE_URL = "https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite"
LITE_ZIP_NAME = "wrapper-lite-qemu-windows-x86_64.zip"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
LITE_GUEST_PORT = "12340"


def app_dir() -> Path:
    """Honeycrisp.exe 所在文件夹（打包版），源码运行时是项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


def find_launcher(configured: str = "") -> str:
    """优先用设置里填的；否则自动找：随 Honeycrisp 打包的 wrapper\、旁边的 wrapper-manager\、一键安装的位置。"""
    if configured and Path(configured).is_file():
        return configured
    base = app_dir()
    for d in (base / "wrapper", base.parent / "wrapper-manager", base.parent / "wrapper", DEFAULT_INSTALL_DIR):
        for name in ("wrapper-lite-qemu.exe", "wrapper-manager-qemu.exe"):
            if (d / name).is_file():
                return str(d / name)
    return configured


def pe_imports(path: Path) -> list[str]:
    """读出 Windows 程序 / DLL 依赖的 DLL 名字（只解析导入表，不运行它）。"""
    import struct
    try:
        data = path.read_bytes()
        pe = struct.unpack_from("<I", data, 0x3C)[0]
        if data[pe:pe + 4] != b"PE\0\0":
            return []
        nsec = struct.unpack_from("<H", data, pe + 6)[0]
        opt_size = struct.unpack_from("<H", data, pe + 20)[0]
        opt = pe + 24
        magic = struct.unpack_from("<H", data, opt)[0]
        dd = opt + (112 if magic == 0x20B else 96)
        imp_rva = struct.unpack_from("<I", data, dd + 8)[0]
        secs = []
        for i in range(nsec):
            o = opt + opt_size + i * 40
            vsize, va, rsize, raw = struct.unpack_from("<IIII", data, o + 8)
            secs.append((va, max(vsize, rsize), raw))

        def off(rva: int) -> int:
            for va, size, raw in secs:
                if va <= rva < va + size:
                    return rva - va + raw
            raise ValueError(rva)

        names, o = [], off(imp_rva)
        while True:
            name_rva = struct.unpack_from("<I", data, o + 12)[0]
            if name_rva == 0:
                break
            n = off(name_rva)
            names.append(data[n:data.index(b"\0", n)].decode("ascii", "replace"))
            o += 20
        return names
    except Exception:
        return []


# 官方 Windows 包里的 QEMU 依赖 OpenSSL 3（libspice / libu2f 用），但包里只带了 OpenSSL 4 的 libcrypto-4-x64.dll，
# 于是 QEMU 一启动就报 0xC0000135（找不到 DLL）。Python 自带同一套 OpenSSL 3，拿来补上。
_OPENSSL_NEEDED = {"libcrypto-3-x64.dll": ("libcrypto-3-x64.dll", "libcrypto-3.dll"),
                   "libssl-3-x64.dll": ("libssl-3-x64.dll", "libssl-3.dll")}


def _openssl_sources() -> list[Path]:
    dirs = [Path(sys.executable).resolve().parent, Path(sys.executable).resolve().parent / "_internal",
            Path(sys.base_prefix) / "DLLs", Path(sys.prefix) / "DLLs"]
    if getattr(sys, "_MEIPASS", None):
        dirs.insert(0, Path(sys._MEIPASS))  # type: ignore[attr-defined]
    for env in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            dirs += [Path(base) / "Git" / "mingw64" / "bin", Path(base) / "Programs" / "Git" / "mingw64" / "bin"]
    return [d for d in dirs if d.is_dir()]


def repair_qemu(bin_dir: Path, sources: list[Path] | None = None) -> list[str]:
    """补上官方包缺的 OpenSSL 3 DLL。返回补了哪些；找不到来源时返回空列表（之后报错里会写明缺哪个）。"""
    fixed: list[str] = []
    if not bin_dir.is_dir():
        return fixed
    srcs = _openssl_sources() if sources is None else sources
    for target, candidates in _OPENSSL_NEEDED.items():
        if (bin_dir / target).exists():
            continue
        for d in srcs:
            src = next((d / c for c in candidates if (d / c).is_file()), None)
            if src is None:
                continue
            shutil.copy2(src, bin_dir / target)
            # Python 版的 libssl-3.dll 依赖名叫 libcrypto-3.dll，同名再放一份
            if src.name != target and not (bin_dir / src.name).exists():
                shutil.copy2(src, bin_dir / src.name)
            # Python 的 OpenSSL 是 MSVC 编译的，要 VCRUNTIME140.dll；系统里没装 VC++ 运行库时一起带上
            for rt in ("VCRUNTIME140.dll",):
                if not (bin_dir / rt).exists():
                    rt_src = next((x / rt for x in (src.parent, src.parent.parent) if (x / rt).is_file()), None)
                    if rt_src is not None:
                        shutil.copy2(rt_src, bin_dir / rt)
            fixed.append(f"{target}（来自 {src}）")
            break
    return fixed


# 官方包里的 SDL2.dll 其实是 sdl2-compat：运行时还要加载 SDL3.dll，包里却没有，
# 于是一启动就弹「Failed loading SDL3 library」然后退出。从 SDL 官方 GitHub Release 下一个补上。
SDL_FALLBACK_VERSION = "3.4.18"


def needs_sdl3(bin_dir: Path) -> bool:
    sdl2 = bin_dir / "SDL2.dll"
    if not sdl2.is_file() or (bin_dir / "SDL3.dll").is_file():
        return False
    try:
        return b"sdl2-compat" in sdl2.read_bytes()
    except OSError:
        return False


def fetch_sdl3(bin_dir: Path, timeout: float = 60) -> str:
    """下载官方 SDL3 Windows x64 包，只取 SDL3.dll 放进 bin_dir。返回版本号；失败抛异常。"""
    import io
    import json
    import re
    import zipfile as zf
    headers = {"User-Agent": "Honeycrisp", "Accept": "application/vnd.github+json"}
    url, version = "", SDL_FALLBACK_VERSION
    try:
        req = urllib.request.Request("https://api.github.com/repos/libsdl-org/SDL/releases/latest", headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            rel = json.load(r)
        for a in rel.get("assets", []):
            if re.fullmatch(r"SDL3-[\d.]+-win32-x64\.zip", a.get("name", "")):
                url, version = a["browser_download_url"], a["name"][5:-14]
                break
    except Exception as e:  # API 限流等：用固定版本的地址
        log.warning("查询 SDL 最新版本失败：%s", e)
    if not url:
        url = (f"https://github.com/libsdl-org/SDL/releases/download/release-{version}/"
               f"SDL3-{version}-win32-x64.zip")
    log.info("下载 SDL3：%s", url)
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Honeycrisp"}), timeout=timeout) as r:
        data = r.read()
    with zf.ZipFile(io.BytesIO(data)) as z:
        name = next(n for n in z.namelist() if n.rsplit("/", 1)[-1].lower() == "sdl3.dll")
        tmp = bin_dir / "SDL3.dll.part"
        tmp.write_bytes(z.read(name))
        tmp.replace(bin_dir / "SDL3.dll")
    return version


def missing_dlls(exe: Path) -> list[str]:
    """顺着导入表找出 exe 依赖、但文件夹里和系统里都没有的 DLL。"""
    folder = exe.parent
    have = {f.name.lower(): f for f in folder.iterdir() if f.suffix.lower() == ".dll"}
    sysdir = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    seen, queue, missing = set(), [exe], []
    while queue:
        f = queue.pop()
        if f.name.lower() in seen:
            continue
        seen.add(f.name.lower())
        for dep in pe_imports(f):
            low = dep.lower()
            if low in have:
                queue.append(have[low])
            elif low.startswith(("api-ms-", "ext-ms-")) or (sysdir / dep).exists() or sys.platform != "win32":
                continue
            elif dep not in missing:
                missing.append(dep)
    return missing


def flavor_of(launcher: str) -> str:
    return "lite" if "wrapper-lite" in Path(launcher or "").name.lower() else "manager"


def default_port(launcher: str) -> int:
    return 12340 if flavor_of(launcher) == "lite" else 8080


class LoginError(Exception):
    pass


class LocalInstance:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.launcher = ""
        self.port = 8080
        self.state = "stopped"          # stopped | starting | ready | failed | installing | logging_in
        self.error = ""
        self._since = 0.0               # 进入 starting / logging_in 的时间，界面用来显示“已等待 N 秒”
        self.output: deque[str] = deque(maxlen=300)
        self._lock = threading.Lock()
        self._login: subprocess.Popen | None = None
        self._buf = ""
        self._rc: int | None = None
        self._login_cfg: tuple = ()

    @property
    def flavor(self) -> str:
        return flavor_of(self.launcher)

    def status(self) -> dict:
        running = self.proc is not None and self.proc.poll() is None
        if self.state in ("starting", "ready") and not running and self.proc is not None:
            self.state, self.error = "failed", self.error or "解密服务已退出"
        busy = self.state in ("starting", "logging_in", "installing")
        return {"state": self.state, "running": running, "port": self.port, "error": self.error,
                "elapsed": int(time.time() - self._since) if busy and self._since else 0,
                "flavor": self.flavor, "pid": self.proc.pid if running and self.proc else None,
                "output": list(self.output)[-40:]}

    # ── 安装 ──
    @staticmethod
    def _download(zpath: Path) -> None:
        """从官方地址下载；nightly.link 偶尔返回 500，每个地址重试 3 次（404 直接换下一个）。"""
        last: Exception | None = None
        for url in [LITE_ZIP_URL] + [u for u in LITE_ZIP_URLS if u != LITE_ZIP_URL]:
            for attempt in range(3):
                log.info("下载解密服务（第 %d 次）：%s", attempt + 1, url)
                try:
                    req = urllib.request.Request(url, headers={"User-Agent": "Honeycrisp"})
                    with urllib.request.urlopen(req, timeout=60) as r, open(zpath, "wb") as f:
                        shutil.copyfileobj(r, f, 1024 * 1024)
                    if zpath.stat().st_size < 1024 * 1024:
                        raise OSError("下载的文件太小，可能是官方构建已过期")
                    return
                except Exception as e:
                    log.warning("下载失败：%s（%s）", url, e)
                    last = e
                    if getattr(e, "code", None) == 404:
                        break
                    time.sleep((3, 8, 0)[attempt])
        raise LoginError(f"官方构建下载不到（{last}）")

    def install(self, target: str | Path | None = None, source: str | Path | None = None) -> dict:
        """安装官方 wrapper-lite Windows 包，账号数据（qemu/data.img）保留。返回 {launcher, dir}。

        source 为空：自动下载。source 是下载好的 zip：从它解压（不删原文件）。
        source 是解压好的 wrapper-lite-qemu.exe：检查文件齐全后直接用，不复制。
        """
        if source:
            src = Path(source)
            if not src.is_file():
                raise LoginError(f"找不到文件：{src}")
            if src.suffix.lower() == ".exe":
                if src.name.lower() != "wrapper-lite-qemu.exe":
                    raise LoginError("请选择 wrapper-lite-qemu.exe，或者下载好的 zip 压缩包")
                if not (src.parent / "qemu" / "bin" / "qemu-system-x86_64.exe").is_file():
                    raise LoginError("wrapper-lite-qemu.exe 旁边缺少 qemu 文件夹：请选整个压缩包，或先完整解压")
                self.state, self.error = "stopped", ""
                log.info("使用已下载的解密服务：%s", src)
                return {"launcher": str(src), "dir": str(src.parent)}
            if src.suffix.lower() != ".zip":
                raise LoginError("请选择下载好的 zip 压缩包或 wrapper-lite-qemu.exe")
        dest = Path(target) if target else DEFAULT_INSTALL_DIR
        self.state, self.error = "installing", ""
        self._since = time.time()
        dest.mkdir(parents=True, exist_ok=True)
        zpath = Path(source) if source else dest / LITE_ZIP_NAME
        try:
            if not source:
                self._download(zpath)
            data_img = dest / "qemu" / "data.img"
            backup = None
            if data_img.exists():
                backup = dest / "data.img.keep"
                shutil.copy2(data_img, backup)
            with zipfile.ZipFile(zpath) as z:
                z.extractall(dest)
            exe = next(dest.rglob("wrapper-lite-qemu.exe"), None)
            if exe is None:
                raise LoginError("压缩包里没有 wrapper-lite-qemu.exe")
            if exe.parent != dest:          # 多套了一层文件夹
                for child in exe.parent.iterdir():
                    target_child = dest / child.name
                    if target_child.exists():
                        shutil.rmtree(target_child) if target_child.is_dir() else target_child.unlink()
                    shutil.move(str(child), str(target_child))
                try:
                    exe.parent.rmdir()          # 搬空的那一层
                except OSError:
                    pass
                exe = dest / "wrapper-lite-qemu.exe"
            if backup is not None:
                shutil.move(str(backup), str(data_img))
            repair_qemu(dest / "qemu" / "bin")
            if needs_sdl3(dest / "qemu" / "bin"):
                try:
                    fetch_sdl3(dest / "qemu" / "bin")
                except Exception as e:   # 启动时还会再试
                    log.warning("下载 SDL3 失败：%s", e)
        except Exception as e:
            self.state, self.error = "failed", f"安装失败：{e}"
            log.warning(self.error)
            raise LoginError(self.error) from None
        finally:
            if not source:
                try:
                    zpath.unlink()
                except OSError:
                    pass
        self.state = "stopped"
        log.info("解密服务已安装到 %s", dest)
        return {"launcher": str(exe), "dir": str(dest)}

    # ── 启动 / 停止 ──
    def _args(self, exe: Path, port: int, memory_mb: int, smp: int, extra: list[str] | None = None) -> list[str]:
        """wrapper-manager-qemu.exe 的命令行（wrapper-lite 不走启动器，见 _spawn_lite）。"""
        args = [str(exe), "--host-port", str(port), "--memory", str(memory_mb), "--smp", str(smp),
                "--guest-port", "8080", "--data-dir", str(DATA_DIR)]
        return args + (extra or [])

    @staticmethod
    def _port_for(launcher: str, port: int) -> int:
        # 旧版设置里存的 8080 是给 wrapper-manager 的；wrapper-lite 一律用它自己的 12340
        if flavor_of(launcher) == "lite" and (not port or port == 8080):
            return 12340
        return port or default_port(launcher)

    def start(self, launcher: str, port: int = 0, memory_mb: int = 1024, smp: int = 2,
              wait: float = 600) -> dict:
        with self._lock:
            self.launcher = launcher
            port = self._port_for(launcher, port)
            if self.proc is not None and self.proc.poll() is None:
                return self.status()
            if WrapperHttp(f"127.0.0.1:{port}").probe()["online"]:
                self.port, self.state, self.error = port, "ready", ""
                return self.status()
            exe = Path(launcher)
            if not exe.is_file():
                self.state, self.error = "failed", f"找不到解密服务：{launcher}"
                return self.status()
            self.port, self.error, self.state = port, "", "starting"
            self._since = time.time()
            self._note(f"── 启动解密服务（端口 {port}）──")
            try:
                if flavor_of(launcher) == "lite":
                    self.proc = self._spawn_lite(exe, port, memory_mb, smp, None)
                else:
                    DATA_DIR.mkdir(parents=True, exist_ok=True)
                    args = self._args(exe, port, memory_mb, smp)
                    log.info("启动解密服务：%s", " ".join(args))
                    self.proc = subprocess.Popen(args, cwd=str(exe.parent), stdin=subprocess.DEVNULL,
                                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                                 creationflags=NO_WINDOW, start_new_session=(sys.platform != "win32"))
                    threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
            except (OSError, LoginError) as e:
                self.state, self.error = "failed", f"启动失败：{e}"
                return self.status()
        return self._wait_ready(port, wait)

    def _wait_ready(self, port: int, wait: float) -> dict:
        client = WrapperHttp(f"127.0.0.1:{port}")
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.proc is None or self.proc.poll() is not None:
                self.state = "failed"
                self.error = "解密服务启动后退出了：" + self._explain()
                log.warning(self.error)
                return self.status()
            if client.probe()["online"]:
                self.state = "ready"
                log.info("解密服务就绪（端口 %s）", port)
                return self.status()
            time.sleep(2)
        self.state, self.error = "failed", f"等了 {int(wait)} 秒还没就绪：" + self._explain()
        return self.status()

    # ── 输出 ──
    def _note(self, line: str) -> None:
        self.output.append(line)
        try:
            VM_LOG.parent.mkdir(parents=True, exist_ok=True)
            with open(VM_LOG, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {line}\n")
        except OSError:
            pass

    def _reader(self, p: subprocess.Popen) -> None:
        """把虚拟机的串口 / QEMU 的报错原样收下来：验证码提示 "2FA code: " 不带换行，所以按块读。"""
        if p.stdout is None:
            return
        pending = ""
        while True:
            chunk = p.stdout.read1(4096) if hasattr(p.stdout, "read1") else p.stdout.read(1)
            if not chunk:
                break
            text = chunk.decode("utf-8", "replace").replace("\r", "")
            self._buf += text
            pending += text
            *lines, pending = pending.split("\n")
            for line in lines:
                if line.strip():
                    self._note(line.rstrip())
            if pending.rstrip().endswith("2FA code:"):
                self._note(pending.rstrip())
                pending = ""
        if pending.strip():
            self._note(pending.rstrip())
        try:
            rc = p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            rc = None
        if rc:
            self._rc = rc
        hint = "（缺少 DLL）" if rc in (3221225781, -1073741515) else ""
        self._note(f"── 进程结束，退出码 {rc}{hint} ──")

    def _explain(self) -> str:
        """把 QEMU / wrapper 的英文报错翻成能照着做的中文。"""
        buf = self._buf.lower()
        rcs = {self._rc, self.proc.returncode if self.proc else None, self._login.returncode if self._login else None}
        if rcs & {3221225781, -1073741515}:
            exe = Path(self.launcher)
            qemu = self._assets(exe) / "bin" / "qemu-system-x86_64.exe"
            miss = missing_dlls(qemu) if qemu.exists() else []
            return ("虚拟机程序缺少文件，没法启动" + (f"：{'、'.join(miss)}" if miss else "") +
                    "。这是官方 Windows 包的问题；请把这条信息发给 Honeycrisp 开发者")
        if "lock" in buf and ("data.img" in buf or "failed to get" in buf):
            return ("账号数据 data.img 被另一个解密服务占着。请关掉手动打开过的 wrapper-lite-qemu 黑色窗口"
                    "（或在任务管理器里结束 qemu-system-x86_64），再试一次")
        if "host forwarding" in buf or "could not set up host" in buf:
            return f"端口 {self.port} 被别的程序占用了。关掉其他解密服务后再试"
        if "could not open" in buf and ("vmlinuz" in buf or "initramfs" in buf or "data.img" in buf):
            return "解密服务的文件不完整，请重新安装解密服务"
        if "login failed" in buf or "auth error" in buf or "aborting login" in buf:
            return "Apple 拒绝了这次登录：账号、密码或验证码不对，或者这个 Apple ID 没有 Apple Music 订阅"
        if "timeout" in buf and "2fa" in buf:
            return "等验证码超时了，请重新登录"
        tail = [l for l in list(self.output)[-6:] if l.strip()]
        return " | ".join(tail) if tail else "没有任何输出"

    # ── wrapper-lite：直接运行它自带的 QEMU（和官方启动器同样的参数），输出、验证码都走我们的管道 ──
    @staticmethod
    def _assets(exe: Path) -> Path:
        return exe.parent / "qemu"

    def _qemu_cmd(self, assets: Path, port: int, mem: int, smp: int, accel: str, args_file: Path | None) -> list[str]:
        qemu = assets / "bin" / ("qemu-system-x86_64.exe" if sys.platform == "win32" else "qemu-system-x86_64")
        append = "console=ttyS0 quiet net.ifnames=0 biosdevname=0"
        if args_file is not None:
            append += " lite_args_b64=" + base64.b64encode(args_file.read_bytes()).decode()
        cmd = [str(qemu)]
        if (assets / "bin").is_dir():
            cmd += ["-L", str(assets / "bin")]
        if accel == "whpx":
            cmd += ["-accel", "whpx,kernel-irqchip=off", "-cpu", "qemu64-v1"]
        elif accel == "kvm":
            cmd += ["-accel", "kvm", "-cpu", "host"]
        else:
            cmd += ["-accel", "tcg", "-cpu", "max"]
        # 不带参数文件时，虚拟机里的 lite 默认监听 8080；带参数文件时由文件指定 12340
        guest_port = LITE_GUEST_PORT if args_file is not None else "8080"
        cmd += ["-m", str(mem), "-smp", str(smp),
                "-kernel", str(assets / "vmlinuz-lite-qemu"), "-initrd", str(assets / "lite-initramfs.cpio.gz"),
                "-append", append, "-display", "none", "-serial", "stdio", "-no-reboot",
                "-nic", f"user,model=e1000,hostfwd=tcp:127.0.0.1:{port}-:{guest_port}",
                "-drive", f"file={assets / 'data.img'},format=raw,if=virtio"]
        if args_file is not None:
            cmd += ["-fw_cfg", f"name=lite_args,file={args_file}"]
        return cmd

    def _kill_stale(self, exe: Path) -> None:
        """结束同一个文件夹里残留的 QEMU / 启动器（比如手动双击过 wrapper-lite-qemu.exe），否则 data.img 被锁住。"""
        if sys.platform != "win32":
            return
        folder = str(exe.parent).replace("'", "''")
        ps = ("Get-Process -Name qemu-system-x86_64,wrapper-lite-qemu -ErrorAction SilentlyContinue | "
              f"Where-Object {{ $_.Path -and $_.Path.StartsWith('{folder}', 'OrdinalIgnoreCase') }} | "
              "ForEach-Object { $_.Id; Stop-Process -Id $_.Id -Force }")
        try:
            r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                               timeout=20, creationflags=NO_WINDOW)
            killed = [x for x in (r.stdout or "").split() if x.strip().isdigit()]
            if killed:
                self._note(f"结束了 {len(killed)} 个残留的解密服务进程")
                time.sleep(1)
        except (OSError, subprocess.SubprocessError):
            pass

    def _spawn_lite(self, exe: Path, port: int, mem: int, smp: int, args_file: Path | None) -> subprocess.Popen:
        assets = self._assets(exe)
        for need in ("vmlinuz-lite-qemu", "lite-initramfs.cpio.gz", "data.img"):
            if not (assets / need).is_file():
                raise LoginError(f"解密服务缺少文件 qemu\\{need}，请重新安装解密服务")
        self._kill_stale(exe)
        self._buf = ""
        self._rc = None
        fixed = repair_qemu(assets / "bin")
        if fixed:
            self._note("[Honeycrisp] 补上了官方包缺的文件：" + "、".join(fixed))
        if needs_sdl3(assets / "bin"):
            self._note("[Honeycrisp] 官方包缺 SDL3.dll，正在从 SDL 官方 GitHub 下载…")
            try:
                self._note(f"[Honeycrisp] 已补上 SDL3.dll（SDL {fetch_sdl3(assets / 'bin')}）")
            except Exception as e:
                raise LoginError(f"官方包缺 SDL3.dll，自动下载失败（{e}）。请检查能否打开 github.com") from None
        if sys.platform == "win32":
            accels = ["whpx", "tcg"]
        else:
            accels = (["kvm"] if os.access("/dev/kvm", os.R_OK | os.W_OK) else []) + ["tcg"]
        p: subprocess.Popen | None = None
        for i, accel in enumerate(accels):
            cmd = self._qemu_cmd(assets, port, mem, smp, accel, args_file)
            self._note(f"[Honeycrisp] 启动虚拟机（{'硬件加速 ' + accel.upper() if accel != 'tcg' else '软件模拟，会慢一些'}）")
            log.info("启动 QEMU：%s", " ".join(c if "lite_args_b64" not in c else "<args>" for c in cmd))
            p = subprocess.Popen(cmd, cwd=str(assets), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, creationflags=NO_WINDOW,
                                 start_new_session=(sys.platform != "win32"))
            threading.Thread(target=self._reader, args=(p,), daemon=True).start()
            if i == len(accels) - 1:
                break
            # 硬件加速不可用时 QEMU 会在几秒内退出：那就换软件模拟
            deadline = time.time() + 20
            while time.time() < deadline and p.poll() is None and "[init]" not in self._buf:
                time.sleep(0.3)
            if p.poll() is None or p.returncode == 0:
                break
            self._rc = p.returncode
            if p.returncode in (3221225781, -1073741515):   # 0xC0000135：缺 DLL，换软件模拟也一样
                break
            self._note(f"[Honeycrisp] {accel.upper()} 硬件加速用不了（退出码 {p.returncode}），改用软件模拟")
        assert p is not None
        return p

    @staticmethod
    def _kill(p: subprocess.Popen | None) -> None:
        if p is None or p.poll() is not None:
            return
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
        else:
            p.terminate()
        try:
            p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()

    def stop(self) -> None:
        with self._lock:
            p, self.proc = self.proc, None
            self.state = "stopped"
        self._kill(p)
        self._kill(self._login)
        self._login = None
        self._drop_args()

    # ── 登录（wrapper-lite）：账号通过参数文件交给虚拟机，验证码写进虚拟机的串口 ──
    def _drop_args(self) -> None:
        f = DATA_DIR / ".login-args"
        try:
            f.unlink()
        except OSError:
            pass

    def lite_login(self, launcher: str, username: str, password: str, port: int = 0,
                   memory_mb: int = 1024, smp: int = 2, wait: float = 900) -> dict:
        """返回 {"need_code": True} 或 {"done": True}。密码只写进一个临时参数文件交给本机虚拟机，虚拟机启动后就删掉。"""
        self.stop()
        exe = Path(launcher)
        if not exe.is_file():
            raise LoginError(f"找不到解密服务：{launcher}")
        self.launcher = launcher
        port = self._port_for(launcher, port)
        self.port = port
        self._login_cfg = (launcher, port, memory_mb, smp)
        self.state, self.error = "logging_in", ""
        self._since = time.time()
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        args_file = DATA_DIR / ".login-args"
        args_file.write_text("\n".join(["--login", f"{username}:{password}", "--base-dir", "/data",
                                        "--host", "0.0.0.0", "--port", LITE_GUEST_PORT]) + "\n", encoding="utf-8")
        self._note(f"── 登录 {username} ──")
        try:
            self._login = self._spawn_lite(exe, port, memory_mb, smp, args_file)
        finally:
            # QEMU 启动时已经把参数读进内存了
            time.sleep(2)
            self._drop_args()
        deadline = time.time() + wait
        while time.time() < deadline:
            low = self._buf.lower()
            if "2fa code:" in low:
                return {"need_code": True}
            if "enter your 2fa code into" in low:
                raise LoginError("这个版本的解密服务要求把验证码写进文件，Honeycrisp 暂不支持；请把日志发给开发者")
            if self._login.poll() is not None:
                return self._finish_login()
            time.sleep(0.5)
        self._kill(self._login)
        self.state = "failed"
        raise LoginError("登录超时：等了 15 分钟虚拟机还没让输入验证码。" + self._explain())

    def lite_code(self, code: str, wait: float = 600) -> dict:
        p = self._login
        if p is None or p.poll() is not None or p.stdin is None:
            raise LoginError("登录会话已经结束了，请重新点「登录」")
        self._note("[Honeycrisp] 已提交验证码")
        p.stdin.write((code.strip() + "\n").encode())
        p.stdin.flush()
        deadline = time.time() + wait
        while time.time() < deadline and p.poll() is None:
            time.sleep(0.5)
        if p.poll() is None:
            self._kill(p)
            raise LoginError("提交验证码后一直没有结束：" + self._explain())
        return self._finish_login()

    def _finish_login(self) -> dict:
        self._login = None
        buf = self._buf.lower()
        ok = "login complete" in buf or "login successful" in buf
        if not ok:
            self.state = "failed"
            self.error = "登录没有成功：" + self._explain()
            raise LoginError(self.error)
        launcher, port, mem, smp = self._login_cfg
        st = self.start(launcher, port, mem, smp)
        if st["state"] != "ready":
            raise LoginError("登录成功了，但解密服务没有启动起来：" + (st["error"] or ""))
        regions = WrapperHttp(f"127.0.0.1:{self.port}").probe().get("regions") or []
        if not regions:
            raise LoginError("登录成功了，但服务里还没有账号；稍等一会儿再看右上角状态")
        return {"done": True, "regions": regions}


instance = LocalInstance()
