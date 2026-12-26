# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the native macOS desktop application."""

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules


project_root = Path(SPECPATH).resolve()
bundle_identifier = os.environ.get("MACOS_BUNDLE_IDENTIFIER", "com.mkuiwu.doppelvoice")
short_version = os.environ.get("APP_VERSION", "0.0.0")
build_version = os.environ.get("APP_BUILD", short_version)

datas = []
binaries = []
for package in ("_sounddevice_data", "_soundfile_data"):
    datas += collect_data_files(package)
    binaries += collect_dynamic_libs(package)

datas += [
    (str(project_root / "src" / "doppelvoice" / "resources"), "doppelvoice/resources"),
    (str(project_root / "LICENSE"), "."),
    (str(project_root / "LICENSE-MIT.txt"), "."),
    (str(project_root / "NOTICE"), "."),
    (str(project_root / "THIRD_PARTY_LICENSES.md"), "."),
]

hiddenimports = [
    "objc",
    "Foundation",
    "AppKit",
    "CoreMedia",
    "ScreenCaptureKit",
    "PyObjCTools",
    "google.protobuf.internal.builder",
    "google.protobuf.runtime_version",
    "google.protobuf.descriptor_pool",
    "google.protobuf.symbol_database",
]
hiddenimports += collect_submodules("doppelvoice.engine._pb")

a = Analysis(
    [str(project_root / "macos" / "launch.py")],
    pathex=[str(project_root / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6", "qasync", "tkinter", "matplotlib", "pytest", "PyInstaller"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Doppelvoice",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=True,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    a.zipfiles,
    strip=False,
    upx=False,
    name="Doppelvoice",
)

app = BUNDLE(
    coll,
    name="Doppelvoice.app",
    icon=str(project_root / "assets" / "macos" / "Doppelvoice.icns"),
    bundle_identifier=bundle_identifier,
    info_plist={
        "CFBundleDisplayName": "Doppelvoice",
        "CFBundleName": "Doppelvoice",
        "CFBundleIdentifier": bundle_identifier,
        "CFBundleShortVersionString": short_version,
        "CFBundleVersion": build_version,
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": "Doppelvoice 需要麦克风来采集你按住快捷键时的发言。",
        "NSAudioCaptureUsageDescription": "会议字幕仅使用你选择的应用播放的声音，不保存音视频。",
    },
)
