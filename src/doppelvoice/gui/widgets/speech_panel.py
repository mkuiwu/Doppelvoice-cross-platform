"""Qt 发言面板组件。电平仅使用 AudioStats 的 RMS，不接触录音、设备或云服务。"""
from __future__ import annotations

import math
from collections import deque

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QTextCursor
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QHBoxLayout, QWidget

from doppelvoice.gui.theme import tokens


_PATHS = {
    'mic': 'M9 5a3 3 0 0 1 6 0v7a3 3 0 0 1-6 0Z M5 10v2a7 7 0 0 0 14 0v-2 M12 19v3 M9 22h6',
    'settings': 'M9 4l1-2h4l1 2 2 1 2-.4 2 3.5-1.5 1.6v4.6L21 16l-2 3.4-2-.4-2 1-1 2h-4l-1-2-2-1-2 .4L3 16l1.5-1.7V9.7L3 8l2-3.4L7 5Z M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z',
    'headphones': 'M3 17v-5a9 9 0 0 1 18 0v5 M3 13h4v8H5a2 2 0 0 1-2-2Z M21 13h-4v8h2a2 2 0 0 0 2-2Z',
    'audio': 'M3 10v4 M7.5 6v12 M12 2v20 M16.5 6v12 M21 10v4',
    'chart': 'M4 20V12 M10 20V4 M16 20V8 M22 20V2',
    'stop': 'M6 5h12a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z',
    'lang': 'M3 5h12M9 2v3M6 8q2 5 7 7M13 5q-2 9-10 13M12 22l5-12 5 12M14 18h6',
    'shield': 'M12 2l8 3v7q0 6-8 10-8-4-8-10V5Z M8.5 12l2.5 2.5 4.5-5',
    'more': 'M5 12h.5M12 12h.5M19 12h.5',
}


def icon(name: str, color: str, size: int = 18) -> QIcon:
    """Use the review artwork as vectors, including on high DPI displays."""
    fill = color if name == 'stop' else 'none'
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" '
           f'fill="{fill}" stroke="{color}" stroke-width="1.9" stroke-linecap="round" '
           f'stroke-linejoin="round"><path d="{_PATHS[name]}"/></svg>')
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        QSvgRenderer(QByteArray(svg.encode('ascii'))).render(painter)
    finally:
        painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


def label(name: str, text: str = '') -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


class DeviceRow(QPushButton):
    """只读设备摘要，整行进入设备设置；长设备名不可撑宽主窗口。"""
    def __init__(self, name: str):
        super().__init__()
        self.setObjectName('deviceRow')
        self.setFixedHeight(42)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(13, 0, 14, 0)
        row.setSpacing(9)
        self.symbol = label('deviceSymbol')
        self.symbol.setPixmap(icon(name, '#75869c').pixmap(17, 17))
        self.title = label('deviceTitle')
        self.value = label('deviceValue')
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        for item in (self.symbol, self.title, self.value, label('deviceArrow', '›')):
            item.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            row.addWidget(item, int(item is self.value))
        self._name = ''

    def describe(self, title: str, device: str):
        self.title.setText(title)
        self.layout().activate()
        self._name = device
        self.setToolTip(device)
        self.setAccessibleName(f'{title}: {device}')
        self._elide()

    def _elide(self):
        width = self.value.contentsRect().width()
        self.value.setText(self.value.fontMetrics().elidedText(self._name, Qt.TextElideMode.ElideMiddle, width))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._elide()


class Caption(QPlainTextEdit):
    """Keep scrollback while replacing only the in-progress subtitle."""
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setMaximumBlockCount(300)
        self.setMinimumSize(0, 0)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.document().setDocumentMargin(0)
        self._partial = False

    def feed(self, text: str, final: bool):
        text = ' '.join(text[:4096].split())
        if not text:
            return
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if self._partial:
            cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock, QTextCursor.MoveMode.KeepAnchor)
        elif cursor.position():
            cursor.insertBlock()
        cursor.insertText(text)
        self._partial = not final
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def clear(self):
        super().clear()
        self._partial = False


class WavePanel(QWidget):
    """Draw two RMS envelopes and segmented level meters. No second audio stream."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(130)
        self.setMaximumHeight(194)
        self.theme = 'light'
        self.heading = ''
        self.elapsed = '00:00'
        self.labels = ('输入', '输出')
        self.local = False
        self._traces = [deque([0.] * 32, maxlen=32) for _ in range(2)]

    def sample(self, left: float, right: float, elapsed: str):
        self.elapsed = elapsed
        for values, level in zip(self._traces, (left, right)):
            values.append(min(1., max(level, 0.)))
        self.update()

    def reset(self):
        self.setToolTip('')
        for values in self._traces:
            values.extend([0.] * values.maxlen)
        self.sample(0, 0, '00:00')

    def paintEvent(self, event):
        t = tokens(self.theme)
        dark = self.theme == 'dark'
        accent = t['ok'] if self.local else t['primary']
        panel = ('#e8faf5', '#eaf9fb') if self.local else ('#eef6ff', '#f0f2ff')
        if dark:
            panel = (t['bg_alt'], t['surface'])
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            width, height = self.width(), self.height()
            bg = QLinearGradient(0, 0, width, height)
            bg.setColorAt(0, QColor(panel[0]))
            bg.setColorAt(1, QColor(panel[1]))
            painter.setBrush(bg)
            painter.setPen(QColor(t['border']))
            painter.drawRoundedRect(QRectF(0.5, 0.5, width - 1, height - 1), 16, 16)
            font = painter.font()
            font.setPixelSize(14)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(t['text']))
            painter.drawText(18, 28, self.heading)
            painter.setPen(QColor(accent))
            painter.drawText(width - 18 - painter.fontMetrics().horizontalAdvance(self.elapsed), 28, self.elapsed)
            font.setPixelSize(12)
            font.setBold(False)
            painter.setFont(font)
            for i, trace in enumerate(self._traces):
                self._curve(painter, trace, accent if not i else ('#18bdb0' if self.local else '#9277f4'), i)
                text = self.labels[i]
                text_width = painter.fontMetrics().horizontalAdvance(text)
                x = 18 if not i else width - 18 - 110 - 9 - text_width
                painter.setPen(QColor(t['text_muted']))
                painter.drawText(x, height - 20, text)
                painter.setPen(Qt.PenStyle.NoPen)
                for j in range(14):
                    painter.setBrush(QColor(accent if j < round(trace[-1] * 14) else t['meter']))
                    painter.drawRoundedRect(QRectF(x + text_width + 9 + j * 8, height - 30, 5, 10), 2, 2)
        finally:
            painter.end()

    def _curve(self, painter, trace, color, layer):
        # The carrier gives the visual shape; amplitude depends only on recent measured levels.
        painter.setBrush(Qt.BrushStyle.NoBrush)
        h = self.height() / 2
        for k in range(5):
            path = QPainterPath()
            path.moveTo(0, h)
            for step in range(1, 125):
                x = step / 124
                j, frac = divmod(step, 4)
                level = trace[j] if not frac else trace[j] + (trace[j + 1] - trace[j]) * frac / 4
                phase = 22 * x + layer * .95 + k * .23
                y = (3 + level * (h - 41)) * math.sin(phase) * math.sin(math.pi * x)
                path.lineTo(x * self.width(), h + y)
            ink = QColor(color)
            ink.setAlpha(185 if k == 0 else 74)
            painter.setPen(QPen(ink, 1.6 if k == 0 else 1.0))
            painter.drawPath(path)
