import sys
from datetime import date, datetime, timedelta
from unittest.mock import Mock

import pytest


pytestmark = pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit-only test')


def test_mac_usage_window_can_reopen_without_rebuilding_objects(tmp_path):
    import AppKit as A
    import objc

    from doppelvoice.gui.mac_usage_window import MacUsageWindowController
    from doppelvoice.gui.usage_history import UsageLedger, new_record

    A.NSApplication.sharedApplication()
    ledger = UsageLedger(tmp_path / 'synthetic.json')
    ledger.record(new_record(mode='translation', status='no_output', sent_bytes=160000,
                             recorded_seconds=5, cost=.0025, estimated_cost=.0025))
    ledger.record(new_record(mode='translation', status='success', recorded_seconds=12,
                             sent_bytes=384000, received_bytes=100, output_seconds=10,
                             provider='qwen', cost=.02336, reported=True))
    for _ in range(2):
        with objc.autorelease_pool():
            controller = MacUsageWindowController.alloc().init()
            controller.build(ledger)
            window = controller.window
            assert not window.isReleasedWhenClosed()
        # No activation, no microphone, no real credentials. Drain the ObjC pool after each close.
        for _ in range(3):
            with objc.autorelease_pool():
                controller.refresh_view()
                assert controller.window is window and not window.isVisible()
                assert controller.cards[0][0].stringValue() == '¥0.02586'
                assert controller.cards[3][0].stringValue() == '¥0.00250'
                assert '成功' in controller.status.stringValue()
                assert controller.amount.stringValue() == '¥0.02336'
                assert controller.chart.amounts[-1] == pytest.approx(.02586)
                view = controller.canvas
                bounds = view.bounds()
                rep = view.bitmapImageRepForCachingDisplayInRect_(bounds)
                view.cacheDisplayInRect_toBitmapImageRep_(bounds, rep)
                assert rep.pixelsWide() > 0
                button = controller.row_views[1][0]
                center = (button.bounds().size.width / 2, button.bounds().size.height / 2)
                assert view.hitTest_(button.convertPoint_toView_(center, view.superview())) is button
                button.performClick_(None)
                assert '未输出' in controller.status.stringValue()
                assert controller.amount.stringValue() == '¥0.00250'
                assert controller.steps[2][0].stringValue() == '未收到译音'
                assert controller.steps[3][0].stringValue() == '没有可播放的音频'
                window.close()


def test_filter_paging_and_failure_clear_stale_details(tmp_path):
    import AppKit as A
    from doppelvoice.gui.mac_usage_window import MacUsageWindowController
    from doppelvoice.gui.usage_history import UsageLedger, new_record

    A.NSApplication.sharedApplication()
    ledger = UsageLedger(tmp_path / 'test.json')
    dashboard = MacUsageWindowController.alloc().init()
    dashboard.build(ledger)
    assert not dashboard.empty.isHidden() and dashboard.amount.isHidden()
    for _ in range(5):
        ledger.record(new_record(mode='raw', raw_seconds=3, status='success'))
    ledger.record(new_record(mode='translation', status='error', error='Test error'))
    dashboard.refresh_(None)
    assert dashboard.note.stringValue() == 'Test error'
    assert dashboard.amount.stringValue() == '—'
    assert '未计入 1 笔' in dashboard.cards[2][1].stringValue()
    dashboard.pageChanged_(dashboard.next)
    assert dashboard.page_label.stringValue() == '5–6 / 6 条'
    assert dashboard.amount.stringValue() == '免费'
    assert not dashboard.next.isEnabled() and dashboard.prev.isEnabled()
    dashboard.pageChanged_(dashboard.prev)
    assert dashboard.selected_index == 0
    dashboard.ledger = Mock()
    dashboard.ledger.records.side_effect = OSError('unavailable')
    dashboard.refresh_view()
    assert dashboard.amount.isHidden() and not dashboard.chart.amounts
    assert '读取账本失败' in dashboard.empty.stringValue()
    dashboard.ledger = ledger
    dashboard.refresh_view()
    assert dashboard.selected_index == 0 and not dashboard.amount.isHidden()
    dashboard.window.close()


def test_calendar_ranges_and_chart_respect_currency_and_unknown_costs():
    from doppelvoice.gui.mac_usage_window import _snapshot
    from doppelvoice.gui.usage_history import new_record

    today = date(2026, 12, 25)
    def run(days_ago, value, currency='CNY'):
        dt = datetime.combine(today - timedelta(days=days_ago), datetime.min.time())
        return new_record(mode='translation', status='success', started_at=dt.isoformat(),
                          currency=currency, cost=value, reported=bool(value))

    history = [run(30, .5), run(7, .4), run(6, .1), run(1, .2), run(0, .3), run(0, 10, 'USD'), run(0, 0)]
    for period, expected in enumerate((.3, .6, 1, 1.5)):
        rows, ticks, values = _snapshot(history, period, today)
        assert len(ticks) == len(values) <= 7
        assert sum(values) == pytest.approx(expected)
        assert rows[0][1].cost_unknown
    assert _snapshot(history, 1, today)[2] == [.1, 0, 0, 0, 0, .2, .3]
    assert _snapshot(history[-2:], 1, today)[2] == []


def test_legacy_playback_and_caption_timeout_show_distinct_results_and_bills(tmp_path):
    import AppKit as A
    from doppelvoice.gui.mac_usage_window import MacUsageWindowController
    from doppelvoice.gui.usage_history import RunRecord, UsageLedger, new_record

    A.NSApplication.sharedApplication()
    ledger = UsageLedger(tmp_path / 'synthetic.json')
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    ledger.record(new_record(mode='captions', status='error', started_at=now, sent_bytes=32000,
                             error='会议字幕等待译文超时', cost=.001, estimated_cost=.001))
    ledger.record(RunRecord.from_dict(dict(mode='translation', status='error', started_at=now,
                                          error='译音播放缓存溢出', cost=.002, reported=True,
                                          output_audio_tokens=10)))
    dashboard = MacUsageWindowController.alloc().init()
    dashboard.build(ledger)
    try:
        assert '播放失败' in dashboard.status.stringValue()
        assert '播放失败' in dashboard.row_views[0][1][2].stringValue()
        assert dashboard.steps[2][0].stringValue() == '已收到译音'
        assert dashboard.steps[3][0].stringValue() == '本地播放失败'
        assert '仍可能计费' in dashboard.note.stringValue()
        assert dashboard.amount.stringValue() == '¥0.00200'
        assert dashboard.bill[2][1].stringValue() == '10 tokens'
        assert dashboard.bill[-1][1].stringValue() == '按回报折算'
        dashboard.row_views[1][0].performClick_(None)
        assert '译文超时' in dashboard.status.stringValue()
        assert dashboard.steps[2][0].stringValue() == '译文超时'
        assert dashboard.steps[3][0].stringValue() == '仅文字输出'
        assert dashboard.bill[-1][1].stringValue() == '按时长估算'
        assert dashboard.cards[0][0].stringValue() == '¥0.00300'
    finally:
        dashboard.window.close()
