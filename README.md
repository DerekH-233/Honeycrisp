<p align="center"><img src="assets/icon-256.png" width="112" alt="Honeycrisp"></p>

<h1 align="center">Honeycrisp</h1>

<p align="center">Windows 上的 Apple Music 下载器：ALAC 无损（最高 24-bit / 192 kHz）、杜比全景声、AAC、音乐视频。<br>粘贴链接，点「下载」，就这么简单。</p>

<p align="center">
  <a href="README_en.md">English</a> ·
  <a href="https://github.com/DerekH-233/Honeycrisp/releases">下载</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-blue" alt="Platform">
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License"></a>
</p>

![Honeycrisp 主界面](Screenshot/1.png)

> Honeycrisp 原名 **AMDL**。v2 起完全重写了下载内核，名字也一起换了。从 AMDL 升级时，设置和下载记录会自动迁移。

---

## 特点

**打开就能下**
- 一个输入框：粘贴专辑 / 歌曲 / 歌单 / 艺人链接，一次粘贴多个也行；输入文字就是搜索
- 四个音质预设：最高无损、CD 无损、杜比全景声、AAC 省空间，点一下就是默认值
- 第一次打开有引导：还差什么、点哪里补上，首页直接告诉你
- 下载进度就在首页，失败会写明原因和下一步怎么做

