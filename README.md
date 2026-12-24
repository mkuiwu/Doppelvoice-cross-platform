# Doppelvoice · Windows and macOS cross-platform edition

[中文使用说明](README.zh-CN.md) · [Architecture](docs/en/ARCHITECTURE.md) · [Troubleshooting](docs/en/TROUBLESHOOTING.md)

Hold one key to speak through Doubao's speech translator, or hold two to send your own voice directly to Zoom. You don't need to change your meeting microphone when switching modes. **Local passthrough never calls Doubao and needs no API key.**

| Platform | Hold to translate | Hold for local voice | Doppelvoice output | Zoom microphone |
|---|---|---|---|---|
| Windows | Right Alt | Right Ctrl + Right Alt | `CABLE Input` | `CABLE Output` |
| macOS | Right Option | Right Command + Right Option | `BlackHole 2ch` | `BlackHole 2ch` |

For local voice, **hold Right Ctrl or Right Command first**, then add Right Alt or Right Option. Wait for the local voice indicator before speaking. Release to stop capture. Let go of all keys and wait for idle before switching modes; translated speech may still be playing. Global shortcuts can activate in other apps, so turn them off when using conflicting shortcuts or typing with AltGr.

```text
Translation: physical mic → Doubao → translated voice → virtual cable → Zoom
Local voice: physical mic → local audio passthrough  → virtual cable → Zoom
```

Only your outgoing speech is processed. The app does not automatically capture or translate the other participants. The default translation is Chinese to English, preserving your voice without a separate training recording. Translation latency depends on connection setup, network conditions, and sentence length.

## Headphone preview

The default is **Meeting only**. Choose **Local preview only** and select headphones to listen without opening a virtual cable. On Mac, click 试听原声 to start and 停止试听 to stop. Both platforms support the two-key passthrough shortcut without credentials. Translation still sends audio to Doubao and can incur charges. Mute Zoom independently if it uses a physical microphone. Use **Meeting + monitor** to hear what goes to the virtual cable. Stop speaking and let playback finish before changing the route. Use headphones at low volume to avoid feedback.

## Install from this repository

Use the source tree in this repository. Upstream Windows binaries do not include this edition's shortcuts. The commands below use Python 3.12.

```sh
git clone https://github.com/mkuiwu/Doppelvoice-cross-platform.git
cd Doppelvoice-cross-platform
```

### Windows

Install [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) and restart if prompted. From Command Prompt in the repository root:

```cmd
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
gui.bat
```

After installation, double-click `gui.bat` to open the Qt window. Select a physical microphone and `CABLE Input` as the output. If you use the continuous translation button, stop that session before using the shortcuts.

### macOS

