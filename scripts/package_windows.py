"""Build the Windows x64 GUI and test the executable from the actual user ZIP."""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = 'Doppelvoice-windows-x64'
EXE = 'Doppelvoice.exe'
NOTICES = ('LICENSE', 'LICENSE-MIT.txt', 'NOTICE', 'THIRD_PARTY_LICENSES.md')
GUIDE = r"""声亦 · Windows x64

解压到新目录，双击 Doppelvoice.exe，无需另装 Python。本开发版未签名，请先核对来源及 SHA-256。
打开设置，选择实体麦克风与耳机。可以先做本地自检，不需要云服务密钥。
发言翻译需配置千问或豆包，云端按用量计费；本地原声直通不调用翻译服务。
接入会议需另装 VB-CABLE：https://vb-audio.com/Cable/
声亦虚拟麦输出选 CABLE Input，会议软件麦克风选 CABLE Output，扬声器选耳机。
按住右 Alt 翻译，按住右 Ctrl 再按右 Alt 直通原声。按键冲突时可关闭全局快捷键。
配置及日志通常位于 %APPDATA%\Doppelvoice；密钥可能明文保存在 .env，请勿分享。
此包不含 macOS 驱动。源码版本和构建工具版本见 build-info.txt。
"""


def build_info() -> str:
    import tomllib  # Build runner: Python 3.12; the application still supports 3.10.

    app = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
    commit = os.environ.get('GITHUB_SHA', 'local')
    repo = os.environ.get('GITHUB_REPOSITORY', 'mkuiwu/Doppelvoice-cross-platform')
    source = f'https://github.com/{repo}/tree/{commit}' if commit != 'local' else 'local checkout'
    return (f'version={app["version"]}\ncommit={commit}\nsource={source}\n'
            f'platform=windows-x64\npython={platform.python_version()}\n'
            f'pyinstaller={version("pyinstaller")}\npyside6={version("PySide6")}\n')


def make_zip(executable: Path, archive: Path, info: str) -> None:
    # Deliberately avoid copying dist/ or the checkout (local keys, logs, macOS drivers).
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED) as out:
        out.write(executable, EXE)
        for name in NOTICES:
            out.write(ROOT / name, name)
        out.writestr('README.txt', GUIDE.encode('utf-8-sig'))
        out.writestr('build-info.txt', info)


def smoke_test(archive: Path, sandbox: Path) -> None:
    with zipfile.ZipFile(archive) as package:
        expected = {EXE, *NOTICES, 'README.txt', 'build-info.txt'}
        if sorted(package.namelist()) != sorted(expected) or not package.getinfo(EXE).file_size:
            raise RuntimeError('Unexpected Windows package contents')
        package.extractall(sandbox)  # also checks CRC for every member

    env = os.environ.copy()
    for key in list(env):
        if key.startswith(('DOUBAO_', 'DASHSCOPE_', 'QWEN_', 'PYTHONPATH', 'PYTHONHOME', 'QT_PLUGIN_PATH')):
            del env[key]
    env['APPDATA'] = str(sandbox / 'profile')
    env['QT_QPA_PLATFORM'] = 'windows'
    subprocess.run([str(sandbox / EXE), '--smoke-test'], cwd=sandbox, env=env,
                   check=True, timeout=90)


def main() -> None:
    if sys.platform != 'win32' or sys.maxsize <= 2**32 or platform.machine().lower() not in ('amd64', 'x86_64'):
        raise SystemExit('Use 64-bit Python on Windows x64 to build this package.')
    dist = ROOT / 'dist'
    dist.mkdir(exist_ok=True)
    info = build_info()
    with tempfile.TemporaryDirectory(prefix='dv-win-') as tmp:
        stage = Path(tmp)
        subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm',
                        '--distpath', str(stage), '--workpath', str(stage / 'work'),
                        'doppelvoice.spec'], check=True, cwd=ROOT,
                       env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')})
        archive = stage / f'{NAME}.zip'
        make_zip(stage / EXE, archive, info)
        smoke_test(archive, stage / 'extracted')
        with archive.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        shutil.copyfile(archive, dist / archive.name)
        (dist / f'{archive.name}.sha256').write_text(f'{digest}  {archive.name}\n', encoding='ascii')
        (dist / f'{NAME}.build-info.txt').write_text(info, encoding='utf-8')
        print(f'Windows package verified: {archive.name} (SHA-256 {digest})')


if __name__ == '__main__':
    main()
