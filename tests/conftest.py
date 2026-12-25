"""Default GUI ledgers must never read or write the user's run history in tests."""

import pytest


@pytest.fixture(autouse=True)
def isolate_usage_history(monkeypatch, tmp_path):
    from doppelvoice.gui import usage_history

    monkeypatch.setattr(usage_history, 'PROJECT_ROOT', tmp_path)
