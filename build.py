"""Honeycrisp 构建脚本：python build.py

产物：项目旁边的 ../Honeycrisp-v<版本>/ 文件夹，里面直接双击 Honeycrisp.exe 就能用。
  - 单文件夹（--onedir）：比单文件 exe 启动快得多（单文件每次启动都要先解压几十 MB 到临时目录）
  - 无控制台（--windowed）：只有一个窗口
  - 构建中间文件都放在 build/ 里，结束后清掉，项目根目录保持干净

可选：--zip 额外打一个便携压缩包；--skip-frontend 跳过前端构建。
发布到 GitHub 用：--release → ../Honeycrisp-v<版本>-windows-x64.zip
  不带解密服务（wrapper\）、不带登录数据（data.img），也不碰自用的 ../Honeycrisp-v<版本>/ 文件夹。
"""
from __future__ import annotations

import argparse
import os
import runpy
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_NAME = "Honeycrisp"
VERSION = runpy.run_path(str(ROOT / "src" / "amdl" / "__init__.py"))["__version__"]
WORK = ROOT / "build"                    # PyInstaller 的中间文件
DIST = WORK / "dist"
RELEASE = ROOT.parent / f"{APP_NAME}-v{VERSION}"

README = """Honeycrisp v{version}

使用方法
  双击 Honeycrisp.exe。第一次打开会提示还差什么，按页面上的步骤来就行。

无损 / 杜比全景声
  解密服务已经放在 wrapper\\ 文件夹里，Honeycrisp 打开时会自动启动它。
  第一次在首页登录一次 Apple ID（输入手机上的验证码），之后就一直可用。

文件说明
  wrapper\\      解密服务（官方 wrapper-lite + QEMU）。登录状态存在 wrapper\\qemu\\data.img
  Honeycrisp.exe  主程序
  _internal\\    程序运行需要的文件，不要删除或移动
  ffmpeg.exe    封装音频需要，和 Honeycrisp.exe 放在一起

设置、日志保存在 %USERPROFILE%\\.honeycrisp\\
https://github.com/DerekH-233/Honeycrisp
"""


PUBLIC_README = """Honeycrisp v{version}

使用方法
  1. 双击 Honeycrisp.exe。
  2. 首页点「一键安装解密服务」（从官方地址下载 wrapper-lite，自带 QEMU 虚拟机）。
     下载不成功时：在浏览器里下载 wrapper-lite-qemu-windows-x86_64.zip，
     再点「选择已下载的文件」选中它。
     官方下载页：https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite
  3. 在首页登录 Apple ID，把手机上收到的验证码填进去。第一次要启动虚拟机，大约 1~3 分钟。
  4. 右上角显示「无损可用」后，粘贴链接，点「下载」。

  需要有效的 Apple Music 订阅。
  建议在「Windows 功能」里打开「Windows 虚拟机监控程序平台」，否则解密服务会慢很多。

文件说明
  Honeycrisp.exe  主程序
  _internal\\      程序运行需要的文件，不要删除或移动
  ffmpeg.exe      封装音频需要，和 Honeycrisp.exe 放在一起（FFmpeg，https://ffmpeg.org ，LGPL/GPL）

设置、日志、解密服务和登录状态保存在 %USERPROFILE%\\.honeycrisp\\
https://github.com/DerekH-233/Honeycrisp
"""

# 发布包里绝对不能出现的东西：解密服务（含 Apple 的库）、登录数据、个人设置 / 数据库 / cookies
FORBIDDEN_NAMES = {"data.img", "wrapper-lite-qemu.exe", "wrapper-manager-qemu.exe", "qemu-system-x86_64.exe",
                   "honeycrisp.db", "amdl.db", "cookies.txt", ".login-args",
                   "vmlinuz-lite-qemu", "lite-initramfs.cpio.gz"}


