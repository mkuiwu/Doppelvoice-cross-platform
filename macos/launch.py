"""Frozen entry point. No GUI or logging imports before process dispatch."""
import multiprocessing
import os
import sys


def desktop():
    import AppKit as A
    app = A.NSApplication.sharedApplication()
    app.setActivationPolicy_(A.NSApplicationActivationPolicyRegular)
    return app


def launch():
    # PyInstaller diverts resource_tracker, forkserver and worker invocations here.
    multiprocessing.freeze_support()
    if '-c' in sys.argv[1:] or '--multiprocessing-fork' in sys.argv[1:]:
        # Fail closed if a future helper format isn't recognized by the hook.
        sys.exit(64)
    check = sys.argv[1:] == ['--check-startup']
    logs = None
    app = None
    try:
        from doppelvoice.mac_startup import instance_lock, data_directory
        with instance_lock() as acquired:
            if not acquired:
                if check:
                    sys.exit(75)
                return
            os.environ['LOGURU_AUTOINIT'] = 'False'
            from doppelvoice.utils.log import setup_logging, logger
            log_dir = data_directory() / 'logs'
            setup_logging(log_dir)
            logs = log_dir
            from doppelvoice.mac import run_panel
            if check:
                logger.info('Startup check passed')
                return
            app = desktop()
            run_panel(app)
    except Exception as exc:
        if logs is not None:
            logger.exception('Doppelvoice startup failed')
        if check:
            raise
        import AppKit as A
        if app is None:
            app = desktop()
        alert = A.NSAlert.alloc().init()
        alert.setMessageText_('声亦启动失败')
        hint = f'请查看诊断日志：\n{logs}' if logs else '请检查用户数据目录是否可写。'
        alert.setInformativeText_(f'错误类型：{type(exc).__name__}\n{hint}')
        alert.addButtonWithTitle_('退出')
        if logs:
            alert.addButtonWithTitle_('显示日志文件夹')
        app.activateIgnoringOtherApps_(True)
        if alert.runModal() == A.NSAlertSecondButtonReturn:
            A.NSWorkspace.sharedWorkspace().openURL_(A.NSURL.fileURLWithPath_(str(logs)))
        sys.exit(1)


if __name__ == '__main__':
    launch()
