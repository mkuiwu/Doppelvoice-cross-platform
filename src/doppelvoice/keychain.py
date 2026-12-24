"""仅访问用户指定的 Mac 登录钥匙串项目，不导出到环境变量或文件。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from doppelvoice.config import Credentials


def mac_credentials() -> Credentials | None:
    if sys.platform != 'darwin':
        return None
    try:
        result = subprocess.run(
            ['/usr/bin/security', 'find-generic-password', '-s', 'doubao-同传',
             '-a', 'voicemodel', '-w', str(Path.home() / 'Library/Keychains/login.keychain-db')],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=45, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = result.stdout.strip()
    if result.returncode or not value or not all(33 <= ch <= 126 for ch in value):
        return None
    return Credentials(api_key=value.decode('ascii'))
