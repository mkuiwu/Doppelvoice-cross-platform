"""GUI 入口：qasync 把 asyncio 跑在 Qt 主循环上。

启动流程：
1. 加载配置（无密钥也能使用本地原声）
2. 应用深色主题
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
    """优先从 .env 加载；密钥缺失时返回占位 cfg，让用户在 GUI 里填。"""
    try:
        return AppConfig.load()
    except RuntimeError:
        return AppConfig.load(credentials=Credentials())


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Doppelvoice")

    cfg = _load_or_dummy_config()
    setup_logging(cfg.log_dir, cfg.log_level)
    logger.info("GUI starting (lang={})", i18n.lang)

    loop = qasync.QEventLoop(app)
    asyncio.set_event_loop(loop)

    theme = "dark"
    app.setStyleSheet(stylesheet(theme))

    win = MainWindow(cfg, i18n, theme=theme)
    win.show()

    with loop:
        return loop.run_forever() or 0


if __name__ == "__main__":
    sys.exit(main())
