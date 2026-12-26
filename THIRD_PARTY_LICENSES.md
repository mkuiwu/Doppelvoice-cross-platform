# Third-Party Licenses

Doppelvoice itself is released under **GPL-3.0-only** (see [LICENSE](LICENSE)).
It is derived in part from Tianqi-Bu/Doppelvoice and Doppelvoice contributors,
which were released under the MIT License; that original MIT notice is preserved
verbatim in [LICENSE-MIT.txt](LICENSE-MIT.txt). The bundled distributions ship
native binaries and macOS audio driver packages that are licensed under different
terms. This document collects those notices so that redistribution complies with
each upstream license.

## Bundled macOS virtual audio drivers (GPL-3.0)

macOS app bundles include **unmodified, official signed and notarized** Adelvo
Audio Drivers 2.0.1 installer packages (`MixDesk X System` and `MixDesk X WebRTC`
plus optional buses), based on BlackHole:

| Component | Bundled location | Licence | Source / notices |
|---|---|---|---|
| **Adelvo Audio Drivers 2.0.1** official install and uninstall `.pkg` | `Contents/Resources/doppelvoice/resources/drivers/*.pkg` | GPL-3.0 (Adelvo `v2.0.1`, commit `d67320ad79772354e0e7aaa278d1943cb228027f`) | https://github.com/adelvo-software/mde-audio-drivers/tree/v2.0.1 |
| **BlackHole** driver core used inside Adelvo drivers | inside `MixDeskX_*.driver` | GPL-3.0, Copyright © 2019–2026 Existential Audio Inc. | https://github.com/ExistentialAudio/BlackHole |

- The `.pkg` files are redistributed byte-for-byte unchanged and are never
  modified or re-signed by Doppelvoice. Their SHA-256 digests and Team ID
  (`G539CDL493`) are checked before macOS Installer is opened.
- Under GPL-3.0 sections 4 and 6, the **complete Corresponding Source** needed to
  build the driver binaries is bundled next to the packages under
  `Contents/Resources/doppelvoice/resources/drivers/source/` (also in the source
  repository at `src/doppelvoice/resources/drivers/source/`). It contains the
  unmodified Adelvo `build_installer.sh` from tag `v2.0.1` and the BlackHole source
  tree at commit `574029f0d3175ccf29a826d74be4da3967b1cb92` (version 0.7.1, build
  596, matching the compiled driver metadata). Exact digests, provenance and build
  instructions are documented in `SOURCE-NOTICE.md` beside the `.pkg` files.
- Adelvo's driver builds are third-party GPL-3.0 builds of BlackHole, not
  Existential Audio's official compiled BlackHole binaries. BlackHole's name, logo
  and trademarks belong to Existential Audio Inc.; Doppelvoice does not rebrand or
  compile custom driver builds and refers to the devices by their actual system
  names (`MixDesk X System` and `MixDesk X WebRTC`).
- Installing or uninstalling these drivers launches the official macOS Installer
  GUI with explicit user confirmation and administrator authorisation. Uninstalling
  removes all MixDesk X devices.

## Summary

| Library | Bundled file(s) | License | Notice link |
|---|---|---|---|
| **PySide6 / shiboken6** | `_internal/PySide6/Qt6Core.dll` and other `Qt6*.dll`, `*.pyd` | LGPL-3.0-only OR GPL-2.0 OR GPL-3.0 (LGPL chosen here) | https://doc.qt.io/qt-6/lgpl.html |
| **libsoxr** (via `soxr` Python wheel) | `_internal/soxr/soxr_ext.pyd` | LGPL-2.1-or-later | https://sourceforge.net/projects/soxr/ |
| **PortAudio** (via `sounddevice`) | `_internal/_sounddevice_data/portaudio-binaries/libportaudio64bit*.dll` | MIT-style | http://www.portaudio.com/license.html |
| **libsndfile** (via `soundfile`) | `_internal/_soundfile_data/libsndfile_x64.dll` | LGPL-2.1-or-later | https://github.com/libsndfile/libsndfile/blob/master/COPYING |
| **OpenSSL** (Python's bundled `ssl`) | `_internal/libssl-3-x64.dll`, `_internal/libcrypto-3-x64.dll` | Apache-2.0 (OpenSSL 3.x) | https://www.openssl.org/source/license.html |
| **gRPC / Protobuf runtime** | `_internal/google/protobuf/...` | Apache-2.0, BSD-3-Clause | https://github.com/protocolbuffers/protobuf/blob/main/LICENSE |
| **NumPy** | `_internal/numpy/`, `_internal/numpy.libs/` | BSD-3-Clause + bundled OpenBLAS BSD-3 | https://numpy.org/doc/stable/license.html |
| **websockets** | `_internal/websockets/` | BSD-3-Clause | https://github.com/python-websockets/websockets/blob/main/LICENSE |
| **loguru, qasync, python-dotenv** | as named | MIT / BSD-2-Clause / BSD-3-Clause | upstream repos |
| **cryptography** (macOS credential storage) | `cryptography` and its native bindings | Apache-2.0 OR BSD-3-Clause | https://github.com/pyca/cryptography/blob/main/LICENSE |

All other pure-Python dependencies are MIT or BSD; their full license
text ships inside each package's `*.dist-info/` directory.

## LGPL compliance notice

Two of the bundled native libraries are LGPL: **Qt 6** (via PySide6) and
**libsoxr**. Section 4 of LGPL-3.0 / Section 6 of LGPL-2.1 require that
recipients are able to relink the program against a modified version of
the library. Because we ship them as ordinary DLL / PYD files in
`_internal/`, this requirement is satisfied: you may replace
`_internal/PySide6/Qt6*.dll`, `_internal/soxr/soxr_ext.pyd`, or
`_internal/_soundfile_data/libsndfile_x64.dll` with your own build.

The corresponding library source code is available from each project's
website linked above.

If you redistribute this binary, please keep this `THIRD_PARTY_LICENSES.md`
and the `LICENSE` file alongside it.
