# Contributing

Thanks for considering a contribution!

## Setup

```cmd
git clone https://github.com/mkuiwu/Doppelvoice-cross-platform.git
cd Doppelvoice-cross-platform
python -m venv .venv
.venv\Scripts\pip install -e ".[dev]"     :: installs runtime + dev (pytest, pyinstaller, etc.)
```

For macOS, follow the [Mac setup](README.md#mac-快速开始) and install `pytest` in the virtual environment. Offline unit tests do not require credentials. For live translation only, configure Doubao or Qwen in Settings. Do not attach `.env`, recordings or the usage ledger to issues.

## Run tests

```cmd
.venv\Scripts\python -m pytest tests/ -v
```

Coverage:

```cmd
.venv\Scripts\python -m pytest tests/ --cov=doppelvoice --cov-report=term-missing
```

The `examples/probe_*.py` scripts are interactive E2E probes that hit the live API and need a working microphone (and credentials).

## License and documentation screenshots

By submitting a contribution you agree it is distributed under this repository's
GPL-3.0-only licence. Keep original MIT notices in `LICENSE-MIT.txt` and third-party
licence texts in `THIRD_PARTY_LICENSES.md` intact.

The macOS README images in `docs/images/macos/` (`overview.png`, `audio.png`,
`meeting.png`, `providers.png`, `captions.png`, `usage.png`) are rendered directly
from the real AppKit view classes with synthetic sample data, never from live
credentials, preferences or audio hardware. After changing macOS UI, regenerate
and review them visually on macOS:

```sh
PYTHONPATH=src .venv/bin/python scripts/render_macos_docs_images.py
```

Keep image `alt` text and the italic caption beneath each image aligned with what
is actually visible in that screenshot in `README.md` and `README.en.md`.

## Coding style

- Python 3.10+
- Type hints on public APIs
- Sub-configs (`AudioConfig` / `TranslationConfig` / `NetworkConfig`) are `@dataclass(frozen=True)`. Mutate via `dataclasses.replace(cfg.audio, …)` and assign back to `cfg.audio` — never `cfg.audio.field = x`.
- Docstrings only when behaviour isn't obvious; comments only when WHY isn't obvious
- Keep modules under ~400 lines

## Pull requests

1. Open an issue first if it's a non-trivial change
2. Branch off `main`
3. Keep commits focused; bundle related changes
4. Make sure `pytest tests/` passes locally
5. For protocol changes: regenerate the protobuf bindings (see `src/doppelvoice/engine/protos/`) and rewrite the generated `from common import` / `from products import` lines to absolute paths (`from doppelvoice.engine._pb.common import …`) — see `protocol.py` for the rationale

## Reporting issues

Please include:
- macOS version (`sw_vers -productVersion`) or Windows version (`winver`)
- Python version (`python --version`) — or note "using bundled .exe"
- Audio device names (output of `Doppelvoice.exe --list-devices` or `run.bat --list-devices`)
- Relevant log excerpt from `logs/doppelvoice_*.log` (logs auto-redact API keys but double-check before sharing)
- Source / target language, mic make/model

## Areas open for contribution

- Linux port (replace VB-Cable/BlackHole with PipeWire)
- Streaming opus decode (currently waits for full sentence; would cut ~3s output latency — see `audio/opus_decoder.py`)
- WebRTC AEC3 integration (full echo cancellation; needs far-end signal capture)
- Subtitle overlay window (always-on-top transparent)
- Windows system tray controls and packaged installers
- End-to-end validation on physical Windows hardware and more meeting apps
- Provider-specific language support and accessibility improvements
