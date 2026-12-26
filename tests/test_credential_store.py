"""CredentialStore 的离线安全回归测试。"""

from __future__ import annotations

import os
import pytest

pytest.importorskip('fcntl')
pytest.importorskip('cryptography')

from doppelvoice.config import Credentials
from doppelvoice.credential_store import (
    CREDENTIALS_FILENAME,
    MASTER_KEY_FILENAME,
    CredentialStore,
    CredentialStoreError,
)


def _credentials(provider: str, api_key: str = "secret") -> Credentials:
    if provider == "qwen":
        return Credentials(
            provider="qwen",
            api_key=api_key,
            workspace="workspace-a",
            region="ap-southeast-1",
            qwen_model="qwen-test-model",
        )
    return Credentials(
        provider="doubao",
        api_key=api_key,
        resource_id="resource-test",
        region="cn-beijing",
    )


def test_round_trip_preserves_complete_entries_and_explicit_empty_key(tmp_path):
    store = CredentialStore(tmp_path / "vault")
    expected = {
        "doubao": _credentials("doubao"),
        "qwen": _credentials("qwen"),
        "meeting:doubao": _credentials("doubao", api_key=""),
    }

    store.update(expected)

    assert store.load() == expected
    assert (tmp_path / "vault" / MASTER_KEY_FILENAME).stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "vault" / CREDENTIALS_FILENAME).stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "vault").stat().st_mode & 0o777 == 0o700
    assert b"secret" not in (tmp_path / "vault" / CREDENTIALS_FILENAME).read_bytes()


def test_update_is_incremental_and_none_deletes_only_selected_slot(tmp_path):
    store = CredentialStore(tmp_path)
    store.update({"doubao": _credentials("doubao"), "qwen": _credentials("qwen")})

    store.update({"doubao": _credentials("doubao", "rotated"), "qwen": None})

    assert store.load() == {"doubao": _credentials("doubao", "rotated")}


def test_empty_store_load_and_delete_are_noops(tmp_path):
    store = CredentialStore(tmp_path / "vault")

    assert store.load() == {}
    store.update({"doubao": None})
    assert store.load() == {}
    assert not (tmp_path / "vault" / MASTER_KEY_FILENAME).exists()
    assert not (tmp_path / "vault" / CREDENTIALS_FILENAME).exists()


def test_invalid_slot_or_provider_does_not_initialize_storage(tmp_path):
    store = CredentialStore(tmp_path)

    with pytest.raises(CredentialStoreError):
        store.update({"other": _credentials("doubao")})
    with pytest.raises(CredentialStoreError):
        store.update({"doubao": _credentials("qwen")})

    assert not (tmp_path / MASTER_KEY_FILENAME).exists()
    assert not (tmp_path / CREDENTIALS_FILENAME).exists()


def test_missing_master_key_is_safe_and_does_not_overwrite_ciphertext(tmp_path):
    store = CredentialStore(tmp_path)
    store.update({"doubao": _credentials("doubao")})
    ciphertext = (tmp_path / CREDENTIALS_FILENAME).read_bytes()
    (tmp_path / MASTER_KEY_FILENAME).unlink()

    with pytest.raises(CredentialStoreError):
        store.load()
    with pytest.raises(CredentialStoreError):
        store.update({"doubao": _credentials("doubao", "new")})
    assert (tmp_path / CREDENTIALS_FILENAME).read_bytes() == ciphertext


def test_corrupted_ciphertext_is_safe_and_reset_is_explicit(tmp_path):
    store = CredentialStore(tmp_path)
    store.update({"doubao": _credentials("doubao")})
    ciphertext_path = tmp_path / CREDENTIALS_FILENAME
    original = ciphertext_path.read_bytes()
    ciphertext_path.write_bytes(original[:-1] + bytes([original[-1] ^ 0xFF]))

    with pytest.raises(CredentialStoreError):
        store.load()
    assert ciphertext_path.exists()

    store.reset()
    assert not ciphertext_path.exists()
    assert not (tmp_path / MASTER_KEY_FILENAME).exists()
    assert store.load() == {}


def test_fresh_nonce_and_stable_master_key(tmp_path):
    store = CredentialStore(tmp_path)
    store.update({"meeting:qwen": _credentials("qwen", "")})
    key = store.master_key_path.read_bytes()
    first = store.credentials_path.read_bytes()
    store.update({"meeting:qwen": _credentials("qwen", "")})
    assert len(key) == 32 and store.master_key_path.read_bytes() == key
    assert first != store.credentials_path.read_bytes()
    assert store.load()["meeting:qwen"].api_key == ""


def test_failed_replace_leaves_previous_data_intact(tmp_path, monkeypatch):
    store = CredentialStore(tmp_path)
    store.update({'doubao': _credentials('doubao')})
    previous_files = set(tmp_path.iterdir())
    def fail(*args):
        raise OSError('simulated disk error')
    monkeypatch.setattr(os, 'replace', fail)
    with pytest.raises(CredentialStoreError):
        store.update({'doubao': _credentials('doubao', 'replacement')})
    assert set(tmp_path.iterdir()) == previous_files
    assert store.load()['doubao'] == _credentials('doubao')


def test_symlinked_storage_file_is_rejected_without_following_link(tmp_path):
    store = CredentialStore(tmp_path)
    store.update({"doubao": _credentials("doubao")})
    target = tmp_path / "outside"
    target.write_bytes(b"do not touch")
    link = tmp_path / MASTER_KEY_FILENAME
    link.unlink()
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("当前文件系统不支持符号链接")

    with pytest.raises(CredentialStoreError):
        store.load()
    assert target.read_bytes() == b"do not touch"


def test_default_directory_matches_macos_application_support():
    from pathlib import Path

    assert CredentialStore().directory == Path.home() / "Library/Application Support/Doppelvoice"
