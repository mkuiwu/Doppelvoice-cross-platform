"""Offline checks for the Windows distribution; never execute a real installer."""
import hashlib
import subprocess
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from scripts import package_windows as package


def test_windows_archive_and_isolated_startup(tmp_path, monkeypatch):
    exe = tmp_path / package.EXE
    exe.write_bytes(b'fixture')
    (tmp_path / '.env').write_text('DO_NOT_BUNDLE=1')
    archive = tmp_path / 'test.zip'
    package.make_zip(exe, archive, 'commit=test')
    run = Mock()
    monkeypatch.setattr(package.subprocess, 'run', run)
    monkeypatch.setenv('DASHSCOPE_API_KEY', 'fixture')
    destination = tmp_path / 'unpacked'
    package.smoke_test(archive, destination)
    assert {p.name for p in destination.iterdir()} == {
        'Doppelvoice.exe', 'LICENSE', 'LICENSE-MIT.txt', 'NOTICE', 'THIRD_PARTY_LICENSES.md',
        'README.txt', 'build-info.txt'}
    assert run.call_args.args[0] == [str(destination / package.EXE), '--smoke-test']
    opts = run.call_args.kwargs
    assert opts['cwd'] == destination and opts['check'] and opts['timeout'] == 90
    assert opts['env']['APPDATA'] == str(destination / 'profile')
    assert 'DASHSCOPE_API_KEY' not in opts['env'] and 'PYTHONPATH' not in opts['env']
    with zipfile.ZipFile(archive, 'a') as z:
        z.writestr('../unexpected', 'bad')
    with pytest.raises(RuntimeError, match='contents'):
        package.smoke_test(archive, destination)
    run.assert_called_once()


@pytest.mark.parametrize('failure', [False, True])
def test_only_publish_after_extracted_app_passes(tmp_path, monkeypatch, failure):
    def simulate(command, **options):
        if 'PyInstaller' in command:
            stage = Path(command[command.index('--distpath') + 1])
            (stage / package.EXE).write_bytes(b'fixture')
        elif failure:
            raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(package, 'ROOT', tmp_path)
    for name in package.NOTICES:
        (tmp_path / name).write_text('fixture')
    monkeypatch.setattr(package, 'sys', SimpleNamespace(platform='win32', maxsize=2**63-1, executable=sys.executable))
    monkeypatch.setattr(package.platform, 'machine', lambda: 'AMD64')
    monkeypatch.setattr(package, 'build_info', lambda: 'commit=fixture\n')
    monkeypatch.setattr(package.subprocess, 'run', simulate)
    dist = tmp_path / 'dist'
    if failure:
        with pytest.raises(subprocess.CalledProcessError):
            package.main()
        assert not list(dist.iterdir())
        return
    package.main()
    archive = dist / f'{package.NAME}.zip'
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    assert (dist / f'{archive.name}.sha256').read_text().split() == [digest, archive.name]
    assert (dist / f'{package.NAME}.build-info.txt').read_text() == 'commit=fixture\n'
