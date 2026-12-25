# Doppelvoice · Push-to-talk speech translation

[中文首页](README.md) · [Configuration guide (Chinese)](README.zh-CN.md) · [Changelog](CHANGELOG.md)

Speak in one language and send translated speech to your meeting, or use a second shortcut to pass through your own voice. Both modes use the same virtual microphone. Doppelvoice processes **your outgoing voice only**, not other participants’ audio.

**macOS currently has the best support.** The native menu-bar app, global shortcuts and login Keychain integration are the primary development target. A Windows Qt interface is included, but the latest UI still needs end-to-end testing on Windows hardware.

![Native Mac panels showing idle and translating states with sample data](docs/images/macos/overview.png)

## Run from source

Use Python 3.12 and headphones. You do not need a virtual cable or credentials for the local five-second recording check.

```sh
git clone https://github.com/mkuiwu/Doppelvoice-cross-platform.git
cd Doppelvoice-cross-platform
```

**macOS** — run in Terminal:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-mac.txt
./Doppelvoice.command
```

Keep Terminal open. Click the DV menu-bar item to reopen the panel. If prompted, grant microphone access to the host launching the app.

**Windows** — run in Command Prompt:

```cmd
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
gui.bat
```

## Before a call

1. Open **设置 → 音频与设备** (Settings → Audio & devices). Select your physical microphone and headphones, then click **录 5 秒并回放**. This records in memory and closes the mic before replaying. It does not save your draft. Reopen settings, select headphones and **仅本地试听** (local preview only), then save.
2. Choose **翻译服务商** (translation provider). [Doubao](https://console.volcengine.com/speech/new/setting/apikeys) takes a voice API key or the legacy key pair. [Qwen](https://bailian.console.aliyun.com/) requires a workspace ID, matching API key and region (Beijing or Singapore). The connection test checks session setup without recording. Save explicitly to switch. Audio is never automatically retried through the other provider.
3. For a meeting, install [BlackHole 2ch](https://github.com/ExistentialAudio/BlackHole) on Mac or [VB-CABLE](https://vb-audio.com/Cable/) on Windows. Select virtual output only or virtual output plus headphone monitoring. Use headphones as your meeting speaker. Do not route system output to the cable.

| Platform | Hold to translate | Hold for local voice | App output | Meeting microphone |
| --- | --- | --- | --- | --- |
| macOS | Right Option | Right Command, then Right Option | `BlackHole 2ch` | `BlackHole 2ch` |
| Windows | Right Alt | Right Ctrl, then Right Alt | `CABLE Input` | `CABLE Output` |

For passthrough, hold the first key before pressing the second. Release both and wait for idle before switching. Allow the last translated sentence to finish. Disable global shortcuts if they conflict with AltGr or other apps.

## Keys, privacy and costs

- Mac keys typed in settings last only for the current process. For persistent credentials, use the login Keychain (generic password service `doubao-同传` or `qwen-同传`, account `voicemodel`) or a local `.env` based on [.env.example](.env.example). Qwen also needs workspace and region settings. Windows can save edited credentials in `.env` in plain text.
- Local passthrough sends no audio to the translator, but your meeting can still transmit it. **Muting your meeting does not stop translation uploads.** Even headphone-only translation sends audio to your selected provider and may incur charges.
- The local usage dashboard shows per-run diagnostics and estimated costs. Provider usage is preferred; duration estimates exclude text. No returned audio does not necessarily mean no charge. Check your provider’s bill.
- Audio and subtitle recording are off by default. Never publish `.env`, logs, recordings or local usage data. Use only voices and content you are authorized to process.

Based on [Tianqi-Bu/Doppelvoice](https://github.com/Tianqi-Bu/Doppelvoice). [MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_LICENSES.md) · [Contributing](CONTRIBUTING.md).
