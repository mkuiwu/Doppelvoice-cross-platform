"""在不阻塞当前 GUI 的情况下重启 Doppelvoice。"""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
from pathlib import Path

from doppelvoice.config import PROJECT_ROOT


def restart_command() -> list[str]:
    """返回当前平台的启动命令；不执行，便于 UI 和测试复用。"""
    if sys.platform == 'darwin':
        if getattr(sys, 'frozen', False):
            return ['/bin/sh', '-c', 'sleep 0.8; exec "$1"', 'Doppelvoice', sys.executable]
        return ['/bin/sh', '-c', f"sleep 0.8; exec {shlex.quote(str(PROJECT_ROOT / 'Doppelvoice.command'))}"]
    if getattr(sys, 'frozen', False):
        return [sys.executable]
    return [sys.executable, '-m', 'doppelvoice.gui.app']


def restart_application() -> None:
    """延迟启动新实例，再由调用方退出旧实例，避免启动锁竞争。"""
    env = os.environ.copy()
    if sys.platform == 'darwin':
        if getattr(sys, 'frozen', False):
            env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
        else:
            env['PYTHONPATH'] = str(PROJECT_ROOT / 'src')
    subprocess.Popen(
        restart_command(),
        cwd=str(PROJECT_ROOT),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )
