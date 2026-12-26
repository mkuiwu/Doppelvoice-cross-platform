# Adelvo Audio Drivers 2.0.1 — Provenance and Corresponding Source

Doppelvoice redistributes the **unmodified, officially signed and notarized**
Adelvo Audio Drivers packages. Doppelvoice does **not** re-sign, patch, repack or
rebrand these `.pkg` files or the `.driver` bundles inside them.

## Redistributed binary packages

Source release: <https://github.com/adelvo-software/mde-audio-drivers/releases/tag/v2.0.1>

| File | Size (bytes) | SHA-256 | Apple verification |
|---|---:|---|---|
| `MixDeskX-AudioDrivers-2.0.1.pkg` | 664371 | `6c5f888ff319fd7e486a91e8ce24f41a12f3d61bbf00ef46809362ad02ef6f93` | Developer ID Installer: Mathias Schneider (`G539CDL493`), notarized |
| `MixDeskX-AudioDrivers-2.0.1-Uninstall.pkg` | 15503 | `429cf9151efa0024d0948553ce81332cc5df84c8e131af19138d444ec1bcb52d` | Developer ID Installer: Mathias Schneider (`G539CDL493`), notarized |

Inside the installation package, the driver bundles are signed with
`Developer ID Application: Mathias Mathias (G539CDL493)` and pass
`spctl -a -t install` (`source=Notarized Developer ID`). Each device is an
independent stereo loopback (input and output of the same device name):

- `MixDesk X System` (`MixDeskX_system.driver`, bundle ID `com.adelvo.mixdeskx.bus.system`, UID `MixDeskX_system_UID`)
- `MixDesk X WebRTC` (`MixDeskX_webrtc.driver`, bundle ID `com.adelvo.mixdeskx.bus.webrtc`, UID `MixDeskX_webrtc_UID`)

## Licence

The `adelvo-software/mde-audio-drivers` repository at tag `v2.0.1` (commit
`d67320ad79772354e0e7aaa278d1943cb228027f`) is licensed under **GPL-3.0** (verbatim
GPL-3.0 text in `LICENSE.txt` and `../LICENSE-GPL-3.0.txt`). These packages are
third-party builds of **BlackHole** (GPL-3.0, Copyright © 2019–2026 Existential
Audio Inc.) by Adelvo Software, **not** Existential Audio's official compiled
BlackHole binaries. Doppelvoice's own code is likewise distributed under GPL-3.0.
BlackHole name/logo/trademarks belong to Existential Audio Inc. and are not used
to brand any driver modified by Doppelvoice (Doppelvoice modifies no driver).

## Corresponding Source bundled alongside the binaries

Under GPL-3.0 sections 4 and 6, the complete Corresponding Source needed to build
the driver object code ships next to the packages in `source/`:

1. `source/adelvo/` (unmodified files from Adelvo tag `v2.0.1`):
   - `build_installer.sh` — SHA-256 `518e8f110eea5b67b37c26d5681c1b3c7f2848b7a6365a1a85b3b99e6fc98ce7`
   - `LICENSE.txt` — SHA-256 `3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986`
   - `README.md` — SHA-256 `efc9b673fcf1525db4b3eaf41295b3ea1a7d4803c381ce7e01dec190b482ca2b`
2. `source/BlackHole/` — source snapshot of
   <https://github.com/ExistentialAudio/BlackHole> at commit
   `574029f0d3175ccf29a826d74be4da3967b1cb92` (committed `2026-10-28T18:24:10Z`).
   Archive SHA-256: `0d4c48e2236a9e3999151d68acdd2c2006e03983acb48b3ed53cd6e3dce7cf11`
   (`https://codeload.github.com/ExistentialAudio/BlackHole/tar.gz/574029f0d3175ccf29a826d74be4da3967b1cb92`).

### Why this BlackHole commit

Adelvo's `build_installer.sh` clones `master` with `git clone --depth 1` without
pinning a commit. `574029f0d3175ccf29a826d74be4da3967b1cb92` is the latest upstream
commit before the official package signing timestamp `2026-11-06T08:50:44Z`.
Metadata cross-checks confirm it matches the compiled binaries:

- `VERSION` is `0.7.1` and Xcode `MARKETING_VERSION` is `0.7.1`, matching
  `CFBundleShortVersionString = 0.7.1` in the signed driver bundles.
- `BlackHole/BlackHole.plist` sets `CFBundleVersion = 596`, matching
  `CFBundleVersion = 596` in the signed driver bundles.

## Building from this Corresponding Source (optional)

Only needed if you want to inspect or modify the driver source; normal Doppelvoice
installations run the unmodified official `.pkg` above.

1. Install Xcode Command Line Tools (`xcode-select --install`) and Git.
2. Place `source/adelvo/build_installer.sh` into a copy of `source/BlackHole/`
   (the script expects to run from its own directory and clones BlackHole into
   `_build/BlackHole`; for the exact snapshot, copy `source/BlackHole` contents into
   `_build/BlackHole` after the clone step or checkout commit `574029f0...`).
3. Replace `APP_SIGN_ID` / `PKG_SIGN_ID` with your own signing identity (or
   `codesign -s -` only on macOS versions that accept ad-hoc HAL plug-ins).
4. Run `bash build_installer.sh` and confirm `y` when prompted. Signing and
   notarization identities belong to the builder; self-built packages are not the
   official Adelvo binaries.
