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
