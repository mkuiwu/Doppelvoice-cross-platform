"""Qwen LiveTranslate 协议回放；只使用模拟 WebSocket，不连接网络或设备。"""
import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from websockets.exceptions import InvalidStatus

from doppelvoice.config import AppConfig, AudioConfig, Credentials, QWEN_MODEL
from doppelvoice.engine import qwen
from doppelvoice.engine.usage import TokenUsage


@pytest.fixture
def cfg():
    return AppConfig(Credentials(provider='qwen', api_key='fake-key', workspace='ws-demo'),
                     audio=AudioConfig(output_format='pcm', output_sample_rate=24000))


@pytest.fixture
def dial(monkeypatch):
    dial = AsyncMock(return_value=AsyncMock())
    monkeypatch.setattr(qwen, '_DirectConnect', dial)
    return dial


def _replay(dial, *events):
    frames = [{'type': 'session.created'}, {'type': 'session.updated', 'session': {'model': QWEN_MODEL}},
              *events, {'type': 'session.finished'}]
    dial.return_value.recv.side_effect = [json.dumps(frame) for frame in frames]


def _response(audio_in, text, audio_out, status='completed'):
    return {'type': 'response.done', 'response': {'status': status, 'usage': {
        'input_tokens_details': {'text_tokens': 20, 'audio_tokens': audio_in},
        'output_tokens_details': {'text_tokens': text, 'audio_tokens': audio_out},
    }}}


def test_stream_pcm_subtitles_usage_and_tail(cfg, dial):
    source = 'conversation.item.input_audio_transcription'
    _replay(dial,
            {'type': source + '.delta', 'delta': '你', 'item_id': '1'},
            {'type': source + '.delta', 'delta': '再', 'item_id': '2'},
            {'type': source + '.delta', 'delta': '好', 'item_id': '1'},
            {'type': source + '.completed', 'transcript': '你好！', 'item_id': '1'},
            {'type': 'response.audio_transcript.delta', 'delta': 'Hi'},
            {'type': 'response.audio_transcript.delta', 'delta': ' there'},
            {'type': 'response.audio_transcript.done', 'transcript': 'Hi there!'},
            {'type': 'response.audio.delta', 'delta': 'AQI='},
            _response(27, 2, 7), _response(27, 2, 7), _response(12, 1, 3),
            _response(-1, 3, 19), _response(37, 6, 28),
            {'type': 'response.audio.delta', 'delta': 'AwQ='})

    async def run():
        client = qwen.QwenClient(cfg)
        # GUI 切换服务商不会影响已经创建的会话。
        cfg.credentials = Credentials(api_key='different')
        await client.connect()
        with pytest.raises(RuntimeError):
            await client.send_audio(b'\x01\x02')
        await client.start_session()
        await client.send_audio(b'\x01\x02')
        await client.finish_session()
        await client.finish_session()
        events = [ev async for ev in client.iter_events()]
        await client.close()
        await client.close()
        return events

    events = asyncio.run(run())
    assert dial.await_args.args == (f'wss://ws-demo.cn-beijing.maas.aliyuncs.com/api-ws/v1/realtime?model={QWEN_MODEL}',)
    assert dial.await_args.kwargs['additional_headers'] == {'Authorization': 'Bearer fake-key'}
    assert dial.await_args.kwargs['open_timeout'] == cfg.network.connect_timeout_s
    update, audio, finish = [json.loads(call.args[0]) for call in dial.return_value.send.await_args_list]
    assert update['type'] == 'session.update'
    session = update['session']
    assert session['audio']['input']['format'] == {'type': 'pcm', 'sample_rate': 16000}
    assert session['audio']['output']['voice'] == 'default'
    assert session['enable_voice_clone'] and session['voice_clone_options'] == {'frequency': 'once'}
    assert session['translation'] == {'language': 'en'} and session['output_modalities'] == ['text', 'audio']
    assert audio == {'type': 'input_audio_buffer.append', 'audio': 'AQI='}
    assert finish == {'type': 'session.finish'}
    assert [e.text for e in events if e.kind == 'source_text'] == ['你', '再', '你好', '你好！']
    assert [e.text for e in events if e.kind == 'target_text'] == ['Hi', 'Hi there', 'Hi there!']
    assert [e.text for e in events if e.is_definite] == ['你好！', 'Hi there!']
    assert [e.audio for e in events if e.kind == 'audio'] == [b'\x01\x02', b'\x03\x04']
    assert [e.usage for e in events if e.kind == 'usage'] == [TokenUsage(27, 2, 7), TokenUsage(10, 4, 21)]
    assert events[-1].kind == 'session_finished'
    dial.return_value.close.assert_awaited_once()