def make_public_release(app_dir: Path) -> Path:
    """干净的发布包：只有程序 + ffmpeg + 说明。最后逐个文件检查，发现个人数据或 Apple 的东西就中止。"""
    step("3/3 整理发布包（不带解密服务和任何个人数据）")
    stage = WORK / "public" / f"{APP_NAME}-v{VERSION}"
    shutil.rmtree(stage.parent, ignore_errors=True)
    shutil.copytree(app_dir, stage)
    ffmpeg = ROOT / "ffmpeg.exe"
    if ffmpeg.exists():
        shutil.copy2(ffmpeg, stage / "ffmpeg.exe")
    else:
        print("  [提醒] 项目里没有 ffmpeg.exe，发布包里也没有；无损下载需要它")
    (stage / "使用说明.txt").write_text(PUBLIC_README.format(version=VERSION), encoding="utf-8-sig", newline="\r\n")
    bad = [f for f in stage.rglob("*")
           if f.name.lower() in FORBIDDEN_NAMES or f.suffix.lower() in (".img", ".wvd") or
           any(part.lower() in ("wrapper", "qemu", ".honeycrisp", ".amdl") for part in f.relative_to(stage).parts)]
    if bad:
        for f in bad[:20]:
            print(f"  [禁止] {f.relative_to(stage)}")
        raise SystemExit("发布包里有不该出现的文件（见上面），已中止，没有生成 zip")
    z = ROOT.parent / f"{APP_NAME}-v{VERSION}-windows-x64.zip"
    if z.exists():
        z.unlink()
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(stage.rglob("*")):
            zf.write(f, f.relative_to(stage.parent))
    n = sum(1 for f in stage.rglob("*") if f.is_file())
    print(f"  检查通过：{n} 个文件，没有解密服务、登录数据或个人设置")
    print(f"  便携版 -> {z}（{z.stat().st_size / 1048576:.0f} MB）")
    setup = build_installer(stage)
    if setup:
        print(f"  安装程序 -> {setup}（{setup.stat().st_size / 1048576:.0f} MB）")
    shutil.rmtree(WORK, ignore_errors=True)
    return z


def find_iscc() -> str:
    """找 Inno Setup 的编译器 ISCC.exe（需要 6.5 或更新版本）。"""
    found = os.environ.get("ISCC") or shutil.which("ISCC") or shutil.which("iscc")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        if base:
            for ver in ("Inno Setup 7", "Inno Setup 6"):
                cand = Path(base) / ver / "ISCC.exe"
                if cand.is_file():
                    return str(cand)
    return ""


def build_installer(stage: Path) -> Path | None:
    """用 Inno Setup 打安装程序（installer/Honeycrisp.iss）。没装 Inno Setup 就跳过，只出便携版。"""
    iscc = find_iscc()
    if not iscc:
        print("  [提醒] 没找到 Inno Setup，这次只打了便携版。安装 Inno Setup 6.5+ 后重新打包就会有安装程序：")
        print("         winget install JRSoftware.InnoSetup   （或 https://jrsoftware.org/isdl.php ）")
        return None
    out = ROOT.parent
    cmd = [iscc, "/Qp", f"/DAppVersion={VERSION}", f"/DSourceDir={stage}", f"/DOutputDir={out}",
           str(ROOT / "installer" / "Honeycrisp.iss")]
    print("  > " + " ".join(cmd))
    r = subprocess.run(cmd)
    if r.returncode != 0:
        raise SystemExit("安装程序编译失败（见上面的 Inno Setup 输出）")
    return out / f"{APP_NAME}-v{VERSION}-setup.exe"


