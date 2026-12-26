import json
import sys
from datetime import datetime

import pytest

from doppelvoice.engine.pricing import estimate, price
from doppelvoice.engine.usage import TokenUsage
from doppelvoice.gui.usage_history import PROVIDER_FILTERS, RunRecord, UsageLedger, new_record


def test_usage_ledger_round_trip_and_summary(tmp_path):
    path = tmp_path / "logs" / "usage.json"
    ledger = UsageLedger(path)
    ledger.record(new_record(mode="translation", status="success", started_at="2026-12-24T10:00:00+08:00",
                             tokens=TokenUsage(10, 2, 3), cost=0.001, reported=True,
                             recorded_seconds=4, output_seconds=3))
    ledger.record(new_record(mode="raw", status="success", started_at="2026-12-24T11:00:00+08:00",
                             cost=0, raw_seconds=8))

    restored = UsageLedger(path)
    assert len(restored.records()) == 2
    summary = restored.summary("all")
    assert summary["runs"] == 2
    assert summary["translation_seconds"] == 4
    assert summary["raw_seconds"] == 8
    assert summary["confirmed_cost"] == 0.001


def test_usage_ledger_period_filter(tmp_path):
    ledger = UsageLedger(tmp_path / "usage.json")
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    ledger.record(RunRecord(started_at=now, mode="check", status="authenticated"))
    assert len(ledger.records("today")) == 1
    assert ledger.summary("today")["cost"] == 0


@pytest.mark.parametrize('provider, region, rates, ten_minutes', [
    ('doubao', '', (80, 80, 300), 4.80),
    ('doubao', 'cn-beijing', (80, 80, 300), 4.80),
    ('qwen', 'cn-beijing', (40, 100, 160), 1.368),
    ('qwen', 'ap-southeast-1', (54.688, 145.835, 218.752), 1.8703296),
])
def test_price_by_region_and_modality(provider, region, rates, ten_minutes):
    for tokens, expected in zip((TokenUsage(1e6, 0, 0), TokenUsage(0, 1e6, 0), TokenUsage(0, 0, 1e6)), rates):
        assert price(provider, region, tokens) == pytest.approx(expected)
    assert estimate(provider, region, 600, 600) == pytest.approx(ten_minutes)


def test_reject_unknown_cloud_rates():
    with pytest.raises(ValueError):
        price('qwen', 'unknown', TokenUsage(1, 2, 3))
    with pytest.raises(ValueError):
        estimate('unknown', 'cn-beijing', 1, 1)
    assert estimate('local', '', 3, 4) == 0


def test_default_ledger_is_isolated(tmp_path):
    assert UsageLedger().path == tmp_path / 'logs' / 'usage.json'


def test_legacy_and_multi_provider_history(tmp_path):
    path = tmp_path / 'legacy.json'
    start = '2026-12-24T10:00:00+08:00'
    legacy = [{'mode': mode, 'status': 'success', 'started_at': start} for mode in ['translation', 'raw']]
    path.write_text(json.dumps({'version': 1, 'records': legacy}), encoding='utf-8')
    ledger = UsageLedger(path)
    translation, raw = ledger.records()
    assert translation.provider == 'doubao' and translation.currency == 'CNY'
    assert translation.cost_label == '—' and translation.cost_source == '未回报'
    assert raw.provider == 'local' and raw.cost_source == '本地'
    ledger.record(new_record(mode='translation', status='success', started_at=start, provider='qwen',
                             model='qwen3.8-livetranslate-flash-realtime', region='ap-southeast-1',
                             tokens=TokenUsage(10, 20, 30), cost=.011, reported=True))
    ledger.record(new_record(mode='translation', status='no_output', started_at=start,
                             cost=.001, estimated_cost=.001))
    restored = UsageLedger(path)
    [qwen] = restored.records(provider='qwen')
    assert qwen.service_label == '千问 · qwen3.8-livetranslate-flash-realtime · 新加坡'
    assert qwen.cost_label == '¥0.01100'
    assert restored.summary(provider='qwen')['confirmed_cost'] == .011
    assert restored.summary(provider='doubao')['estimated_cost'] == .001
    assert restored.summary(provider='local')['runs'] == 1
    assert restored.summary()['unknown_runs'] == 1
    assert restored.summary()['cost'] == pytest.approx(.012)
    assert restored.daily_totals('all', 'qwen') == [('2026-12-24', .011)]


def test_distinct_currencies_and_reported_zero():
    ledger = UsageLedger()
    usd = new_record(mode='translation', status='success', provider='other', currency='USD', cost=1, reported=True)
    zero = new_record(mode='translation', status='success', reported=True)
    ledger.record(usd)
    ledger.record(zero)
    assert ledger.summary()['cost'] == 0
    assert ledger.summary(currency='USD')['cost'] == 1
    assert zero.cost_label == '¥0.00000' and not zero.cost_unknown
    assert usd.cost_label == 'USD 1.00000'


