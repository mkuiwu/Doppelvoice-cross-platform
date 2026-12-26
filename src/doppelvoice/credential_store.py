"""Authenticated, local-only credentials for the Mac menu-bar app.

The master key lives beside the ciphertext: this protects a file shared in
isolation, not against other processes running as the same user.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
import fcntl
import json
import os
from pathlib import Path
import secrets
import stat
import tempfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from doppelvoice.config import Credentials, PROVIDERS

_HEADER = b'Doppelvoice.credentials.v1\0'
_NONCE = 12
_LIMIT = 128 * 1024
MASTER_KEY_FILENAME = '.master.key'
CREDENTIALS_FILENAME = 'credentials.enc'
VALID_SLOTS = frozenset(prefix + p for p in PROVIDERS for prefix in ('', 'meeting:'))


class CredentialStoreError(ValueError):
    """Only display-safe errors should reach the settings window."""


def _validate(slot, value):
    if slot not in VALID_SLOTS:
        raise CredentialStoreError('未知的凭据类型。')
    if not isinstance(value, Credentials) or value.provider != slot.split(':')[-1]:
        raise CredentialStoreError('密钥与服务商不匹配。')
    if not all(isinstance(v, str) for v in asdict(value).values()):
        raise CredentialStoreError('密钥配置格式错误。')


def _check_file(info):
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
        raise CredentialStoreError('凭据文件不安全，请检查链接和权限。')


def _read(path: Path) -> bytes | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, 'rb') as stream:
        _check_file(os.fstat(fd))
        os.fchmod(fd, 0o600)
        data = stream.read(_LIMIT + 1)
    if len(data) > _LIMIT:
        raise CredentialStoreError('凭据文件过大，请检查本地存储。')
    return data


def _write(path: Path, data: bytes):
    # Nothing on disk, including the temporary file, ever contains plaintext API keys.
    if len(data) > _LIMIT:
        raise CredentialStoreError('凭据数据过大，未保存。')
    fd, temp = tempfile.mkstemp(prefix='.dv-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            os.fchmod(fd, 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(fd)
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


class CredentialStore:
    def __init__(self, directory: Path | None = None):
        self.directory = Path(directory) if directory is not None else (
            Path.home() / 'Library/Application Support/Doppelvoice')
        self.master_key_path = self.directory / MASTER_KEY_FILENAME
        self.credentials_path = self.directory / CREDENTIALS_FILENAME

    @contextmanager
    def _locked(self):
        try:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            info = self.directory.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
                raise CredentialStoreError('本机凭据目录不安全。')
            self.directory.chmod(0o700)
            fd = os.open(self.directory / '.credentials.lock',
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            try:
                _check_file(os.fstat(fd))
                os.fchmod(fd, 0o600)
                fcntl.flock(fd, fcntl.LOCK_EX)
                yield
            finally:
                os.close(fd)
        except OSError:
            raise CredentialStoreError('无法访问本机凭据，请检查文件权限和磁盘空间。') from None

    def _read_entries(self):
        key = _read(self.master_key_path)
        data = _read(self.credentials_path)
        if key is None and data is None:
            return None, {}
        if key is None or len(key) != 32:
            raise CredentialStoreError('本机主密钥缺失或损坏，请恢复备份或重置。')
        if data is None or not data.startswith(_HEADER):
            raise CredentialStoreError('本机凭据文件缺失或版本不匹配，请恢复备份或重置。')
        split = len(_HEADER) + _NONCE
        try:
            plain = AESGCM(key).decrypt(data[len(_HEADER):split], data[split:], _HEADER)
            values = json.loads(plain)
            if not isinstance(values, dict):
                raise ValueError
            entries = {slot: Credentials(**fields) for slot, fields in values.items()}
            for slot, value in entries.items():
                _validate(slot, value)
            return key, entries
        except (InvalidTag, TypeError, ValueError, RecursionError):
            raise CredentialStoreError('本机凭据无法解密，请恢复备份或重置。') from None

    def load(self) -> dict[str, Credentials]:
        with self._locked():
            return self._read_entries()[1]

    def update(self, changes: dict[str, Credentials | None]):
        """None deletes a slot. Empty credentials mask an old environment key."""
        with self._locked():
            key, entries = self._read_entries()
            for slot, value in changes.items():
                if value is None and slot in VALID_SLOTS:
                    entries.pop(slot, None)
                else:
                    _validate(slot, value)
                    entries[slot] = value
            if not changes or (key is None and not entries):
                return
            fresh = key is None
            if fresh:
                key = AESGCM.generate_key(bit_length=256)
            plain = json.dumps({s: asdict(c) for s, c in entries.items()}).encode('utf-8')
            nonce = secrets.token_bytes(_NONCE)
            data = _HEADER + nonce + AESGCM(key).encrypt(nonce, plain, _HEADER)
            if fresh:
                _write(self.master_key_path, key)
            try:
                _write(self.credentials_path, data)
            except (OSError, CredentialStoreError):
                if fresh:
                    self.master_key_path.unlink(missing_ok=True)
                raise

    def reset(self):
        """Only after explicit user confirmation. Never reset on a failed read."""
        with self._locked():
            paths = (self.credentials_path, self.master_key_path)
            for path in paths:
                try:
                    _check_file(path.lstat())
                except FileNotFoundError:
                    continue
            for path in paths:
                path.unlink(missing_ok=True)
