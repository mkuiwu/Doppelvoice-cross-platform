# Doppelvoice · Push-to-talk speech translation and meeting captions

[中文首页](README.md) · [Configuration guide (Chinese)](README.zh-CN.md) · [Changelog](CHANGELOG.md) · [Contributing](CONTRIBUTING.md)

Speak in one language and send translated speech to your meeting, or use a second shortcut to pass through your own voice. Both outgoing modes use the same virtual microphone and process **your outgoing voice only**. An optional, separately started **meeting-caption mode** can also translate incoming meeting audio on macOS into bilingual on-screen text after explicit consent.

**macOS currently has the best support.** The native menu-bar app, global hotkeys, AES-256-GCM local credential store and integrated virtual audio packages are the primary development target. A Windows Qt interface is included, but the latest UI still needs end-to-end testing on Windows hardware.

**License:** [GPL-3.0-only](LICENSE) (original MIT notice preserved in [LICENSE-MIT.txt](LICENSE-MIT.txt)) · [Third-party notices and driver source](THIRD_PARTY_LICENSES.md)

![Native macOS home panel: idle on the left, speech translation and meeting captions running together on the right](docs/images/macos/overview.png)

*Current native macOS home panel rendered from the real AppKit views: the top card is push-to-talk speech translation, the bottom card is independent meeting captions. Captions, device names and costs are sample data. The older demo video linked in the Chinese README predates meeting captions.*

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

Keep Terminal open. Click the **DV** menu-bar item to reopen the panel. If prompted, grant microphone access to the host launching the app.

**Windows** — run in Command Prompt:

```cmd
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
gui.bat
```

## Before a call

1. Open **设置 → 音频与设备** (Settings → Audio & devices). Select your physical microphone and headphones, then click **录 5 秒并回放** (record 5 seconds and replay). This records in memory and closes the mic before replaying. It does not save your draft. Reopen settings, select headphones and **仅本地试听** (local preview only) to test translated voice without sending it to a meeting.

   ![Audio settings page showing physical microphone input, MixDesk X WebRTC virtual output, headphones and the five-second self-check](docs/images/macos/audio.png)

   *Current native Settings → Audio & devices page (device names are samples). MixDesk X WebRTC, BlackHole 2ch and CABLE Input all appear in the virtual-microphone dropdown once installed.*

