"""离线测试：仅使用合成的环境变量和模拟的 WebSocket。"""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from doppelvoice.config import AppConfig, Credentials
from doppelvoice.engine.doubao import DoubaoClient
from doppelvoice.utils.log import safe_error_message


@pytest.fixture
def env(monkeypatch):
    values = {}
    monkeypatch.setattr("doppelvoice.config.load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setattr("doppelvoice.config.os", SimpleNamespace(getenv=values.get))
    return values


def _connect_headers(monkeypatch, credentials):
    connect = AsyncMock()
    monkeypatch.setattr("doppelvoice.engine.doubao.websockets.connect", connect)
    client = DoubaoClient(AppConfig(credentials=credentials))
    asyncio.run(client.connect())
    headers = dict(connect.await_args.kwargs["additional_headers"])
    assert headers.pop("X-Api-Connect-Id") == client.connection_id
    assert headers.pop("X-Control-Require-Usage-Tokens-Return") == "*"
    return headers


def test_single_key_takes_precedence(env, monkeypatch):
    env.update(DOUBAO_API_KEY="  fake-new  ", DOUBAO_APP_KEY="fake-app",
               DOUBAO_ACCESS_KEY="fake-access", DOUBAO_RESOURCE_ID="test-resource")
    cred = Credentials.from_env()
    assert cred == Credentials(api_key="fake-new", resource_id="test-resource")
    assert _connect_headers(monkeypatch, cred) == {
        "X-Api-Key": "fake-new", "X-Api-Resource-Id": "test-resource",
    }


def test_blank_single_key_uses_legacy_pair(env, monkeypatch):
    env.update(DOUBAO_API_KEY="  ", DOUBAO_APP_KEY="fake-app", DOUBAO_ACCESS_KEY="fake-access")
    cred = Credentials.from_env()
    assert cred == Credentials("fake-app", "fake-access", "volc.service_type.10053")
    assert _connect_headers(monkeypatch, cred) == {
        "X-Api-App-Key": "fake-app", "X-Api-Access-Key": "fake-access",
        "X-Api-Resource-Id": "volc.service_type.10053",
    }


@pytest.mark.parametrize("partial", [{}, {"DOUBAO_APP_KEY": "fake-app"},
                                     {"DOUBAO_ACCESS_KEY": "fake-access"}])
def test_missing_credentials_fail_locally(env, partial):
    env.update(partial)
    with pytest.raises(RuntimeError, match="DOUBAO_API_KEY") as exc:
        Credentials.from_env()
    assert "fake-" not in str(exc.value)


def test_secrets_hidden_from_repr_and_errors():
    cred = Credentials("fake-app", "fake-access", api_key="fake-new")
    assert "fake-" not in repr(AppConfig(credentials=cred))
    for message in ("DOUBAO_API_KEY=fake-new", "X-Api-Key: fake-new", "{'X-Api-Key': 'fake-new'}"):
        assert "fake-new" not in safe_error_message(RuntimeError(message))


@pytest.mark.parametrize("platform, expected", [("darwin", "BlackHole 2ch"), ("win32", "CABLE Input")])
def test_platform_output_default_and_override(monkeypatch, env, platform, expected):
    env["DOUBAO_API_KEY"] = "fake-new"
    monkeypatch.setattr("doppelvoice.config.sys", SimpleNamespace(platform=platform))
    assert AppConfig.load().audio.output_device == expected
    env["OUTPUT_DEVICE"] = "explicit-device"
    assert AppConfig.load().audio.output_device == "explicit-device"