Install [BlackHole 2ch](https://github.com/ExistentialAudio/BlackHole). From Terminal in the repository root:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements-mac.txt
./Doppelvoice.command
```

After installation, double-click `Doppelvoice.command` and leave Terminal open. Closing the panel keeps the app in the menu bar; click `DV 译` to reopen it. Check the shortcut toggle after sleep or switching users. Before joining a call, the panel's Zoom test tone can check output routing without opening your microphone or going online.

## Check Zoom before joining a call

1. Choose a physical microphone in Doppelvoice and grant microphone permission when prompted. Under Zoom → Settings → Audio, select the microphone from the table above and use headphones as the speaker. Do not route your system audio to the virtual cable.
2. **No key required:** click Test Mic in Zoom, use the two-key shortcut to speak, release, and check the playback. If silent, verify microphone permissions and the direction of the virtual cable.
3. **Translation:** enable Doubao simultaneous interpretation. Copy `.env.example` to `.env`, enter `DOUBAO_API_KEY` from the [Doubao Voice console](https://console.volcengine.com/speech/new/setting/apikeys), and restart the app. On macOS you can alternatively enter a temporary key in the panel. Test a non-sensitive sentence with the single key, waiting until the translation finishes before stopping Zoom's test recording.
4. Unmute Zoom when you want participants to hear you. **Muting Zoom does not stop Doppelvoice from sending translation input to Doubao.** Stop capture in Doppelvoice when not in use.

### Troubleshooting and Mac connection options

- **No microphone signal:** choose **Local preview only**, select physical headphones, then click **录 5 秒并回放**. The app records five seconds in memory, closes the microphone, and replays to the selected headphones without using Doubao or a virtual cable. A quiet-input warning means the mic returned frames but almost no signal. An absent-output warning means the replay path did not produce audio; check the device and its volume.
- **Test connection is not a translation test:** it verifies the API session without capturing audio. Use the single shortcut for translation or click **手动翻译** (manual translation). The source subtitle and target subtitle appear above the status fields. **Translation sent / translated audio received** counters show whether audio left the mic and whether the service returned sound.
- **Translation vs. original voice:** Mac uses right Option alone to translate, or right Command first and then right Option for the original voice. Windows uses right Alt alone to translate, or right Ctrl first and then right Alt for passthrough. Passing a right Command through while pressing right Option triggers local passthrough, not translation.
- **Mac credentials:** the app first reads the login-keychain application password named `doubao-同传` with account `voicemodel`; otherwise configure `.env` or enter a temporary key in the panel. The key remains in memory. Never put the key in this README or Git.
- **Warm connection:** the default is on. It opens a WebSocket without creating a translation session until speech begins, then retains the idle connection for at most 60 seconds after playback finishes. It sends no keepalive audio while idle. Untick the option to reconnect for every speech turn. Token counters come from the service when reported, otherwise the displayed estimate is based on audio duration and excludes text; refer to the provider bill for actual charges.
- **Mac hotkeys:** the panel shows whether right Option/Command is detected. A text field in edit mode pauses global shortcuts; click a non-text control or reopen the panel before speaking. If no key is detected, check the **enable global shortcut** checkbox and grant microphone access to the app that actually launched it (for example Ghostty/Terminal).

## Configuration

See [.env.example](.env.example) for available settings. Variables can also be set in your environment.

| Variable | Default | Notes |
|---|---|---|
| `DOUBAO_API_KEY` | Empty | Preferred for translation; takes priority over the legacy pair |
| `DOUBAO_APP_KEY` / `DOUBAO_ACCESS_KEY` | Empty | Legacy authentication requires both values |
| `DOUBAO_RESOURCE_ID` | `volc.service_type.10053` | Doubao AST 2.0 resource ID |
| `SOURCE_LANG` / `TARGET_LANG` | `zh` / `en` | `zh`, `en`, `ja`, `id`, `es`, `pt`, `de`, `fr`; `zhen` on both sides enables Chinese/English auto-detection for one input stream |
| `MODE` | `s2s` | `s2s` for speech; `s2t` for text-only continuous translation |
| `DENOISE` | `0` | Set to `1` for server-side denoising |
| `SPEAKER_ID` | Empty | Leave empty to retain your voice where supported, or supply a preset voice |
| `INPUT_DEVICE` / `OUTPUT_DEVICE` | Default input / virtual cable | Device name substrings. The output defaults to `CABLE Input` on Windows and `BlackHole 2ch` on macOS |
| `LOG_LEVEL` | `INFO` | Set to `DEBUG` for verbose logs |
| `DUMP_AUDIO` / `LOG_SUBTITLE` | Off | Diagnostic recording or subtitle logging; leave off unless needed |

Check [Doubao's API documentation](https://docs.volcengine.com/docs/doubao-voice/simultaneous-interpretation?lang=zh) for supported language pairs and voices. For Windows CLI and continuous translation:

```cmd
run.bat --list-devices
run.bat --check
run.bat --source en --target zh
```

`--check` verifies API connectivity; it is not an offline microphone test.

## Privacy and troubleshooting

- `.env` is ignored by Git but stores credentials as plain text. Do not share it.
- Translation sends audio to Doubao and may incur usage fees. Review the [service terms](https://www.volcengine.com/docs/82379/1394617) before using sensitive content. Local passthrough bypasses Doubao but your meeting app can still transmit the sound.
- Use headphones to avoid picking up remote speech through your microphone. If a Bluetooth headset sounds muffled, try the laptop's microphone or a USB microphone instead.
- The [upstream Windows setup guide](docs/en/SETUP.md) and [screenshot](docs/images/screenshot.png) describe the original app. Follow the installation steps above for this edition.

## License and acknowledgements

Based on [Tianqi-Bu/Doppelvoice](https://github.com/Tianqi-Bu/Doppelvoice) under the [MIT license](LICENSE). See [third-party notices](THIRD_PARTY_LICENSES.md) and [contribution guidelines](CONTRIBUTING.md).

- [ByteDance Seed LiveInterpret 2.0](https://seed.bytedance.com/en/seed_liveinterpret) — speech translation model
- [kizuna-ai-lab/sokuji](https://github.com/kizuna-ai-lab/sokuji) — protobuf reference
- [VB-Audio Virtual Cable](https://vb-audio.com/Cable/) and [BlackHole](https://github.com/ExistentialAudio/BlackHole) — virtual audio routing