@pytest.mark.parametrize('mode,error,expected', [
    ('translation', '连接翻译服务超时', '连接超时'),
    ('translation', '千问握手失败（HTTP 402）', '握手失败'),
    ('translation', '发送音频超时', '发送超时'),
    ('translation', '音频已发送，等待翻译结果超时，未自动重传。', '结果超时'),
    ('translation', '等待译音超时', '译音超时'),
    ('translation', '等待会话结束超时', '收尾超时'),
    ('translation', '会话收尾超过总时限，已停止；部分结果可能不完整。', '收尾超时'),
    ('translation', '等待译音播放完成超时', '播放失败'),
    ('translation', '译音解码失败', '解码失败'),
    ('translation', '同传会话超时，请检查网络和音频设备', '会话超时'),
    ('translation', '麦克风未返回音频帧，请检查输入设备或权限', '采集失败'),
    ('captions', '会议字幕握手超时', '握手超时'),
    ('captions', '应用音频采集失败', '采集失败'),
    ('captions', '会议字幕服务返回错误', '云端失败'),
    ('captions', '千问翻译未完成：请检查账户余额、计费状态和可用配额', '云端失败'),
    ('captions', '会议字幕等待译文超时', '译文超时'),
    ('captions', '会议字幕收尾超时', '收尾超时'),
])
def test_failure_stage_preserves_original_error(mode, error, expected):
    row = new_record(mode=mode, status='error', error=error, received_bytes=10)
    assert row.failure_label == expected
    assert error in row.failure_message
    assert ('本地播放失败' in row.failure_message) == (expected == '播放失败')
    assert row.to_dict()['error'] == error and 'failure_label' not in row.to_dict()


def test_playback_before_return_does_not_claim_translated_audio():
    row = new_record(mode='translation', status='error', error='播放设备无法打开')
    assert row.failure_label == '播放失败' and not row.received_audio
    assert '已返回' not in row.failure_message


def test_press_error_shares_redacted_playback_diagnosis_and_retains_estimate(tmp_path, monkeypatch):
    from concurrent.futures import Future
    from unittest.mock import Mock

    from doppelvoice.config import AppConfig, Credentials
    from doppelvoice.gui import mac_session

    monkeypatch.setattr(mac_session, 'logger', Mock())
    ledger = UsageLedger(tmp_path / 'synthetic.json')
    ctrl = mac_session.PressController(ledger=ledger)
    try:
        ctrl._begin_run('translation', AppConfig(credentials=Credentials()))
        ctrl.mode = 'finishing'
        ctrl.stats.sent, ctrl.stats.received, ctrl.stats.decoded_seconds = 32000, 48000, 1.0
        ctrl._future = Future()
        ctrl._future.set_exception(RuntimeError('译音播放异常 token=fake-secret'))
        ctrl.poll()
        [row] = UsageLedger(ledger.path).records()
        assert row.status == 'error' and row.output_seconds == 1.0
        assert row.cost == row.estimated_cost > 0 and row.cost_source == '按时长估算'
        assert ctrl.error == ctrl.message == row.failure_message
        assert '译音已返回' in ctrl.error and '本地播放失败' in ctrl.error
        assert 'fake-secret' not in ctrl.error + row.error
    finally:
        ctrl.close()


def test_default_retention_and_explicit_limit(tmp_path):
    path = tmp_path / 'history.json'
    row = {'mode': 'translation', 'status': 'success', 'started_at': '2026-12-24T14:00:00+08:00', 'cost': 1}
    path.write_text(json.dumps([row] * 2001), encoding='utf-8')
    ledger = UsageLedger(path)
    ledger.record(new_record(mode='raw', status='success'))
    assert UsageLedger(path).summary()['cost'] == 2001
    limited = UsageLedger(path, max_records=2)
    assert limited.summary()['cost'] == 1
    limited.record(new_record(mode='selfcheck', status='success'))
    assert [r.mode for r in UsageLedger(path).records()] == ['raw', 'selfcheck']


@pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit-only test')
def test_mac_provider_filter_without_showing_window(tmp_path):
    import AppKit as A
    from doppelvoice.gui.mac_usage_window import MacUsageWindowController

    A.NSApplication.sharedApplication()
    ledger = UsageLedger(tmp_path / 'filtered.json')
    ledger.record(new_record(mode='raw', status='success'))
    ledger.record(new_record(mode='translation', status='error', provider='qwen', model='test-model'))
    controller = MacUsageWindowController.alloc().init()
    controller.build(ledger)
    controller.provider.selectItemAtIndex_(list(PROVIDER_FILTERS).index('qwen'))
    controller.refresh_(None)
    assert controller.cards[2][0].stringValue() == '1 次'
    assert controller.cards[0][0].stringValue() == '—'
    assert controller.title.toolTip() == '千问 · test-model'
    assert controller.bill[-1][1].stringValue() == '未回报'
    assert controller.row_views[1][0].isHidden()
    assert not controller.window.isVisible()
    controller.window.close()
