"""Exercise CoreAudio metadata and listener lifetime without changing routes."""
from unittest.mock import Mock

import pytest

from doppelvoice.audio import mac_devices as devices


@pytest.mark.parametrize('transport,terminal,safe', [
    (b'blue', b'hdph', True),    # EDIFIER W280NB Pro
    (b'blue', b'spkr', False),   # Bluetooth speaker, even with the same display name
    (b'blea', b'unkn', False),
    (b'bltn', b'\0\0\x03\x01', False),
    (b'usb ', b'\0\0\x03\x02', True),
    (b'virt', b'hdph', False),
])
def test_terminal_not_brand_or_transport_determines_headphones(monkeypatch, transport, terminal, safe):
    monkeypatch.setattr(devices, '_ca', Mock())
    monkeypatch.setattr(devices, '_name', lambda _: 'EDIFIER W280NB Pro')
    values = {(1, b'dOut'): 200, (200, b'tran'): devices._code(transport),
              (301, b'term'): devices._code(terminal)}
    monkeypatch.setattr(devices, '_number', lambda device, key: values[device, key])

    def streams(obj, key, result, scope):
        assert (obj, key, scope) == (200, b'stm#', b'outp')
        result[0] = 301
        return 4

    monkeypatch.setattr(devices, '_read', streams)
    assert devices.default_output() == ('EDIFIER W280NB Pro', safe)


def test_disconnected_or_changing_default_fails_closed(monkeypatch):
    monkeypatch.setattr(devices, '_ca', Mock())
    monkeypatch.setattr(devices, '_number', Mock(side_effect=[0, 200, 201]))
    monkeypatch.setattr(devices, '_name', lambda _: 'Headphones')
    monkeypatch.setattr(devices, '_headphones', lambda _: True)
    assert devices.default_output() == ('', False)
    assert devices.default_output() == ('', False)


def test_watcher_debounces_events_and_ignores_late_callbacks(monkeypatch):
    api = Mock()
    api.AudioObjectAddPropertyListener.return_value = 0
    monkeypatch.setattr(devices, '_ca', api)
    clock = Mock(return_value=10.)
    monkeypatch.setattr(devices, 'time', Mock(monotonic=clock))
    watcher = devices.DeviceWatcher()
    assert watcher.start() and watcher.start() and not watcher.consume()
    subscriptions = api.AudioObjectAddPropertyListener.call_args_list
    assert [item.args[1]._obj[0] for item in subscriptions] == [devices._code(key) for key in (b'dev#', b'dOut', b'dIn ')]
    _, _, callback, token = subscriptions[0].args
    assert callback(1, 1, None, token) == 0
    clock.return_value = 10.2
    callback(1, 1, None, token)
    clock.return_value = 10.4
    assert not watcher.consume()
    clock.return_value = 10.6
    assert watcher.consume() and not watcher.consume()
    watcher.close()
    watcher.close()
    assert api.AudioObjectRemovePropertyListener.call_count == 3
    assert watcher.start()
    callback(1, 1, None, token)
    clock.return_value = 11.
    assert not watcher.consume()
    watcher.close()


def test_watcher_rolls_back_partial_registration(monkeypatch):
    api = Mock()
    api.AudioObjectAddPropertyListener.side_effect = [0, 1]
    monkeypatch.setattr(devices, '_ca', api)
    watcher = devices.DeviceWatcher()
    assert not watcher.start()
    watcher.close()
    api.AudioObjectRemovePropertyListener.assert_called_once()
