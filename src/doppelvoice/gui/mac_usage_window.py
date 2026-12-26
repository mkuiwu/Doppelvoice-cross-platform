"""AppKit usage dashboard. Views are owned for the lifetime of the main panel."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from math import fsum

import AppKit as A
import objc
from loguru import logger

from doppelvoice.gui.usage_history import PROVIDER_FILTERS, RunRecord, UsageLedger

_WIDTH, _HEIGHT = 1178, 672
_PAGE_SIZE = 4
_PERIODS = ('今天', '近 7 天', '本月', '全部')
_MODES = {'translation': '同声传译', 'captions': '会议字幕', 'raw': '原声直通', 'preview': '原声试听',
          'check': '测试连接', 'selfcheck': '录音自检', 'tone': '测试音'}
_STATUS = {'success': '成功', 'no_output': '未输出', 'cancelled': '已取消',
           'authenticated': '鉴权成功', 'error': '失败'}
_INK, _MUTED, _BLUE = 0x17243A, 0x64738A, 0x2765E7
_LINE, _WHITE, _SOFT = 0xE4E9F1, 0xFFFFFF, 0xF6F8FB
_GREEN, _AMBER, _RED = 0x008667, 0xA36512, 0xBB3D4A
_TINT = {_GREEN: 0xE6F8F1, _AMBER: 0xFFF3DA, _RED: 0xFFEDEA, _MUTED: 0xEDF1F6, _BLUE: 0xEEF5FF}


def _color(rgb):
    return A.NSColor.colorWithSRGBRed_green_blue_alpha_(
        (rgb >> 16) / 255, ((rgb >> 8) & 255) / 255, (rgb & 255) / 255, 1)


def _duration(seconds):
    if 0 < seconds < 1:
        return f'{seconds:.2f} 秒' if seconds >= .01 else '< 0.01 秒'
    mins, secs = divmod(round(seconds), 60)
    if mins >= 60:
        return f'{mins // 60} 时 {mins % 60} 分'
    return f'{mins} 分 {secs} 秒' if mins else f'{secs} 秒'


def _money(amount):
    return f'¥{amount:.5f}' if amount == 0 or amount >= .00001 else '< ¥0.00001'


def _snapshot(records, period, today):
    """Use one local-time snapshot for the list, cards and chart, including zero days."""
    start = (today, today - timedelta(days=6), today.replace(day=1), date.min)[period]
    rows = []
    for record in records:
        try:
            dt = datetime.fromisoformat(record.started_at).astimezone()
        except (TypeError, ValueError, OverflowError, OSError):
            continue
        if start <= dt.date() <= today:
            rows.append((dt, record))
    rows.reverse()  # newest first even on ties (timestamps are only precise to the second)
    rows.sort(key=lambda pair: pair[0], reverse=True)
    if not rows:
        return [], [], []
    if period == 3:
        start = rows[-1][0].date()
    days = (today - start).days + 1
    # One day: four-hour bins. Longer periods: at most seven contiguous date ranges.
    bins = 6 if days == 1 else min(7, days)
    amounts = [[] for _ in range(bins)]
    for dt, record in rows:
        if record.currency == 'CNY' and not record.cost_unknown:
            idx = dt.hour // 4 if days == 1 else (dt.date() - start).days * bins // days
            amounts[idx].append(record.cost)
    if days == 1:
        labels = [f'{4 * i:02}:00' for i in range(bins)]
    else:
        first_days = [start + timedelta(days=(i * days + bins - 1) // bins) for i in range(bins)]
        labels = [d.strftime('%y/%m/%d' if days > 365 else '%m/%d') for d in first_days]
    return rows, labels, [fsum(bucket) for bucket in amounts] if any(amounts) else []


def _status_color(row):
    return {'success': _GREEN, 'authenticated': _GREEN, 'no_output': _AMBER,
            'error': _RED}.get(row.status, _MUTED)


def _status_text(row):
    return '● ' + (row.failure_label or _STATUS.get(row.status, row.status))


def _steps(row: RunRecord):
    """Recorded/decoded audio is evidence of data, not proof of audible playback."""
    if row.mode == 'check':
        return [('鉴权通过' if row.status == 'authenticated' else '鉴权未完成',
                 row.provider_name, _status_color(row)), ('未开麦', '只检查连接，未提交音频', _MUTED)]
    if row.mode == 'tone':
        return [('发送测试音', row.output_device or '虚拟麦克风', _status_color(row))]
    captured = row.recorded_seconds or row.raw_seconds
    if row.mode == 'captions':
        return [('应用音频', row.input_device or '指定应用', _BLUE),
                ('音频已上传' if row.sent_bytes else '没有上传记录', _duration(captured),
                 _GREEN if row.sent_bytes else _MUTED),
                ('已收到字幕' if row.status == 'success' else row.failure_label or '字幕会话结束', row.service_label,
                 _status_color(row)), ('仅文字输出', '不播放译音，不使用麦克风', _BLUE)]
    steps = [('麦克风已采集' if captured else '没有采集记录',
              f'{_duration(captured)} · {row.input_device or "未记录输入设备"}', _GREEN if captured else _MUTED)]
    if row.provider == 'local':
        steps.append(('本地处理', '不上传音频', _GREEN))
    else:
        steps.append(('音频已上传' if row.sent_bytes else '没有上传记录',
                      row.service_label, _GREEN if row.sent_bytes else _MUTED))
        received = row.received_audio
        duration = _duration(row.output_seconds) if row.output_seconds else '未记录解码时长'
        steps.append(('已收到译音' if received else '未收到译音',
                      f'{duration} · {row.direction or "译音"}' if received else '未记录返回音频',
                      _GREEN if received else _AMBER))
    if row.failure_label == '播放失败':
        steps.append(('本地播放失败', row.output_device or '请检查输出设备', _RED))
    elif not row.output_seconds and row.mode == 'translation':
        steps.append(('没有可播放的音频', '未记录解码输出', _MUTED))
    else:
        steps.append(('输出设备', row.output_device or '未记录输出设备', _MUTED))
    return steps


def _note(row):
    if row.error:
        return row.failure_message, _RED
    if row.provider == 'local':
        return '仅本机处理，不产生翻译费用。', _BLUE
    if row.mode == 'check':
        return '仅检查连接，不代表翻译与播放成功。', _BLUE
    if row.cost_unknown:
        return '缺少用量和估算依据，本次费用未知，未计入合计。', _AMBER
    if row.status == 'no_output' and row.sent_bytes:
        if row.mode == 'captions':
            return '已上传应用音频，未收到字幕也可能计费。', _AMBER
        return '已上传音频，即使没有译音也可能计费。请尝试说一个完整短句。', _AMBER
    if row.estimated_cost:
        return '估算部分按音频时长计算，不含文本费用，实际扣费以账单为准。', _AMBER
    return '按服务商返回的用量折算标价，实际扣费以账单为准。', _BLUE


class DVUsageTrendView(A.NSView):
    """A small offscreen-safe AppKit chart; no Core Animation or CG object bridging."""
    @objc.python_method
    def update_data(self, labels, values):
        self.ticks = labels
        self.amounts = values
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        if not getattr(self, 'amounts', None):
            return
        width, height = self.bounds().size
        left, right, bottom, top = 75, width - 35, 26, height - 10
        maximum = max(self.amounts) * 1.12 or .03
        attrs = {A.NSFontAttributeName: A.NSFont.systemFontOfSize_(11),
                 A.NSForegroundColorAttributeName: _color(_MUTED)}
        line, fill = A.NSBezierPath.bezierPath(), A.NSBezierPath.bezierPath()
        fill.moveToPoint_((left, bottom))
        for i in range(4):
            y = bottom + (top - bottom) * i / 3
            _color(_LINE).setStroke()
            A.NSBezierPath.strokeLineFromPoint_toPoint_((left, y), (right, y))
            tick = f'¥{maximum * i / 3:.2f}' if maximum >= .03 else f'¥{maximum * i / 3:.5f}'
            A.NSString.stringWithString_(tick).drawAtPoint_withAttributes_((1, y - 7), attrs)
        points = []
        for i, (label, amount) in enumerate(zip(self.ticks, self.amounts)):
            x = left + (right - left) * i / max(1, len(self.ticks) - 1)
            text = A.NSString.stringWithString_(label)
            text.drawAtPoint_withAttributes_((x - text.sizeWithAttributes_(attrs).width / 2, 2), attrs)
            point = (x, bottom + (top - bottom) * amount / maximum)
            points.append(point)
            (line.lineToPoint_ if i else line.moveToPoint_)(point)
            fill.lineToPoint_(point)
        fill.lineToPoint_((right, bottom))
        fill.closePath()
        gradient = A.NSGradient.alloc().initWithStartingColor_endingColor_(
            _color(_BLUE).colorWithAlphaComponent_(.015), _color(_BLUE).colorWithAlphaComponent_(.2))
        gradient.drawInBezierPath_angle_(fill, 90)
        _color(_BLUE).setStroke()
        line.setLineWidth_(2.4)
        line.stroke()
        for x, y in points:
            circle = A.NSBezierPath.bezierPathWithOvalInRect_(((x - 4, y - 4), (8, 8)))
            _color(_WHITE).setFill()
            circle.fill()
            circle.setLineWidth_(2)
            circle.stroke()


class MacUsageWindowController(A.NSObject):
    @objc.python_method
    def build(self, ledger: UsageLedger) -> None:
        self.ledger = ledger
        screen = A.NSScreen.mainScreen()
        scale = 1.0
        if screen:
            available = screen.visibleFrame().size
            scale = min(1.0, (available.width - 20) / _WIDTH, (available.height - 54) / _HEIGHT)
        frame = ((0, 0), (round(_WIDTH * scale), round(_HEIGHT * scale)))
        self.window = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame, A.NSWindowStyleMaskTitled | A.NSWindowStyleMaskClosable | A.NSWindowStyleMaskMiniaturizable,
            A.NSBackingStoreBuffered, False)
        self.window.setReleasedWhenClosed_(False)
        self.window.setAppearance_(A.NSAppearance.appearanceNamed_(A.NSAppearanceNameAqua))
        self.window.setTitle_('Doppelvoice · 运行统计')
        self.window.setBackgroundColor_(_color(_SOFT))
        self.window.center()
        self.canvas = A.NSView.alloc().initWithFrame_(frame)
        self.canvas.setBoundsSize_((_WIDTH, _HEIGHT))
        self.window.contentView().addSubview_(self.canvas)
        self._keep_alive = [self.window, self.canvas]
        self._box(0, 0, _WIDTH, _HEIGHT, _SOFT, 0)
        self._build_overview()
        self._build_list()
        self._build_details()
        self.refresh_view()

    @objc.python_method
    def _place(self, view, x, top, width, height):
        view.setFrame_(((x, _HEIGHT - top - height), (width, height)))
        self.canvas.addSubview_(view)
        self._keep_alive.append(view)
        return view

    @objc.python_method
    def _box(self, x, top, width, height, fill=_WHITE, radius=12, border=False):
        box = A.NSBox.alloc().init()
        box.setBoxType_(A.NSBoxCustom)
        box.setTitlePosition_(A.NSNoTitle)
        box.setBorderType_(A.NSLineBorder if border else A.NSNoBorder)
        box.setBorderColor_(_color(_LINE))
        box.setBorderWidth_(1 if border else 0)
        box.setTransparent_(False)
        box.setFillColor_(_color(fill))
        box.setCornerRadius_(radius)
        return self._place(box, x, top, width, height)

    @objc.python_method
    def _label(self, text, x, top, width, size=13, color=_INK, bold=False, align=None, wrap=False):
        field = (A.NSTextField.wrappingLabelWithString_ if wrap else A.NSTextField.labelWithString_)(text)
        weight = A.NSFontWeightSemibold if bold else A.NSFontWeightRegular
        field.setFont_(A.NSFont.systemFontOfSize_weight_(size, weight))
        field.setTextColor_(_color(color))
        if align is not None:
            field.setAlignment_(align)
        if not wrap:
            field.setLineBreakMode_(A.NSLineBreakByTruncatingTail)
        return self._place(field, x, top, width, 51 if wrap else round(size * 1.55 + 2))

    @objc.python_method
    def _button(self, title, action, x, top, width):
        return self._place(A.NSButton.buttonWithTitle_target_action_(title, self, action), x, top, width, 32)

    @objc.python_method
    def _build_overview(self):
        self._label('运行统计', 21, 23, 300, 24, bold=True)
        self.period = self._place(A.NSSegmentedControl.alloc().init(), 504, 23, 270, 34)
        self.period.setSegmentCount_(len(_PERIODS))
        for i, title in enumerate(_PERIODS):
            self.period.setLabel_forSegment_(title, i)
            self.period.setWidth_forSegment_(66, i)
        self.period.setSelectedSegment_(1)
        self.period.setTarget_(self)
        self.period.setAction_('refresh:')
        self.refresh_button = self._button('刷新', 'refresh:', 776, 24, 65)
        self.cards = []
        for i, title in enumerate(('标价合计', '翻译时长', '运行次数', '其中按时长估算')):
            x = 21 + 206 * i
            self._box(x, 70, 196, 103, border=True)
            self._label(title, x + 15, 82, 167, color=_MUTED)
            value = self._label('', x + 15, 105, 168, 22, _BLUE if i == 0 else _INK, True)
            hint = self._label('', x + 15, 142, 168, 12, _MUTED)
            self.cards.append((value, hint))
        self._box(21, 185, 814, 175, border=True)
        self._label('费用趋势', 38, 198, 190, 16, bold=True)
        self.chart_hint = self._label('', 303, 200, 514, 12, _MUTED, align=A.NSTextAlignmentRight)
        self.chart = self._place(DVUsageTrendView.alloc().init(), 38, 227, 778, 120)
        self.chart_empty = self._label('', 100, 268, 650, 13, _MUTED, align=A.NSTextAlignmentCenter)

    @objc.python_method
    def _build_list(self):
        self._box(21, 372, 814, 278, border=True)
        self._label('最近运行', 38, 385, 200, 16, bold=True)
        self.provider = self._place(A.NSPopUpButton.alloc().initWithFrame_pullsDown_(
            ((0, 0), (140, 32)), False), 683, 381, 140, 32)
        self.provider.addItemsWithTitles_(list(PROVIDER_FILTERS.values()))
        self.provider.setTarget_(self)
        self.provider.setAction_('refresh:')
        self._box(22, 423, 812, 31, 0xFAFBFD, 0)
        columns = [(37, 111), (152, 130), (294, 88), (409, 93), (510, 94), (607, 102), (723, 103)]
        for title, (x, width) in zip(('时间', '服务商', '结果', '输入', '输出', '费用', '来源'), columns):
            self._label(title, x, 429, width, 12, _MUTED)
        self.row_views = []
        for i in range(_PAGE_SIZE):
            y = 454 + i * 40
            bg = self._box(22, y, 812, 40, _TINT[_BLUE], 0)
            accent = self._box(22, y, 3, 40, _BLUE, 0)
            self._box(22, y, 812, 1, _LINE, 0)
            badge = self._box(293, y + 8, 73, 24)
            cells = [self._label('', x, y + 11, 72 if j == 2 else w, 12 if j == 2 else 13,
                                 _MUTED if j == 6 else _INK, j == 5,
                                 A.NSTextAlignmentCenter if j == 2 else None)
                     for j, (x, w) in enumerate(columns)]
            click = self._place(A.NSButton.buttonWithTitle_target_action_('', self, 'selectRun:'), 22, y, 812, 40)
            click.setBordered_(False)
            click.setTransparent_(True)
            click.setTag_(i)
            self.row_views.append((click, cells, badge, bg, accent))
        self.empty = self._label('', 38, 515, 775, 14, _MUTED, align=A.NSTextAlignmentCenter)
        self.page_label = self._label('', 38, 622, 384, 12, _MUTED)
        self.prev = self._button('上一页', 'pageChanged:', 657, 615, 81)
        self.next = self._button('下一页', 'pageChanged:', 740, 615, 81)
        self.prev.setTag_(-1)
        self.next.setTag_(1)

    @objc.python_method
    def _build_details(self):
        self._box(853, 21, 302, 629, border=True)
        self._label('单次详情', 870, 40, 110, 13, _BLUE, True)
        self.detail_empty = self._label('', 869, 293, 268, 14, _MUTED, align=A.NSTextAlignmentCenter)
        start = len(self._keep_alive)
        self.badge = self._box(1062, 37, 76, 25)
        self.status = self._label('', 1062, 40, 76, 12, align=A.NSTextAlignmentCenter)
        self.avatar = self._box(870, 82, 35, 35, _TINT[_BLUE])
        self.symbol = self._label('', 870, 88, 35, 16, _BLUE, True, A.NSTextAlignmentCenter)
        self.title = self._label('', 916, 72, 224, 19, bold=True)
        self.meta = self._label('', 916, 101, 224, 12, _MUTED)
        self._box(870, 133, 268, 1, _LINE, 0)
        self.steps = []
        for i in range(4):
            top = 151 + i * 57
            connector = self._box(880, top + 17, 1, 41, _LINE, 0)
            dot = self._box(870, top, 21, 21, _GREEN, 10)
            mark = self._label('', 870, top + 1, 21, 13, _WHITE, True, A.NSTextAlignmentCenter)
            title = self._label('', 902, top - 1, 235, 14, bold=True)
            desc = self._label('', 902, top + 21, 235, 12, _MUTED)
            self.steps.append((title, desc, dot, mark, connector))
        self._box(870, 376, 268, 153, _SOFT, 10)
        self.bill = [(self._label('', 882, y, 105, 13, _MUTED),
                      self._label('', 986, y, 140, 13, align=A.NSTextAlignmentRight))
                     for y in (388, 411, 434, 457)]
        self._box(883, 482, 240, 1, _LINE, 0)
        self._label('本次费用', 882, 493, 95, 16, bold=True)
        self.amount = self._label('', 979, 493, 147, 16, bold=True, align=A.NSTextAlignmentRight)
        self.note_box = self._box(870, 541, 268, 76, _TINT[_BLUE], 10)
        self.note = self._label('', 883, 553, 242, 12, wrap=True)
        self.detail_widgets = self._keep_alive[start:]

    @objc.python_method
    def refresh_view(self) -> None:
        try:
            provider = tuple(PROVIDER_FILTERS)[self.provider.indexOfSelectedItem()]
            period = self.period.selectedSegment()
            records = self.ledger.records(provider=provider)
            self.rows, labels, values = _snapshot(records, period, date.today())
            self._update_cards()
            self.chart.update_data(labels, values)
            descriptor = '按时段' if labels and ':' in labels[0] else '按区间起始日'
            self.chart_hint.setStringValue_(f'{PROVIDER_FILTERS[provider]} · 人民币 · {descriptor}')
            self.chart_empty.setStringValue_('' if values else '暂无可统计的人民币费用')
            self._select(0)
        except Exception:
            logger.exception('Failed to refresh macOS usage window')
            self.rows = []
            self.chart.update_data([], [])
            self.chart_hint.setStringValue_('')
            self.chart_empty.setStringValue_('统计暂时不可用')
            for value, hint in self.cards:
                value.setStringValue_('—')
                hint.setStringValue_('')
            self._select(0)
            self.empty.setStringValue_('读取账本失败，请稍后刷新')

    @objc.python_method
    def _update_cards(self):
        rows = [record for _, record in self.rows]
        priced = [r for r in rows if r.currency == 'CNY' and not r.cost_unknown]
        unknown = len(rows) - len(priced)
        total = fsum(r.cost for r in priced)
        estimated = fsum(r.estimated_cost for r in priced)
        confirmed = fsum(r.confirmed_cost for r in priced)
        duration = fsum(r.recorded_seconds for r in rows if r.mode in ('translation', 'captions'))
        captions = [r for r in priced if r.mode == 'captions']
        stats = [(_money(total) if priced or not rows else '—', f'按回报折算 {_money(confirmed)}'),
                 (_duration(duration), f'其中字幕 {_money(fsum(r.cost for r in captions))}'
                  if captions else '按翻译输入时长统计'),
                 (f'{len(rows)} 次', f'未计入 {unknown} 笔未知或外币' if unknown else '含所选范围内所有运行'),
                 (_money(estimated), '估算未含文本费用')]
        for (field, hint), (value, desc) in zip(self.cards, stats):
            field.setFont_(A.NSFont.systemFontOfSize_weight_(22 if len(value) <= 11 else 17, A.NSFontWeightSemibold))
            field.setStringValue_(value)
            field.setToolTip_(value)
            hint.setStringValue_(desc)

    @objc.python_method
    def _select(self, index):
        self.selected_index = index
        start = index // _PAGE_SIZE * _PAGE_SIZE
        end = min(len(self.rows), start + _PAGE_SIZE)
        self.prev.setEnabled_(start > 0)
        self.next.setEnabled_(end < len(self.rows))
        self.page_label.setStringValue_(f'{start + 1}–{end} / {len(self.rows)} 条' if self.rows else '')
        self.empty.setStringValue_('' if self.rows else '当前范围没有运行记录')
        self.empty.setHidden_(bool(self.rows))
        for offset, (click, cells, badge, bg, accent) in enumerate(self.row_views):
            j = start + offset
            for view in (click, badge, *cells):
                view.setHidden_(j >= end)
            for view in (bg, accent):
                view.setHidden_(j >= end or j != index)
            if j >= end:
                continue
            dt, r = self.rows[j]
            status = _status_color(r)
            badge.setFillColor_(_color(_TINT[status]))
            cells[2].setTextColor_(_color(status))
            name = _MODES.get(r.mode, r.mode) if r.provider == 'local' else r.provider_name
            if r.mode == 'captions':
                name += '·字幕'
            shown = dt.strftime('%H:%M:%S') if dt.date() == date.today() else dt.strftime('%m/%d %H:%M')
            source = {'按时长估算': '估算', '按回报折算': '回报'}.get(r.cost_source, r.cost_source)
            values = (shown, name, _status_text(r),
                      _duration(r.recorded_seconds or r.raw_seconds) if r.recorded_seconds or r.raw_seconds else '—',
                      _duration(r.output_seconds) if r.output_seconds else '—',
                      '免费' if r.provider == 'local' and not r.cost else r.cost_label, source)
            for cell, value in zip(cells, values):
                cell.setStringValue_(value)
            click.setAccessibilityLabel_(' · '.join(values))
            click.setToolTip_(f'{dt:%Y-%m-%d %H:%M:%S} · {r.service_label} · {r.cost_label}')
        for widget in self.detail_widgets:
            widget.setHidden_(not self.rows)
        self.detail_empty.setStringValue_('' if self.rows else '没有可显示的详情')
        if self.rows:
            self._show_record(*self.rows[index])

    @objc.python_method
    def _show_record(self, dt, row):
        shade = _status_color(row)
        self.badge.setFillColor_(_color(_TINT[shade]))
        self.status.setTextColor_(_color(shade))
        self.status.setStringValue_(_status_text(row))
        self.avatar.setFillColor_(_color(0xEDE8FF if row.provider == 'qwen' else _TINT[_BLUE]))
        self.symbol.setTextColor_(_color(0x714BE0 if row.provider == 'qwen' else _BLUE))
        self.symbol.setStringValue_({'qwen': 'Q', 'doubao': '豆', 'local': '声'}.get(row.provider, '译'))
        self.title.setStringValue_(f'{row.provider_name} · {_MODES.get(row.mode, row.mode)}')
        self.title.setToolTip_(row.service_label)
        self.meta.setStringValue_(dt.strftime('%Y/%m/%d   %H:%M:%S'))
        steps = _steps(row)
        for i, (title, desc, dot, mark, connector) in enumerate(self.steps):
            connector.setHidden_(i >= len(steps) - 1)
            for view in (title, desc, dot, mark):
                view.setHidden_(i >= len(steps))
            if i < len(steps):
                text, extra, color = steps[i]
                title.setStringValue_(text)
                desc.setStringValue_(extra)
                desc.setToolTip_(extra)
                dot.setFillColor_(_color(0xB7C2D1 if color == _MUTED else color))
                mark.setStringValue_('✓' if color == _GREEN else '–' if color == _MUTED else '!')
        if row.reported:
            usage = [('输入音频', f'{row.input_audio_tokens:g} tokens'),
                     ('输出文本', f'{row.output_text_tokens:g} tokens'),
                     ('输出音频', f'{row.output_audio_tokens:g} tokens')]
        else:
            usage = [('输入时长', _duration(row.recorded_seconds or row.raw_seconds)),
                     ('输出时长', _duration(row.output_seconds)), ('', '')]
        usage.append(('费用来源', row.cost_source))
        for (label, value), (key, amount) in zip(self.bill, usage):
            label.setStringValue_(key)
            value.setStringValue_(amount)
        self.amount.setStringValue_('免费' if row.provider == 'local' and not row.cost else row.cost_label)
        note, shade = _note(row)
        self.note_box.setFillColor_(_color(_TINT[shade]))
        self.note.setTextColor_(_color(shade))
        self.note.setStringValue_(note)
        self.note.setToolTip_(note)

    @objc.python_method
    def show(self) -> None:
        self.refresh_view()
        A.NSApp().activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)

    def refresh_(self, sender):
        self.refresh_view()

    def pageChanged_(self, sender):
        start = (self.selected_index // _PAGE_SIZE + sender.tag()) * _PAGE_SIZE
        if 0 <= start < len(self.rows):
            self._select(start)

    def selectRun_(self, sender):
        index = self.selected_index // _PAGE_SIZE * _PAGE_SIZE + sender.tag()
        if 0 <= index < len(self.rows):
            self._select(index)
