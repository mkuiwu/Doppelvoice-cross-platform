"""Windows/Linux 运行记录窗口：卡片、趋势、记录表和单次详情。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt, QRectF
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QScrollArea, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from doppelvoice.gui.i18n import I18n
from doppelvoice.gui.usage_history import PROVIDER_FILTERS, RunRecord, UsageLedger, format_duration
from doppelvoice.gui.widgets.panel_settings import STYLE, Segments, button


class CostChart(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.values: list[tuple[str, float]] = []
        self.setMinimumHeight(120)

    def set_values(self, values: list[tuple[str, float]]) -> None:
        self.values = values
        self.update()

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, painter: QPainter):
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        maximum = max((value for _, value in self.values), default=0.0) * 1.12 or 0.001
        precision = 5 if maximum < .01 else 3 if maximum < .1 else 2
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        axis = painter.fontMetrics().horizontalAdvance(f'¥{maximum:.{precision}f}') + 9
        rect = QRectF(axis, 12, max(20, self.width() - axis - 30), max(30, self.height() - 38))
        grid_pen = QPen(QColor('#e9edf2'))
        for ratio in (0, 1 / 3, 2 / 3, 1):
            y = rect.bottom() - rect.height() * ratio
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
            painter.setPen(QColor('#64738a'))
            painter.drawText(QRectF(0, y - 9, axis - 8, 18), Qt.AlignmentFlag.AlignCenter,
                             f'¥{maximum * ratio:.{precision}f}' if ratio else '¥0')
        if not self.values:
            painter.setPen(QColor('#8994a5'))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, '暂无费用记录')
            return
        points = []
        for index, (_, value) in enumerate(self.values):
            x = rect.center().x() if len(self.values) == 1 else rect.left() + rect.width() * index / (len(self.values) - 1)
            y = rect.bottom() - rect.height() * value / maximum
            points.append((x, y))
        area = QPainterPath()
        area.moveTo(points[0][0], rect.bottom())
        for x, y in points:
            area.lineTo(x, y)
        area.lineTo(points[-1][0], rect.bottom())
        area.closeSubpath()
        gradient = QLinearGradient(0, rect.top(), 0, rect.bottom())
        gradient.setColorAt(0, QColor(66, 138, 255, 62))
        gradient.setColorAt(1, QColor(66, 138, 255, 4))
        painter.fillPath(area, gradient)
        line = QPainterPath()
        line.moveTo(*points[0])
        for point in points[1:]:
            line.lineTo(*point)
        painter.setPen(QPen(QColor('#3478f6'), 2.5))
        painter.drawPath(line)
        painter.setBrush(QColor('white'))
        labels = min(len(points), max(2, int(rect.width() // 72)), 7)
        for i in range(labels):
            index = round(i * (len(points) - 1) / max(1, labels - 1))
            x, y = points[index]
            painter.setPen(QPen(QColor('#3279f7'), 2))
            painter.drawEllipse(QPointF(x, y), 3.5, 3.5)
            painter.setPen(QColor('#64738a'))
            painter.drawText(QRectF(x - 28, rect.bottom() + 6, 56, 18), Qt.AlignmentFlag.AlignCenter,
                             self.values[index][0][-5:])


class MetricCard(QFrame):
    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName('metricCard')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 13, 16, 12)
        layout.setSpacing(5)
        title_label = QLabel(title)
        title_label.setObjectName('metricTitle')
        self.value = QLabel('—')
        self.value.setObjectName('metricValue')
        self.hint = QLabel('')
        self.hint.setObjectName('metricHint')
        self.hint.setWordWrap(True)
        layout.addWidget(title_label)
        layout.addWidget(self.value)
        layout.addWidget(self.hint)


class UsageDialog(QDialog):
    def __init__(self, ledger: UsageLedger, i18n: I18n, parent=None):
        super().__init__(parent)
        self.ledger = ledger
        self.i18n = i18n
        self.setWindowTitle('Doppelvoice · 运行记录与使用统计')
        self.resize(1180, 720)
        self.setStyleSheet(STYLE + self._style())
        root = QHBoxLayout(self)
        root.setContentsMargins(22, 18, 22, 22)
        root.setSpacing(14)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setSpacing(13)
        left_layout.setContentsMargins(0, 0, 0, 0)
        heading = QHBoxLayout()
        title = QLabel('运行统计')
        title.setObjectName('pageTitle')
        heading.addWidget(title)
        heading.addStretch(1)
        self.provider = QComboBox()
        for key, label in PROVIDER_FILTERS.items():
            self.provider.addItem(label, key)
        self.provider.currentIndexChanged.connect(self.refresh)
        heading.addWidget(self.provider)
        self.period = Segments([('today', '今天'), ('last7', '近 7 天'), ('month', '本月'), ('all', '全部')], 'last7')
        self.period.changed.connect(self.refresh)
        heading.addWidget(self.period)
        refresh = button('↻', self.refresh)
        refresh.setToolTip('刷新')
        heading.addWidget(refresh)
        left_layout.addLayout(heading)

        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.runs = MetricCard('运行次数')
        self.duration = MetricCard('翻译时长')
        self.cost = MetricCard('标价合计')
        self.estimated = MetricCard('估算费用')
        self.cost.value.setStyleSheet('color:#2765e7')
        for card in (self.cost, self.duration, self.runs, self.estimated):
            cards.addWidget(card, 1)
        left_layout.addLayout(cards)

        chart_frame = QFrame()
        chart_frame.setObjectName('panel')
        chart_layout = QVBoxLayout(chart_frame)
        chart_layout.setContentsMargins(16, 12, 16, 10)
        chart_head = QHBoxLayout()
        chart_title = QLabel('费用趋势')
        chart_title.setObjectName('panelTitle')
        self.chart_hint = QLabel()
        self.chart_hint.setObjectName('muted')
        chart_head.addWidget(chart_title)
        chart_head.addStretch(1)
        chart_head.addWidget(self.chart_hint)
        chart_layout.addLayout(chart_head)
        self.chart = CostChart()
        chart_layout.addWidget(self.chart)
        left_layout.addWidget(chart_frame)

        table_frame = QFrame()
        table_frame.setObjectName('panel')
        table_layout = QVBoxLayout(table_frame)
        table_layout.setContentsMargins(16, 12, 16, 12)
        table_head = QHBoxLayout()
        table_title = QLabel('最近运行')
        table_title.setObjectName('panelTitle')
        self.type_filter = QComboBox()
        for label, value in (('全部模式', 'all'), ('同声传译', 'translation'), ('原声直通', 'raw'),
                             ('本地自检', 'selfcheck'), ('测试连接', 'check'), ('测试音', 'tone')):
            self.type_filter.addItem(label, value)
        self.status_filter = QComboBox()
        for label, value in (('全部结果', 'all'), ('成功', 'success'), ('未输出', 'no_output'),
                             ('失败', 'error'), ('已取消', 'cancelled'), ('鉴权成功', 'authenticated')):
            self.status_filter.addItem(label, value)
        self.type_filter.currentIndexChanged.connect(self.refresh)
        self.status_filter.currentIndexChanged.connect(self.refresh)
        table_head.addWidget(table_title)
        table_head.addStretch(1)
        table_head.addWidget(self.type_filter)
        table_head.addWidget(self.status_filter)
        table_layout.addLayout(table_head)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(['时间', '服务商', '模式', '结果', '录音', '输出', '费用', '来源'])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(40)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setShowGrid(False)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.currentCellChanged.connect(self._select_detail)
        table_layout.addWidget(self.table, 1)
        left_layout.addWidget(table_frame, 1)
        splitter.addWidget(left)

        self.detail = QFrame()
        self.detail.setObjectName('detailPanel')
        detail_layout = QVBoxLayout(self.detail)
        detail_layout.setContentsMargins(18, 18, 18, 18)
        self.detail_eyebrow = QLabel('单次详情')
        self.detail_eyebrow.setObjectName('eyebrow')
        self.detail_title = QLabel('选择一条运行记录')
        self.detail_title.setObjectName('detailTitle')
        self.detail_meta = QLabel('')
        self.detail_meta.setObjectName('muted')
        self.detail_meta.setWordWrap(True)
        self.detail_meta.setTextFormat(Qt.TextFormat.PlainText)
        detail_layout.addWidget(self.detail_eyebrow)
        detail_layout.addWidget(self.detail_title)
        detail_layout.addWidget(self.detail_meta)
        self.detail_flow = QLabel('')
        self.detail_flow.setObjectName('detailFlow')
        self.detail_flow.setWordWrap(True)
        detail_layout.addSpacing(15)
        detail_layout.addWidget(self.detail_flow)
        self.detail_cost = QLabel('')
        self.detail_cost.setObjectName('detailCost')
        self.detail_cost.setWordWrap(True)
        detail_layout.addWidget(self.detail_cost)
        self.detail_note = QLabel('')
        self.detail_note.setObjectName('detailNote')
        self.detail_note.setWordWrap(True)
        detail_layout.addWidget(self.detail_note)
        detail_layout.addStretch(1)
        for field in (self.detail_title, self.detail_flow, self.detail_cost, self.detail_note):
            field.setTextFormat(Qt.TextFormat.PlainText)
            field.setWordWrap(True)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(252)
        scroll.setWidget(self.detail)
        splitter.addWidget(scroll)
        splitter.setHandleWidth(16)
        splitter.setSizes([810, 306])
        root.addWidget(splitter)
        self.refresh()

    @staticmethod
    def _style() -> str:
        return """
        QDialog { background: #f4f6f8; color: #1e2430; }
        QLabel#pageTitle { font-size: 26px; font-weight: 760; }
        QLabel#muted, QLabel#metricTitle { color: #64738a; font-size: 12px; }
        QLabel#metricValue { font-size: 21px; font-weight: 700; }
        QLabel#metricHint { color: #64738a; font-size: 11px; }
        QFrame#metricCard, QFrame#panel, QFrame#detailPanel { background: #ffffff; border: 1px solid #e6e9ee; border-radius: 12px; }
        QLabel#panelTitle { font-size: 13px; font-weight: 700; }
        QLabel#refresh { min-width: 30px; min-height: 30px; padding: 5px; border: 1px solid #e6e9ee; border-radius: 8px; background: #fff; color: #566274; font-size: 18px; }
        QLabel#eyebrow { color: #3478f6; font-size: 10px; font-weight: 700; }
        QLabel#detailTitle { font-size: 18px; font-weight: 740; }
        QLabel#detailFlow { padding: 5px; }
        QLabel#detailCost { padding: 13px; border-radius: 9px; background: #f5f8fc; }
        QLabel#detailNote { padding: 10px; border-radius: 8px; font-size: 12px; }
        QComboBox { min-height: 28px; min-width: 98px; padding: 0 8px; border: 1px solid #e6e9ee; border-radius: 7px; background: #fff; color: #566274; }
        QTableWidget { border: 0; background: #fff; color: #17243a; gridline-color: #eff1f4; font-size: 12px; }
        QHeaderView::section { padding: 8px 6px; border: 0; border-bottom: 1px solid #e6e9ee; color: #7c8798; background: #fff; font-weight: 560; }
        QTableWidget::item { padding: 5px; border: 0; border-bottom:1px solid #edf0f5; }
        QTableWidget::item:selected { color: #1e2430; background: #edf4ff; }
        """

    @staticmethod
    def _mode(mode: str) -> str:
        return {'translation': '同声传译', 'raw': '原声试听', 'check': '测试连接', 'selfcheck': '本地自检', 'tone': '测试音'}.get(mode, mode)

    @staticmethod
    def _status(row: RunRecord) -> str:
        return {'success': '成功', 'no_output': '未输出', 'cancelled': '已取消', 'authenticated': '鉴权成功', 'error': '失败'}.get(row.status, row.status)

    def refresh(self):
        period = self.period.value()
        provider = self.provider.currentData()
        rows = self.ledger.records(period, provider)
        summary = self.ledger.summary(period, provider)
        self.runs.value.setText(f"{summary['runs']} 次")
        self.runs.hint.setText(f"成功 {summary['success']} · 失败/未输出 {summary['failed']}")
        self.duration.value.setText(format_duration(float(summary['translation_seconds'])))
        self.duration.hint.setText(f"原声试听 {format_duration(float(summary['raw_seconds']))}")
        self.cost.value.setText(f"¥{float(summary['cost']):.5f}")
        self.cost.hint.setText(f"按回报折算 ¥{float(summary['confirmed_cost']):.5f}")
        self.estimated.value.setText(f"¥{float(summary['estimated_cost']):.5f}")
        self.estimated.hint.setText(f"未计入 {summary['unknown_runs']} 次未知费用" if summary['unknown_runs']
                                    else '按音频时长估算，不含文本')
        self.chart_hint.setText(f'{self.provider.currentText()} · 人民币 · 按日汇总')
        self.chart.set_values(self.ledger.daily_totals(period, provider))
        type_filter = self.type_filter.currentData()
        status_filter = self.status_filter.currentData()
        rows = [r for r in rows if (type_filter == 'all' or r.mode == type_filter) and (status_filter == 'all' or r.status == status_filter)]
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for index, row in enumerate(reversed(rows)):
            values = [row.started_at.replace('T', ' ')[:19], row.provider_name, self._mode(row.mode),
                      self._status(row), format_duration(row.recorded_seconds or row.raw_seconds),
                      format_duration(row.output_seconds), row.cost_label, row.cost_source]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col == 3:
                    color = {'success': '#008667', 'authenticated': '#008667',
                             'no_output': '#a36512', 'error': '#bb3d4a'}.get(row.status, '#64738a')
                    item.setText('●  ' + value)
                    item.setForeground(QColor(color))
                item.setData(Qt.ItemDataRole.UserRole, row)
                self.table.setItem(index, col, item)
        self.table.resizeColumnsToContents()
        self.table.blockSignals(False)
        if rows:
            self.table.setCurrentCell(0, 0)
            self.table.selectRow(0)
            self._select_detail(0, 0)
        else:
            self._show_record(None)

    def _select_detail(self, row: int, _column: int):
        item = self.table.item(row, 0)
        self._show_record(item.data(Qt.ItemDataRole.UserRole) if item else None)

    def _show_record(self, record: RunRecord | None):
        self.detail_note.setVisible(record is not None)
        self.detail_cost.setVisible(record is not None)
        if record is None:
            self.detail_eyebrow.setText('单次详情')
            self.detail_title.setText('选择一条运行记录')
            self.detail_meta.setText('')
            self.detail_flow.setText('暂无记录')
            self.detail_cost.setText('')
            self.detail_note.setText('')
            return
        self.detail_title.setText(f'{record.provider_name} · {self._mode(record.mode)}')
        self.detail_eyebrow.setText('单次详情    ·    ' + self._status(record))
        self.detail_meta.setText(f"{record.started_at.replace('T', ' ')}\n{record.service_label}")
        flow = []
        if record.mode not in ('check', 'tone'):
            flow.append(f"麦克风采集   {record.recorded_seconds:.1f} 秒\n{record.input_device or '未记录'}")
        if record.mode == 'translation':
            flow.append(f'已上传   {record.sent_bytes / 1024:.1f} KB' if record.sent_bytes else '没有上传记录')
            if record.received_bytes or record.output_seconds:
                flow.append(f'收到译音   {record.received_bytes / 1024:.1f} KB')
                flow.append(f"译音时长   {record.output_seconds:.1f} 秒\n输出设备：{record.output_device or '未记录'}")
            else:
                flow.append('未收到译音，无法播放')
        elif record.mode == 'check':
            flow.append('仅测试连接，未上传音频')
        else:
            flow.append('本地处理，不上传音频')
        self.detail_flow.setText('\n\n'.join(flow))
        usage = (f"输入音频 Token：{record.input_audio_tokens:g}\n输出文本 Token：{record.output_text_tokens:g}\n"
                 f"输出音频 Token：{record.output_audio_tokens:g}\n" if record.reported else '')
        self.detail_cost.setText(f"{usage}费用来源：{record.cost_source}\n\n本次费用：{record.cost_label}")
        warning = record.cost_unknown or record.estimated_cost or record.status in ('no_output', 'error')
        self.detail_note.setStyleSheet('color:#8a631d;background:#fff6e5' if warning else 'color:#4f6485;background:#f3f7fd')
        note = ('缺少计费依据，本次费用未计入合计。' if record.cost_unknown else
                '已上传音频，即使没有译音也可能计费。' if record.sent_bytes and record.status == 'no_output' else
                '估算部分不含文本费用，不代表最终账单。' if record.estimated_cost else
                '按服务商回报的用量折算，以实际账单为准。' if record.reported else '未上传音频，不产生翻译费用。')
        if record.error:
            note = record.error + '\n' + note
        self.detail_note.setText(note)