def test_singapore_text_only_error_and_partial_usage(cfg, dial):
    cfg.credentials = replace(cfg.credentials, region='ap-southeast-1')
    cfg.translation = replace(cfg.translation, mode='s2t', target_language='zh')
    _replay(dial, {'type': 'response.text.delta', 'delta': '好'},
            {'type': 'response.text.done', 'text': '好的'},
            {'type': 'response.done', 'response': {'usage': {}}}, _response(10, 3, 0, 'failed'))

    async def run():
        client = qwen.QwenClient(cfg)
        await client.connect()
        await client.start_session()
        return [ev async for ev in client.iter_events()]

    events = asyncio.run(run())
    assert 'ws-demo.ap-southeast-1.maas.aliyuncs.com/' in dial.await_args.args[0]
    session = json.loads(dial.return_value.send.await_args.args[0])['session']
    assert session['output_modalities'] == ['text'] and 'enable_voice_clone' not in session
    assert events[1].text == '好的' and events[1].is_definite
    assert events[-2].usage == TokenUsage(10, 3, 0) and events[-1].kind == 'error'


@pytest.mark.parametrize('changes', [dict(provider='doubao'), dict(region='unknown'), dict(workspace=''),
                                     dict(workspace='example.org/path'), dict(workspace='a@b'),
                                     dict(api_key=''), dict(api_key='bad\r\nkey'), dict(app_key='other'),
                                     dict(qwen_model=QWEN_MODEL + '&key=other')])
def test_reject_wrong_credentials_or_endpoint_before_connect(cfg, dial, changes):
    cfg.credentials = replace(cfg.credentials, **changes)
    with pytest.raises(ValueError):
        asyncio.run(qwen.QwenClient(cfg).connect())
    dial.assert_not_called()


def test_incompatible_audio_or_language(cfg, dial):
    cfg.translation = replace(cfg.translation, target_language='zhen')
    with pytest.raises(ValueError, match='语种'):
        asyncio.run(qwen.QwenClient(cfg).connect())
    cfg.translation = replace(cfg.translation, target_language='en')
    cfg.audio = AudioConfig()
    with pytest.raises(ValueError, match='PCM'):
        asyncio.run(qwen.QwenClient(cfg).connect())
    dial.assert_not_called()


def test_reject_bad_auth_or_setup_without_echoing_server_content(cfg, dial):
    client = qwen.QwenClient(cfg)
    dial.side_effect = InvalidStatus(SimpleNamespace(status_code=403))
    with pytest.raises(ValueError, match='403'):
        asyncio.run(client.connect())
    dial.side_effect = None
    dial.return_value.recv.side_effect = [json.dumps({'type': 'session.created'}),
                                         json.dumps({'type': 'error', 'error': {'message': 'fake-key'}})]
    asyncio.run(client.connect())
    with pytest.raises(ValueError, match='session.updated') as failure:
        asyncio.run(client.start_session())
    assert 'fake-key' not in str(failure.value)


def test_initial_handshake_timeout(cfg, dial):
    cfg.network = replace(cfg.network, session_timeout_s=.01)
    dial.return_value.recv.side_effect = asyncio.Event().wait

    async def run():
        client = qwen.QwenClient(cfg)
        await client.connect()
        with pytest.raises(asyncio.TimeoutError):
            await client.start_session()
        await client.close()

    asyncio.run(run())
    dial.return_value.send.assert_not_awaited()


def test_redirect_not_followed():
    redirect = InvalidStatus(SimpleNamespace(status_code=302, headers={'Location': 'wss://example.org'}))
    assert qwen._DirectConnect('wss://example.net').process_redirect(redirect) is redirect


def test_no_speech_finish_and_server_error(cfg, dial):
    async def run():
        client = qwen.QwenClient(cfg)
        await client.connect()
        await client.start_session()
        await client.finish_session()
        return [ev async for ev in client.iter_events()]

    _replay(dial)
    assert [ev.kind for ev in asyncio.run(run())] == ['session_finished']
    _replay(dial, {'type': 'error', 'error': {'message': 'fake-key'}})
    events = asyncio.run(run())
    assert [ev.kind for ev in events] == ['error'] and 'fake-key' not in events[0].message