def step(msg: str) -> None:
    print(f"\n{'=' * 60}\n  {msg}\n{'=' * 60}")


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("  > " + " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    for line in (r.stdout or "").strip().splitlines()[-12:]:
        print("    " + line)
    if r.returncode != 0:
        for line in (r.stderr or "").strip().splitlines()[-20:]:
            print("    [ERR] " + line)
        raise SystemExit(f"命令失败（退出码 {r.returncode}）")


def build_frontend() -> None:
    step("1/3 构建界面")
    gui = ROOT / "gui"
    npm = "npm.cmd" if os.name == "nt" else "npm"
    if not (gui / "node_modules").exists():
        run([npm, "install"], gui)
    next_bin = gui / "node_modules" / ".bin" / ("next.cmd" if os.name == "nt" else "next")
    run([str(next_bin), "build"], gui)


def build_app() -> Path:
    step("2/3 打包程序")
    gui_out = ROOT / "gui" / "out"
    if not (gui_out / "index.html").exists():
        build_frontend()
    shutil.rmtree(WORK, ignore_errors=True)
    hidden = ["amdl.server", "amdl.task_manager", "amdl.core_downloader", "mutagen.mp4",
              "python_multipart", "multipart", "websockets", "uvicorn.lifespan.on",
              "uvicorn.protocols.http.h11_impl", "uvicorn.protocols.websockets.websockets_impl"]
    cmd = [
        sys.executable, "-m", "PyInstaller", str(ROOT / "desktop.py"),
        "--name", APP_NAME, "--onedir", "--windowed", "--noconfirm", "--clean",
        "--icon", str(ROOT / "icon.ico"),
        "--workpath", str(WORK / "pyinstaller"), "--specpath", str(WORK), "--distpath", str(DIST),
        "--paths", str(ROOT / "src"),
        "--add-data", f"{gui_out}{os.pathsep}gui/out",
        "--collect-submodules", "amdl",
        "--collect-all", "temari",          # 本机解密库（带编译好的动态库）
    ]
    try:
        import gamdl  # noqa: F401
        cmd += ["--collect-submodules", "gamdl"]
    except ImportError:
        print("  [提示] 没装 gamdl：打包版没有 AAC 回退引擎，只能用 wrapper 下载")
    for h in hidden:
        cmd += ["--hidden-import", h]
    run(cmd, ROOT)
    out = DIST / APP_NAME
    if not (out / f"{APP_NAME}.exe").exists() and not (out / APP_NAME).exists():
        raise SystemExit("PyInstaller 没有生成程序")
    return out


# wrapper 项目已从 WorldObservationLog 转到 SyngUp 名下（旧地址 404）
LITE_URLS = ["https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite/wrapper-lite-qemu-windows-x86_64.zip",
             "https://nightly.link/WorldObservationLog/wrapper/workflows/build-lite/lite/wrapper-lite-qemu-windows-x86_64.zip"]


def bundle_wrapper(dest: Path) -> None:
    """把官方 wrapper-lite（自带 QEMU）放进发布文件夹的 wrapper\，做法和 AppleMusicDecrypt 的 Windows 包一样。"""
    if (dest / "wrapper-lite-qemu.exe").exists():
        print("  解密服务：沿用上次的（登录状态保留）")
        return
    # 以前打包的文件夹（其他版本的 Honeycrisp-v…，或改名前的 AMDL-v…）里的解密服务带着登录状态，
    # 搬过来就不用重新登录。有好几个时取最近用过的那个
    prev = [w for w in (*ROOT.parent.glob(f"{APP_NAME}-v*/wrapper"), *ROOT.parent.glob("AMDL-v*/wrapper"))
            if w.resolve() != dest.resolve() and (w / "wrapper-lite-qemu.exe").is_file()]
    if prev:
        def last_used(w: Path) -> float:
            img = w / "qemu" / "data.img"
            return img.stat().st_mtime if img.exists() else 0.0
        src = max(prev, key=last_used)
        shutil.copytree(src, dest, dirs_exist_ok=True)
        print(f"  解密服务：从之前的 {src} 复制（登录状态保留）")
        return
    local = ROOT.parent / "wrapper-manager"
    if (local / "wrapper-lite-qemu.exe").exists() and (local / "qemu").is_dir():
        shutil.copytree(local, dest, dirs_exist_ok=True)
        print(f"  解密服务：从 {local} 复制")
        return
    import urllib.request
    tmp = WORK / "lite.zip"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    try:
        for i, url in enumerate(LITE_URLS):
            print(f"  下载解密服务：{url}")
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Honeycrisp-build"}), timeout=60) as r, \
                        open(tmp, "wb") as f:
                    shutil.copyfileobj(r, f, 1024 * 1024)
                break
            except Exception as e:
                print(f"    失败：{e}")
                if i == len(LITE_URLS) - 1:
                    raise
        unpack = WORK / "lite"
        with zipfile.ZipFile(tmp) as z:
            z.extractall(unpack)
        exe = next(unpack.rglob("wrapper-lite-qemu.exe"))
        shutil.copytree(exe.parent, dest, dirs_exist_ok=True)
        print(f"  解密服务：{tmp.stat().st_size / 1048576:.0f} MB，已放进 wrapper\\")
    except Exception as e:  # 下载不了不影响打包，用户还能在软件里一键安装
        print(f"  [提醒] 解密服务下载失败（{e}），可以之后在 Honeycrisp 设置里点「一键安装解密服务」")


def make_release(app_dir: Path, make_zip: bool) -> Path:
    step("3/3 整理发布文件夹")
    keep = WORK / "wrapper-keep"
    if (RELEASE / "wrapper").exists():          # 重新打包时保留解密服务和登录状态
        shutil.rmtree(keep, ignore_errors=True)
        shutil.move(str(RELEASE / "wrapper"), str(keep))
    if RELEASE.exists():
        shutil.rmtree(RELEASE)
    shutil.copytree(app_dir, RELEASE)
    if keep.exists():
        shutil.move(str(keep), str(RELEASE / "wrapper"))
    bundle_wrapper(RELEASE / "wrapper")
    # 官方 Windows 包缺 OpenSSL 3 的两个 DLL（QEMU 启动即报 0xC0000135），用本机 Python 自带的补上
    sys.path.insert(0, str(ROOT / "src"))
    from amdl.engine.local_instance import fetch_sdl3, needs_sdl3, repair_qemu
    qbin = RELEASE / "wrapper" / "qemu" / "bin"
    for line in repair_qemu(qbin):
        print(f"  补上缺的文件：{line}")
    if needs_sdl3(qbin):   # 官方包的 SDL2.dll 是 sdl2-compat，缺 SDL3.dll 会弹「Failed loading SDL3 library」
        try:
            print(f"  补上缺的文件：SDL3.dll（SDL {fetch_sdl3(qbin)}，来自 libsdl-org/SDL 官方 Release）")
        except Exception as e:
            print(f"  [提醒] SDL3.dll 下载失败（{e}），Honeycrisp 第一次启动解密服务时会再试")
    ffmpeg = ROOT / "ffmpeg.exe"
    if ffmpeg.exists():
        shutil.copy2(ffmpeg, RELEASE / "ffmpeg.exe")
    else:
        print("  [提醒] 项目里没有 ffmpeg.exe，发布文件夹里也没有；无损下载需要它")
    (RELEASE / "使用说明.txt").write_text(README.format(version=VERSION), encoding="utf-8-sig", newline="\r\n")
    if make_zip:
        z = RELEASE.parent / f"{RELEASE.name}.zip"
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in RELEASE.rglob("*"):
                zf.write(f, f.relative_to(RELEASE.parent))
        print(f"  压缩包 -> {z}")
    shutil.rmtree(WORK, ignore_errors=True)     # 中间文件用完就删
    return RELEASE


def set_version(new: str) -> None:
    """把版本号写进 src/amdl/__init__.py（程序、安装程序、文件名、git 标签都从这里读）。"""
    global VERSION, RELEASE
    import re
    new = new.strip().lstrip("vV")
    if not re.fullmatch(r"\d+\.\d+\.\d+", new):
        raise SystemExit(f"版本号格式不对：{new}（应该像 2.2.0 这样，三段数字）")
    init = ROOT / "src" / "amdl" / "__init__.py"
    text = init.read_text(encoding="utf-8")
    text, n = re.subn(r'^__version__\s*=\s*"[^"]*"', f'__version__ = "{new}"', text, count=1, flags=re.M)
    if n != 1:
        raise SystemExit(f"在 {init} 里没找到 __version__")
    init.write_text(text, encoding="utf-8")
    if new != VERSION:
        print(f"  版本号：{VERSION} -> {new}")
    VERSION, RELEASE = new, ROOT.parent / f"{APP_NAME}-v{new}"


def main() -> None:
    ap = argparse.ArgumentParser(description="Honeycrisp 构建脚本")
    ap.add_argument("--skip-frontend", action="store_true", help="跳过界面构建（用现有 gui/out）")
    ap.add_argument("--zip", action="store_true", help="另外打一个便携压缩包")
    ap.add_argument("--release", action="store_true", help="打 GitHub 发布包（不带解密服务和个人数据）")
    ap.add_argument("--version", metavar="X.Y.Z", help="先把版本号改成这个再打包（例如 2.2.0）")
    ap.add_argument("--print-version", action="store_true", help="只输出当前版本号")
    a = ap.parse_args()
    if a.print_version:
        print(VERSION)
        return
    if a.version:
        set_version(a.version)
    if not a.skip_frontend:
        build_frontend()
    if a.release:
        z = make_public_release(build_app())
        step("完成")
        print(f"\n  >>> 发布包：{z}\n")
        return
    out = make_release(build_app(), a.zip)
    step("完成")
    print(f"\n  >>> 双击运行：{out / (APP_NAME + '.exe')}\n")


if __name__ == "__main__":
    main()
