<p align="center"><img src="assets/icon-256.png" width="112" alt="Honeycrisp"></p>

<h1 align="center">Honeycrisp</h1>

<p align="center">An Apple Music downloader for Windows: ALAC lossless (up to 24-bit / 192 kHz), Dolby Atmos, AAC and music videos.<br>Paste a link, click Download. That's it.</p>

<p align="center">
  <a href="README.md">中文</a> ·
  <a href="https://github.com/DerekH-233/Honeycrisp/releases">Download</a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-blue" alt="Platform">
  <img src="https://img.shields.io/badge/python-3.10%2B-blue" alt="Python">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="License"></a>
</p>

![Honeycrisp main window](Screenshot/1_EN.png)

> Honeycrisp was previously called **AMDL**. v2 rewrote the download core and got a new name along the way. Settings and download history carry over automatically when you upgrade from AMDL.

---

## Features

**Open it and download**
- One input box: paste album / song / playlist / artist links, several at once if you like; type text to search
- Four quality presets: best lossless, CD lossless, Dolby Atmos, AAC (space saver). One click sets the default
- First-run guidance: the home page tells you what is missing and where to fix it
- Progress lives on the home page; failures say why and what to do next

**Lossless and Atmos out of the box**
- Bundled decryption service (the official Windows build of [wrapper-lite](https://github.com/SyngUp/wrapper), with a built-in QEMU VM). No WSL, Docker or Linux needed
- Sign in with your Apple ID once inside the app, two-factor codes included
- The service starts with the app and stops when you close it, leaving nothing running in the background
- Samples are decrypted locally with [temari](https://pypi.org/project/temari/), in parallel across CPU cores

**Reliable downloads**
- Quality ladder with fallback: set a ceiling (e.g. ALAC 24/96); if a track lacks it, the closest available quality is used and the reason is logged
- Per-segment keys, decrypt-while-downloading, automatic ALAC escape-frame checks and repair (no pops or decode errors)
- Automatic retries for network hiccups and occasional decrypt failures; stops at once if the service goes offline or the disk is full
- Unfinished tasks can be resumed after a crash or restart; finished tracks are never downloaded twice
- Files are written to `.part` and renamed atomically; over-long Windows paths are shortened automatically

**Tunable details**
- Separate folder and file-name templates for albums, playlists and singles, with live preview
- Lyrics: embedded or saved, LRC (line / word), TTML or plain text
- Cover art: embedded or saved, size, JPG / PNG, animated `Cover.mp4`
- Dark / light theme, Chinese / English interface

---

## Download and use

1. Download one of these from [Releases](https://github.com/DerekH-233/Honeycrisp/releases):
   - **Installer** `Honeycrisp-v<version>-setup.exe`: tick "Download the decryption service" during setup and you can sign in right away. No admin rights needed.
   - **Portable** `Honeycrisp-v<version>-windows-x64.zip`: unzip anywhere and run `Honeycrisp.exe`.
2. If the decryption service isn't installed yet, the home page offers it: click **Install decryption service** to download wrapper-lite from its official source.
   The official server has occasional errors. If the download fails, open the [official download page](https://nightly.link/SyngUp/wrapper/workflows/build-lite/lite) in your browser, download `wrapper-lite-qemu-windows-x86_64.zip`, then click **Choose a downloaded file** (the zip or the unzipped `wrapper-lite-qemu.exe` both work).
3. Sign in with your Apple ID on the home page and enter the code sent to your device. The first sign-in boots the VM, which takes about 1–3 minutes.
4. Once the top-right corner shows **Lossless ready**, paste a link and click **Download**.

> An active Apple Music subscription is required, and tracks must be available in your account's region.
>
> Turning on **Windows Hypervisor Platform** in *Windows Features* is recommended. It works without it, but the decryption service is much slower.

### Only need AAC?

AAC 256 kbps and music videos work without the decryption service: import a `cookies.txt` under *Settings → Basics* (export it with the “Get cookies.txt LOCALLY” browser extension while signed in to music.apple.com).

### Already run your own decryption service?

Under *Settings → Lossless & Atmos* you can point Honeycrisp at an existing [wrapper-manager](https://github.com/WorldObservationLog/wrapper-manager) (HTTP, port 8080) or the classic [wrapper](https://github.com/SyngUp/wrapper) (TCP 10020 / 20020).

### Where files live

| Location | Contents |
|---|---|
| The folder with `Honeycrisp.exe` | The app and `ffmpeg.exe` |
| `%USERPROFILE%\.honeycrisp\` | Settings, download history, logs (`logs\honeycrisp.log`), the installed decryption service and its sign-in state |

---

## Run from source

```bash
git clone https://github.com/DerekH-233/Honeycrisp.git
cd Honeycrisp
pip install -r requirements.txt
cd gui && npm install && cd ..

# Development (two terminals)
cd gui && npm run dev      # terminal 1: front end
python desktop.py          # terminal 2: desktop shell + back end

# Tests (need ffmpeg on PATH; no network or Apple account needed)
python -m pytest tests

# Build
python build.py            # personal build: ../Honeycrisp-v<version>/, keeps the service and your sign-in
python build.py --release  # public build: portable zip + installer (needs Inno Setup 6.5+), no decryption service, no personal data
```

### Layout

| Path | Contents |
|---|---|
| `src/amdl/apple/` | Apple Music catalog API (search, albums, playlists, lyrics) and link parsing |
| `src/amdl/engine/` | FairPlay pipeline: `hls` (playlists / per-segment keys), `quality` (quality ladder), `decrypt` / `wrapper_http` (decryption back ends), `mp4`, `alac` (escape-frame checks), `fairplay` (pipeline), `local_instance` (starts and signs in to the local service) |
| `src/amdl/task_manager.py` | Task queue, per-track state, WebSocket updates |
| `src/amdl/core_downloader.py` | gamdl engine (AAC / music videos) |
| `gui/` | Next.js front end (static export, loaded by pywebview) |
| `installer/` | Inno Setup installer script (Simplified Chinese translation by [kira-96](https://github.com/kira-96/Inno-Setup-Chinese-Simplified-Translation), MIT) |
| `tests/` | Offline tests: ffmpeg makes ALAC → Apple-style encryption → fake decryption service → PCM comparison |

> The Python package is still named `amdl` (the old name, used only inside the code).

### Stack

| Layer | Technology |
|---|---|
| Download | Custom FairPlay pipeline + wrapper-lite / wrapper-manager; [gamdl](https://github.com/glomatico/gamdl) for AAC / music videos |
| Decryption | wrapper-lite (QEMU VM) provides decryption templates; [temari](https://pypi.org/project/temari/) decrypts locally |
| Back end | FastAPI + WebSocket + SQLite, mutagen for tags, ffmpeg for muxing |
| Front end | Next.js + TypeScript + Tailwind CSS |
| Desktop | pywebview, packaged with PyInstaller |

---

## Credits

- [dstdoll/cadence](https://github.com/dstdoll/cadence): download logic (quality ladder, per-segment keys, decrypt-while-downloading, ALAC integrity)
- [SyngUp/wrapper](https://github.com/SyngUp/wrapper) (formerly WorldObservationLog/wrapper): the FairPlay decryption service and wrapper-lite's Windows build
- [WorldObservationLog/AppleMusicDecrypt](https://github.com/WorldObservationLog/AppleMusicDecrypt): reference for the Windows packaging approach (no code used)
- [zhaarey/apple-music-downloader](https://github.com/zhaarey/apple-music-downloader): wrapper protocol reference
- [glomatico/gamdl](https://github.com/glomatico/gamdl): AAC / music video engine
- [wenfeng110402/AppleMusic-Downloader](https://github.com/wenfeng110402/AppleMusic-Downloader): the original inspiration

## License

[MIT](LICENSE) © 2026 DerekH-233. The ffmpeg binary shipped in releases is under its own licence (LGPL / GPL); the wrapper-lite decryption service is not distributed with this project.

## Disclaimer

For learning and research only. Not affiliated with or endorsed by Apple Inc. You need your own valid Apple Music subscription and are solely responsible for how you use this tool. This project does not provide, store or distribute any copyrighted content, DRM keys or Apple libraries; the decryption service is downloaded by each user, on their own computer, from its official source.
