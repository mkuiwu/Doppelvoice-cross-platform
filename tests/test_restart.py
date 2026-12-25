import sys

from doppelvoice.gui import restart


def test_macos_restart_uses_project_launcher(monkeypatch, tmp_path):
    monkeypatch.setattr(restart, 'PROJECT_ROOT', tmp_path)
    monkeypatch.setattr(restart.sys, 'platform', 'darwin')
    command = restart.restart_command()
    assert command[:2] == ['/bin/sh', '-c']
    assert 'Doppelvoice.command' in command[2]


def test_non_macos_restart_uses_module(monkeypatch):
    monkeypatch.setattr(restart.sys, 'platform', 'linux')
    monkeypatch.delattr(restart.sys, 'frozen', raising=False)
    command = restart.restart_command()
    assert command == [sys.executable, '-m', 'doppelvoice.gui.app']
