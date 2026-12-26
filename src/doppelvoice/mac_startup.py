"""Single-instance gate. Keep imports limited to the standard library."""
import fcntl
from contextlib import contextmanager
from pathlib import Path


def data_directory():
    return Path.home() / 'Library/Application Support/Doppelvoice'


@contextmanager
def instance_lock():
    data = data_directory()
    data.mkdir(parents=True, exist_ok=True)
    # Never unlink the lock: concurrent launches must always lock the same inode.
    with (data / 'instance.lock').open('ab') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
