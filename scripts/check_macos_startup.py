"""Check the packaged CLI before archiving. No user configuration or GUI launch."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def verify(bundle):
    executable = bundle.resolve() / 'Contents/MacOS/Doppelvoice'
    sandbox = ['/usr/bin/sandbox-exec', '-p', '(version 1)(allow default)(deny process-fork)']
    with tempfile.TemporaryDirectory(prefix='dv-startup-') as home:
        env = {'HOME': home, 'CFFIXED_USER_HOME': home, 'PATH': '/usr/bin:/bin', 'TMPDIR': home}
        data = Path(home) / 'Library/Application Support/Doppelvoice'

        def check(command, expected=0):
            result = subprocess.run([*sandbox, *command], env=env, cwd=home,
                                    stdin=subprocess.DEVNULL, timeout=15)
            if result.returncode != expected:
                raise RuntimeError(f'Unexpected startup check status {result.returncode}, expected {expected}')

        # Refuse to run any bundle probe unless the OS prevents spawning descendants.
        check([sys.executable, '-c', '''
import subprocess
try:
    subprocess.run(['/usr/bin/true'])
except PermissionError:
    raise SystemExit(0)
raise SystemExit(1)
'''])
        print('OS child-process restriction verified', flush=True)
        data.mkdir(parents=True)
        with (data / 'instance.lock').open('ab') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            check([executable, '--check-startup'], 75)
        if (data / 'logs').exists():
            raise RuntimeError('Duplicate instance initialized logging')
        print('Duplicate exited before logging', flush=True)
        # Frozen CPython runs isolated, without site or bytecode writes. The
        # PyInstaller helper hook checks these flags before dispatching -c.
        check([executable, '-B', '-S', '-I', '-c', 'from multiprocessing.resource_tracker import main;main(0)'])
        check([executable, '-c', 'unrecognized helper'], 64)
        if (data / 'logs').exists():
            raise RuntimeError('Helper reached application logging')
        print('Resource tracker and unknown helper diverted', flush=True)
        for _ in range(2):
            check([executable, '--check-startup'])
        if sum(p.read_text().count('Startup check passed') for p in (data / 'logs').glob('*.log')) != 2:
            raise RuntimeError('Packaged startup did not reach both checkpoints')
        print('Two clean packaged imports, log writes and lock releases', flush=True)


if __name__ == '__main__':
    verify(Path(sys.argv[1]))
