"""GUI 入口：qasync 把 asyncio 跑在 Qt 主循环上。

启动流程：
1. 加载配置（无密钥也能使用本地原声）
2. 应用浅色主题
3. 创建主窗口
4. 开始发言前再按输出模式检查设备，单独试听不依赖虚拟声卡
"""
from __future__ import annotations

import asyncio
import sys

import qasync
from loguru import logger
from PySide6.QtWidgets import QApplication

from doppelvoice.config import AppConfig, Credentials
from doppelvoice.gui.i18n import i18n
from doppelvoice.gui.main_window import MainWindow
from doppelvoice.gui.theme import stylesheet
from doppelvoice.utils.log import setup_logging


def _load_or_dummy_config() -> AppConfig:
    """允许无密钥启动，让用户在设置中选择并配置服务商。"""
    return AppConfig.load(allow_missing=True)


def main(*, smoke_test: bool = False) -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Doppelvoice")

    cfg = (AppConfig(Credentials(), warm=False, hotkeys=False) if smoke_test
           else _load_or_dummy_config())
    setup_logging(cfg.log_dir, cfg.log_level)
    logger.info("GUI starting (lang={})", i18n.lang)

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    theme = "light"
    app.setStyleSheet(stylesheet(theme))

    win = MainWindow(cfg, i18n, theme=theme)
    if smoke_test:
        from PySide6.QtCore import QTimer
        import sounddevice
        import soundfile
        import soxr

        # Exercise the actual Qt platform, SVG renderer, native codecs and event
        # loop without showing a window, polling hotkeys or opening an audio device.
        win._timer.stop()
        if (win.grab().isNull() or not sounddevice.get_portaudio_version()[0]
                or 'OGG' not in soundfile.available_formats() or not soxr.__version__):
            raise RuntimeError('Windows package smoke test failed')
        QTimer.singleShot(0, app.quit)
    else:
        win.show()

    with loop:
        return loop.run_forever() or 0


if __name__ == "__main__":
    sys.exit(main())