**无损 / 全景声开箱即用**
- 自带解密服务（官方 [wrapper-lite](https://github.com/SyngUp/wrapper) 的 Windows 版，内置 QEMU 虚拟机），不需要 WSL、Docker 或 Linux
- 在软件里登录一次 Apple ID，支持双重认证：手机上收到的验证码直接填在软件里
- 打开软件自动启动解密服务，关掉软件自动关闭，不留后台进程
- 解密在本机用 [temari](https://pypi.org/project/temari/) 多核并行完成，速度随 CPU 核数提升

**下载更可靠**
- 音质梯度 + 自动回退：设一个上限（例如 ALAC 24/96），这首没有就自动找最接近的，并记录原因
- 逐段密钥、边下边解密，ALAC 转义帧自动校验和修复（避免爆音和解码报错）
- 网络抖动、解密偶发失败自动重试；解密服务掉线、磁盘满会立刻停下，不会一首首刷失败
- 程序关闭或崩溃后，没下完的任务可以「继续」，已完成的曲目不会重下
- 成品先写 `.part` 再原子改名，断电不会留下半个文件；超长路径自动缩短

**细节可调**
- 专辑 / 歌单 / 单曲各自的目录和命名模板，带实时预览，可去掉「- EP / - Single」后缀
- 歌词：内嵌或另存，LRC（逐行 / 逐字）、TTML、纯文本
- 封面：内嵌或另存，尺寸、JPG / PNG，动态封面 `Cover.mp4`
- 深色 / 浅色主题，中文 / English 界面

---

## 下载与使用

1. 从 [Releases](https://github.com/DerekH-233/Honeycrisp/releases) 下载，二选一：
   - **安装程序** `Honeycrisp-v<版本>-setup.exe`：安装时可以勾选「下载解密服务」，装好就能直接登录。不需要管理员权限。
   - **便携版** `Honeycrisp-v<版本>-windows-x64.zip`：解压到任意文件夹，双击 `Honeycrisp.exe`。
2. 如果还没有解密服务，首页会提示：点「一键安装解密服务」，它会从官方地址下载 wrapper-lite。
   官方服务器偶尔会出错，下载不成功时可以在浏览器里打开[官方下载页](https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite)，下载 `wrapper-lite-qemu-windows-x86_64.zip`，再点「选择已下载的文件」选中它（zip 或解压后的 `wrapper-lite-qemu.exe` 都行）。
3. 在首页登录 Apple ID，等手机收到验证码后填进去。第一次登录要启动虚拟机，大约 1～3 分钟。
4. 右上角显示 **无损可用** 后，粘贴链接，点「下载」。

> 需要有效的 Apple Music 订阅，歌曲要在你账户所在地区上架。
>
> 建议在「Windows 功能」里打开 **Windows 虚拟机监控程序平台**。不开也能用，但解密服务会慢很多。

### 只要 AAC？

不装解密服务也能下 AAC 256 kbps 和音乐视频：在「设置 → 常用」里导入 `cookies.txt`（登录 music.apple.com 后，用浏览器扩展 “Get cookies.txt LOCALLY” 导出）。

### 已经有自己的解密服务？

在「设置 → 无损与全景声」里可以改用已有的 [wrapper-manager](https://github.com/WorldObservationLog/wrapper-manager)（HTTP，端口 8080）或经典 [wrapper](https://github.com/SyngUp/wrapper)（TCP 10020 / 20020），填上地址就行。

### 文件都在哪

| 位置 | 内容 |
|---|---|
| `Honeycrisp.exe` 所在文件夹 | 程序本体、`ffmpeg.exe` |
| `%USERPROFILE%\.honeycrisp\` | 设置、下载记录、日志（`logs\honeycrisp.log`）、一键安装的解密服务和登录状态 |

---

## 从源码运行

```bash
git clone https://github.com/DerekH-233/Honeycrisp.git
cd Honeycrisp
pip install -r requirements.txt
cd gui && npm install && cd ..

# 开发模式（两个终端）
cd gui && npm run dev      # 终端 1：前端
python desktop.py          # 终端 2：桌面壳 + 后端

# 测试（需要 PATH 里有 ffmpeg；不需要网络和 Apple 账号）
python -m pytest tests

# 打包
python build.py            # 自用版：../Honeycrisp-v<版本>/，带解密服务和登录状态
python build.py --release  # 发布版：便携版 zip + 安装程序（需要 Inno Setup 6.5+），不带解密服务和任何个人数据
```

### 项目结构

| 路径 | 内容 |
|---|---|
| `src/amdl/apple/` | Apple Music 目录 API（搜索、专辑、歌单、歌词）与链接解析 |
| `src/amdl/engine/` | FairPlay 下载流水线：`hls`（播放列表 / 逐段密钥）、`quality`（音质梯度）、`decrypt` / `wrapper_http`（解密后端）、`mp4`、`alac`（转义帧校验）、`fairplay`（流水线）、`local_instance`（启动和登录本机解密服务） |
| `src/amdl/task_manager.py` | 任务队列、逐曲状态、WebSocket 推送 |
| `src/amdl/core_downloader.py` | gamdl 引擎（AAC / 音乐视频） |
| `gui/` | Next.js 前端（静态导出，由 pywebview 加载） |
| `installer/` | Inno Setup 安装程序脚本（简体中文翻译来自 [kira-96](https://github.com/kira-96/Inno-Setup-Chinese-Simplified-Translation)，MIT） |
| `tests/` | 离线测试：用 ffmpeg 生成 ALAC → 模拟 Apple 的加密格式 → 假解密服务 → 比对 PCM |

> Python 包名仍是 `amdl`（沿用旧名，只在代码内部使用）。

### 技术栈

| 层面 | 技术 |
|---|---|
| 下载 | 自研 FairPlay 流水线 + wrapper-lite / wrapper-manager；[gamdl](https://github.com/glomatico/gamdl)（AAC / 音乐视频） |
| 解密 | wrapper-lite（QEMU 虚拟机）提供解密模板，[temari](https://pypi.org/project/temari/) 本机解密 |
| 后端 | FastAPI + WebSocket + SQLite，mutagen 写标签，ffmpeg 封装 |
| 前端 | Next.js + TypeScript + Tailwind CSS |
| 桌面 | pywebview，PyInstaller 打包 |

---

## 鸣谢

- [dstdoll/cadence](https://github.com/dstdoll/cadence)：下载逻辑参考（音质梯度、逐段密钥、边下边解密、ALAC 完整性）
- [SyngUp/wrapper](https://github.com/SyngUp/wrapper)（原 WorldObservationLog/wrapper）：FairPlay 解密服务和 wrapper-lite 的 Windows 版
- [WorldObservationLog/AppleMusicDecrypt](https://github.com/WorldObservationLog/AppleMusicDecrypt)：Windows 打包方式参考（未使用其代码）
- [zhaarey/apple-music-downloader](https://github.com/zhaarey/apple-music-downloader)：wrapper 协议参考
- [glomatico/gamdl](https://github.com/glomatico/gamdl)：AAC / 音乐视频引擎
- [wenfeng110402/AppleMusic-Downloader](https://github.com/wenfeng110402/AppleMusic-Downloader)：最早的灵感来源

## 许可证

[MIT](LICENSE) © 2026 DerekH-233。发布包里附带的 ffmpeg 遵循其自己的许可证（LGPL / GPL）；解密服务 wrapper-lite 不随本项目分发。

## 免责声明

本工具仅供学习与研究使用，与 Apple Inc. 无关，也未获得其认可。使用者需要自己有合法的 Apple Music 订阅，并对自己的使用行为负全部责任。本项目不提供、不存储、不分发任何受版权保护的内容、DRM 密钥或 Apple 的程序库；解密服务由用户在自己电脑上从其官方地址下载。