2. Choose **翻译服务商** (translation provider). [Doubao](https://console.volcengine.com/speech/new/setting/apikeys) takes a voice API key or the legacy key pair. [Qwen](https://bailian.console.aliyun.com/) requires a workspace ID, matching API key and region (Beijing or Singapore). The connection test checks session setup without recording. Save explicitly to switch. Audio is never automatically retried through the other provider.

   ![Provider settings page with Qwen and Doubao cards, region and workspace fields and local encrypted key status](docs/images/macos/providers.png)

   *Current native Settings → Translation providers page (workspace ID is a sample). Saved keys are encrypted locally with AES-256-GCM and never echoed in plain text.*

3. To send translated speech into a meeting on Mac, use the bundled **Adelvo Audio Drivers** virtual audio component (`MixDesk X WebRTC`) or an existing [BlackHole 2ch](https://github.com/ExistentialAudio/BlackHole). Windows uses [VB-CABLE](https://vb-audio.com/Cable/). In speech settings, select virtual output only or virtual output plus headphone monitoring. When doing speech translation only, keep your meeting speaker on headphones and never set your Mac system default output to a virtual cable.

| Platform | Hold to translate | Hold for local voice | App output | Meeting microphone |
| --- | --- | --- | --- | --- |
| macOS | Right Option | Right Command, then Right Option | `MixDesk X WebRTC` (or `BlackHole 2ch`) | Same device as app output |
| Windows | Right Alt | Right Ctrl, then Right Alt | `CABLE Input` | `CABLE Output` |

For passthrough, hold the first key before pressing the second. Release both and wait for idle before switching. Allow the last translated sentence to finish. Disable global shortcuts if they conflict with AltGr or other apps.

## Meeting captions and virtual audio on macOS

Meeting captions are independent of speech translation: they request **text-only (`s2t`)** output from Qwen or Doubao and never play translated speech over the meeting line. Two audio sources are available in **设置 → 会议字幕 → 音频与翻译**:

| Source | How it works | Best for |
| --- | --- | --- |
| **Virtual audio device (recommended)** | Reads a stereo virtual input line via PortAudio and forwards original sound to your headphones locally. No screen-recording permission or Multi-Output Device needed. | Multi-process meeting apps such as Zoom or Feixiang, stable long meetings |
| **App-specific** | Uses ScreenCaptureKit to capture one selected application's audio (macOS 13+). Scope is an app, not a browser tab. | Quick testing without installing a driver |

The app bundles **unmodified, official Apple-signed and notarized Adelvo Audio Drivers 2.0.1** install and uninstall `.pkg` files (`MixDesk X System` and `MixDesk X WebRTC`, two independent 2-channel loopbacks). Doppelvoice verifies SHA-256, Developer ID team (`G539CDL493`) and Apple notarization, then opens macOS Installer so you authorise installation yourself. It never patches or re-signs drivers. GPL-3.0 licence text and complete corresponding source ship next to the packages.

With virtual-device mode selected:

| Setting | Choose | Purpose |
| --- | --- | --- |
| Speech output in Doppelvoice **and** meeting app microphone | `MixDesk X WebRTC` | Your translated speech goes to participants |
| Meeting app speaker (Zoom / Feixiang speaker) | `MixDesk X System` | Meeting audio comes into Doppelvoice for captions |
| Doppelvoice **原声监听** (local monitor) | Your headphones | Doppelvoice plays the meeting audio to you locally |

**Do not select the same virtual line for meeting input and speech output.** Doppelvoice blocks same-line loops and physical-microphone fallback in virtual-line mode, and restricts monitoring to physical local outputs. If headphones disconnect mid-meeting, captions continue with a monitor warning. **检测音频** (test audio) measures local levels for 5 seconds only and never contacts a cloud API or writes billing records.

![Meeting caption settings with virtual audio device input, headphone monitor and bundled driver install button](docs/images/macos/meeting.png)

*Current native Settings → Meeting captions → Audio & translation page (devices and status are samples).*

## Floating bilingual captions

Click **显示浮窗** on the home panel or right-click the **DV** menu-bar item. When meeting captions are running, the floating panel prioritises meeting subtitles. Clicking **×** hides the window without stopping translation or billing.

![Floating bilingual caption window with three entries, timestamps and the current line highlighted](docs/images/macos/captions.png)

*Native floating caption panel rendered with sample text, timestamps and waveform. Meeting captions take priority while active.*

- Drag text or empty space to move; drag any edge or corner to resize. Double-click the header to toggle compact and expanded modes.
- Pinch with two fingers or hold **⌘** and scroll to zoom text. Use **Aa** on hover to adjust size and background opacity.
- Right-click the floating window to switch timestamp mode (local time, relative time or off), copy or clear history, and scroll up to review older lines while new captions continue arriving.

## Keys, privacy and costs

- On Mac, enter keys directly in Settings and save. The app does not read the login Keychain. Provider and independent caption keys are encrypted with AES-256-GCM in `~/Library/Application Support/Doppelvoice/`. The master key lives on the same Mac; anyone who can read both files can recover the credentials. Never share them. Environment credentials are not automatically copied or deleted. Windows can save edited credentials in `.env` in plain text.
- Local passthrough sends no audio to the translator, but your meeting can still transmit it. **Muting your meeting does not stop translation or caption uploads.** Even headphone-only preview of speech translation sends audio to your selected provider and may incur charges.
- The usage dashboard shows per-run diagnostics and estimated costs, separating speech (`同声传译`) and captions (`·字幕`). Failure labels distinguish connection, handshake, send, waiting for text/audio, teardown and local playback failure.

  ![Usage dashboard showing cost trends, separate caption records and stage-level playback-failure diagnostics](docs/images/macos/usage.png)

  *Current native usage dashboard with sample data, including a selected playback-failure record where translated audio did arrive but local playback failed.*

  Provider usage reports are preferred; duration estimates exclude text. **No returned audio or a failed local playback does not necessarily mean no charge.** Check your provider's bill.
- Audio and subtitle recording to disk are off by default. Never publish `.env`, logs, recordings or local usage data. Use only voices and content you are authorised to process.

## Drivers and GPL-3.0 licensing

Doppelvoice is licensed under [GPL-3.0-only](LICENSE), derived from MIT-licensed code whose original notice is kept in [LICENSE-MIT.txt](LICENSE-MIT.txt). The bundled Adelvo Audio Drivers packages are GPL-3.0 builds based on BlackHole (GPL-3.0, Existential Audio Inc.). Unmodified `.pkg` files are distributed together with the corresponding BlackHole source and Adelvo build script inside `Contents/Resources/doppelvoice/resources/drivers/source/` (see [SOURCE-NOTICE.md](src/doppelvoice/resources/drivers/SOURCE-NOTICE.md) and [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)).

Based on [Tianqi-Bu/Doppelvoice](https://github.com/Tianqi-Bu/Doppelvoice). Thanks to Seed LiveInterpret, Alibaba Cloud Model Studio, Sokuji, BlackHole and Adelvo Software.
