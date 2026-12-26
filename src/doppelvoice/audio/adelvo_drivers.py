"""Official, unmodified Adelvo virtual audio packages and device detection.

The packages are never modified or re-signed here. Opening them hands control to
the macOS Installer application, where the user authorises the official installer.
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

VERSION = '2.0.1'
INSTALL_NAME = f'MixDeskX-AudioDrivers-{VERSION}.pkg'
UNINSTALL_NAME = f'MixDeskX-AudioDrivers-{VERSION}-Uninstall.pkg'
INSTALL_SHA256 = '6c5f888ff319fd7e486a91e8ce24f41a12f3d61bbf00ef46809362ad02ef6f93'
UNINSTALL_SHA256 = '429cf9151efa0024d0948553ce81332cc5df84c8e131af19138d444ec1bcb52d'
TEAM_ID = 'G539CDL493'
RELEASE_URL = f'https://github.com/adelvo-software/mde-audio-drivers/releases/tag/v{VERSION}'

# Two independent 2-channel loopback cables:
#   speech (output) -> MixDesk X WebRTC output -> meeting app microphone input
#   meeting app speaker output -> MixDesk X System input -> captions + monitoring
SPEECH_OUTPUT = 'MixDesk X WebRTC'
MEETING_INPUT = 'MixDesk X System'
SPEECH_DRIVER_BUNDLE = 'MixDeskX_webrtc.driver'
MEETING_DRIVER_BUNDLE = 'MixDeskX_system.driver'
HAL_DIR = Path('/Library/Audio/Plug-Ins/HAL')
_PACKAGES = {
    'install': (INSTALL_NAME, INSTALL_SHA256),
    'uninstall': (UNINSTALL_NAME, UNINSTALL_SHA256),
}


@dataclass(frozen=True)
class DriverStatus:
    speech_ready: bool
    meeting_ready: bool
    speech_present: bool
    meeting_present: bool
    installed_bundles: tuple[str, ...] = ()

    @property
    def ready(self) -> bool:
        return self.speech_ready and self.meeting_ready

    @property
    def summary(self) -> str:
        if self.ready:
            return '音频组件已就绪 ✓'
        if self.speech_present and self.meeting_present:
            return '音频组件已加载，重启后生效'
        if self.installed_bundles:
            return '部分音频组件未就绪'
        return '未安装音频组件'


def resource_dir() -> Path:
    frozen_root = getattr(sys, '_MEIPASS', None)
    if frozen_root:
        candidate = Path(frozen_root) / 'doppelvoice' / 'resources' / 'drivers'
        if candidate.is_dir():
            return candidate
    return Path(__file__).resolve().parent.parent / 'resources' / 'drivers'


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def verify_signature(path: Path) -> None:
    """Check Apple's installer signature and notarization before opening a pkg."""
    if sys.platform != 'darwin':
        raise RuntimeError('该虚拟音频组件仅支持 macOS。')
    signature = subprocess.run(
        ['/usr/sbin/pkgutil', '--check-signature', str(path)],
        capture_output=True, text=True, timeout=20, check=False)
    if signature.returncode != 0 or TEAM_ID not in signature.stdout or 'Notarization: trusted' not in signature.stdout:
        raise RuntimeError('音频安装包未通过 Apple Developer ID 签名或公证校验，已取消打开。')
    gatekeeper = subprocess.run(
        ['/usr/sbin/spctl', '-a', '-t', 'install', str(path)],
        capture_output=True, text=True, timeout=20, check=False)
    if gatekeeper.returncode != 0:
        raise RuntimeError('系统安全检查未通过音频安装包校验，已取消打开。')


def verify_package(kind: str, path: Path | None = None, *, check_apple: bool = True) -> Path:
    if kind not in _PACKAGES:
        raise ValueError('未知的音频安装包类型。')
    name, expected = _PACKAGES[kind]
    target = Path(path) if path is not None else resource_dir() / name
    if not target.is_file():
        raise RuntimeError('安装包内缺少音频组件，请重新下载声亦，或从官方页面获取。')
    if target.name != name or sha256_file(target) != expected:
        raise RuntimeError('音频安装包完整性校验失败，请重新下载官方版本。')
    if check_apple:
        verify_signature(target)
    return target


def open_official_installer(kind: str) -> Path:
    if sys.platform != 'darwin':
        raise RuntimeError('虚拟音频驱动安装仅支持 macOS。')
    target = verify_package(kind)
    subprocess.Popen(['/usr/bin/open', '-a', 'Installer', str(target)],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return target


def open_release_page() -> None:
    subprocess.Popen(['/usr/bin/open', RELEASE_URL], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def device_status(devices: list | None = None) -> DriverStatus:
    bundles = tuple(sorted(p.name for p in HAL_DIR.glob('MixDeskX_*.driver'))) if HAL_DIR.is_dir() else ()
    if devices is None:
        try:
            from doppelvoice.audio.devices import list_devices
            devices = list_devices()
        except Exception:
            devices = []
    def pair_ready(name: str) -> tuple[bool, bool]:
        rows = [d for d in devices if d.name == name]
        present = bool(rows) or (MEETING_DRIVER_BUNDLE if name == MEETING_INPUT else SPEECH_DRIVER_BUNDLE) in bundles
        ready = bool(rows) and all(d.max_input_channels >= 2 and d.max_output_channels >= 2 for d in rows)
        return ready, present
    speech_ready, speech_present = pair_ready(SPEECH_OUTPUT)
    meeting_ready, meeting_present = pair_ready(MEETING_INPUT)
    return DriverStatus(speech_ready, meeting_ready, speech_present, meeting_present, bundles)


def verify_installed_bundle(bundle_name: str) -> bool:
    """Installed drivers must keep Adelvo's Team ID and pass code signature checks."""
    if sys.platform != 'darwin':
        return False
    path = HAL_DIR / bundle_name
    if not path.is_dir():
        return False
    check = subprocess.run(['/usr/bin/codesign', '--verify', '--strict', str(path)],
                           capture_output=True, text=True, timeout=10, check=False)
    info = subprocess.run(['/usr/bin/codesign', '-dv', str(path)],
                          capture_output=True, text=True, timeout=10, check=False)
    return check.returncode == 0 and f'TeamIdentifier={TEAM_ID}' in info.stderr
