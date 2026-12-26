"""Exercise the frozen launch boundary without opening windows or recording audio."""
import multiprocessing
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

if sys.platform != 'darwin':
    pytest.skip('AppKit only', allow_module_level=True)

from doppelvoice import mac
from doppelvoice.utils import log


@pytest.fixture
def launch(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, 'home', lambda: tmp_path)
    monkeypatch.setattr(sys, 'argv', ['Doppelvoice'])
    monkeypatch.setenv('LOGURU_AUTOINIT', 'False')
    return runpy.run_path(str(Path(__file__).parents[1] / 'macos' / 'launch.py'))['launch']


def test_missing_source_file_and_second_instance(tmp_path, monkeypatch, launch):
    monkeypatch.setattr(mac, '__file__', str(tmp_path / 'Contents/Frameworks/mac.py'))
    setup = Mock()
    monkeypatch.setattr(log, 'setup_logging', setup)
    factory = Mock()
    monkeypatch.setattr(mac, 'MacPanel', factory)
    panel = factory.alloc.return_value.init.return_value
    app = Mock()
    desktop = Mock(return_value=app)
    monkeypatch.setitem(launch.__globals__, 'desktop', desktop)
    app.run.side_effect = launch
    launch()
    assert (tmp_path / 'Library/Application Support/Doppelvoice/instance.lock').is_file()
    app.setDelegate_.assert_called_once_with(panel)
    assert panel.mock_calls == [call.build(), call.install(), call.showPanel_(None),
                                call.guide.show_if_needed(), call.shutdown()]
    desktop.assert_called_once()
    setup.assert_called_once()
    app.run.side_effect = None
    launch()
    assert app.run.call_count == 2


def test_helper_dispatched_before_lock_logging_or_desktop(monkeypatch, launch, tmp_path):
    monkeypatch.setattr(multiprocessing, 'freeze_support', Mock(side_effect=SystemExit(0)))
    with pytest.raises(SystemExit) as result:
        launch()
    assert result.value.code == 0 and not list(tmp_path.iterdir())


@pytest.mark.parametrize('flag', ['-c', '--multiprocessing-fork'])
def test_unknown_helper_never_enters_app(monkeypatch, launch, tmp_path, flag):
    monkeypatch.setattr(multiprocessing, 'freeze_support', Mock())
    monkeypatch.setattr(sys, 'argv', ['Doppelvoice', flag, 'unknown'])
    with pytest.raises(SystemExit) as result:
        launch()
    assert result.value.code == 64 and not list(tmp_path.iterdir())


def test_real_mac_logger_never_constructs_multiprocessing_queue(monkeypatch, tmp_path):
    from loguru._logger import Core, Logger
    from multiprocessing import resource_tracker
    isolated = Logger(Core(), None, 0, False, False, False, False, True, [], {})
    monkeypatch.setattr(log, 'logger', isolated)
    blocked = Mock(side_effect=AssertionError('unexpected subprocess'))
    monkeypatch.setattr(resource_tracker.ResourceTracker, 'ensure_running', blocked)
    monkeypatch.setattr(multiprocessing, 'SimpleQueue', blocked)
    try:
        log.setup_logging(tmp_path)
        isolated.info('startup probe')
        blocked.assert_not_called()
        assert 'startup probe' in next(tmp_path.glob('*.log')).read_text()
    finally:
        isolated.remove()


@pytest.mark.parametrize('visible', [True, False])
def test_dock_reopen_even_with_floating_captions(visible):
    target = SimpleNamespace(showPanel_=Mock())
    assert not mac.MacPanel.applicationShouldTerminateAfterLastWindowClosed_.callable(target, None)
    assert not mac.MacPanel.applicationShouldHandleReopen_hasVisibleWindows_.callable(target, None, visible)
    target.showPanel_.assert_called_once_with(None)


def test_frozen_startup_error_shows_alert_without_raw_exception(monkeypatch, launch):
    ui = Mock()
    monkeypatch.setitem(sys.modules, 'AppKit', ui)
    monkeypatch.setattr(log, 'setup_logging', Mock())
    monkeypatch.setattr(log, 'logger', Mock())
    monkeypatch.setattr(mac, 'run_panel', Mock(side_effect=ValueError('private data')))
    with pytest.raises(SystemExit) as exited:
        launch()
    assert exited.value.code == 1
    app = ui.NSApplication.sharedApplication.return_value
    app.setActivationPolicy_.assert_called_once_with(ui.NSApplicationActivationPolicyRegular)
    alert = ui.NSAlert.alloc.return_value.init.return_value
    alert.runModal.assert_called_once()
    assert 'ValueError' in str(alert.mock_calls) and 'private data' not in str(alert.mock_calls)
