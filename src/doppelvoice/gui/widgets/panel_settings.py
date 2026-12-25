"""Small, reusable Qt controls for the desktop settings and history windows."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)


STYLE = """
QDialog { background: white; }
QWidget { font-size: 13px; color: #17243a; }
QLabel, QCheckBox { background: transparent; border: none; padding: 0; }
QFrame#sidebar { background: #f4f7fb; border-right: 1px solid #e4e9f1; }
QLabel#brand { font-size: 18px; font-weight: 700; }
QLabel#titleText { font-size: 24px; font-weight: 700; }
QLabel#section { font-size: 15px; font-weight: 600; }
QLabel#field { font-size: 13px; font-weight: 600; }
QLabel#hint { color: #64738a; font-size: 12px; }
QLabel#info { color: #4f6485; background: #f3f7fd; padding: 11px 14px; border-radius: 10px; }
QLabel#keycap { padding: 5px 10px; color: #495d76; background: #fafbfd; border: 1px solid #dce4f0; border-radius: 6px; }
QFrame#card { border: 1px solid #e4e9f1; background: white; border-radius: 12px; }
QWidget#row { border: none; min-height: 51px; }
QWidget#row[divider="true"] { border-top: 1px solid #e9edf4; }
QScrollArea, QScrollArea > QWidget > QWidget { background: white; border: none; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {
    min-width: 0; min-height: 24px; padding: 4px 10px; background: white; border: 1px solid #dce2ec;
    color: #20324c; border-radius: 8px; selection-color: white; selection-background-color: #2765e7;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #4b88fc; }
QComboBox QAbstractItemView { color: #17243a; background: white; selection-background-color: #e8f1ff; selection-color: #195cd9; }
QPushButton { min-height: 22px; padding: 5px 13px; color: #254061; background: white;
              border: 1px solid #d9e1ec; border-radius: 8px; font-weight: 500; }
QPushButton:hover:enabled { background: #f3f7fd; border-color: #c1d4f6; }
QPushButton:focus { border-color: #4b88fc; }
QPushButton#save { color: white; background: #2765e7; border: none; padding: 7px 18px; font-weight: 600; }
QPushButton#save:hover { background: #195cd9; }
QPushButton#link { background: transparent; border: none; color: #2765e7; padding: 2px 6px; }
QPushButton#nav { background: transparent; border: none; color: #56657b; text-align: left; padding: 10px 14px; font-size: 14px; }
QPushButton#nav:checked, QPushButton#nav:hover { background: #e0ebff; color: #195cd9; }
QPushButton#provider { padding: 0; border: 1px solid #dce2ec; border-radius: 12px; }
QPushButton#provider:checked { background: #f3f8ff; border: 2px solid #4b88fc; }
QPushButton#provider QLabel#dot { color: #a9b8ce; font-size: 20px; }
QFrame#segments { background: #edf1f6; border-radius: 9px; border: 0; }
QPushButton#segment { background: transparent; color: #64738a; border: none; border-radius: 7px; padding: 3px 10px; }
QPushButton#segment:checked { background: white; color: #17243a; border: 1px solid #dce4f0; font-weight: 600; }
QPushButton:disabled, QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled { color: #8c9ab0; background: #f5f7fa; }
"""


def label(text: str, role: str = '', *, wrap: bool = False) -> QLabel:
    result = QLabel()
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setText(text)
    result.setObjectName(role)
    result.setWordWrap(wrap)
    return result


def button(text, callback, role='') -> QPushButton:
    result = QPushButton(text)
    result.setAutoDefault(False)
    result.setObjectName(role)
    result.clicked.connect(callback)
    return result


class Switch(QCheckBox):
    """Use a native checkbox for focus, keyboard and accessibility semantics."""
    def __init__(self, checked: bool):
        super().__init__()
        self.setChecked(checked)
        self.setFixedSize(40, 25)

    def hitButton(self, pos):  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, event):  # noqa: N802
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(Qt.PenStyle.NoPen)
            if self.hasFocus():
                painter.setBrush(QColor('#c4d7ff'))
                painter.drawRoundedRect(self.rect(), 12, 12)
            painter.setBrush(QColor('#2765e7' if self.isChecked() else '#c3cbd6'))
            painter.drawRoundedRect(2, 2, 36, 21, 10.5, 10.5)
            painter.setBrush(QColor('white'))
            painter.drawEllipse(19 if self.isChecked() else 4, 4, 17, 17)
        finally:
            painter.end()


class Segments(QFrame):
    changed = Signal()

    def __init__(self, items, current):
        super().__init__()
        self.setObjectName('segments')
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        self.group = QButtonGroup(self)
        self.values = []
        for value, title in items:
            part = QPushButton(title)
            part.setObjectName('segment')
            part.setAutoDefault(False)
            part.setCheckable(True)
            self.group.addButton(part, len(self.values))
            self.values.append(value)
            layout.addWidget(part, 1)
        self.group.button(self.values.index(current)).setChecked(True)
        self.group.idClicked.connect(lambda _: self.changed.emit())

    def value(self):
        return self.values[self.group.checkedId()]


class GroupBox(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName('card')
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(17, 2, 17, 2)
        self.rows.setSpacing(0)

    def add(self, title: str, control: QWidget, hint: str = '') -> QWidget:
        row = QFrame()
        row.setObjectName('row')
        row.setProperty('divider', bool(self.rows.count()))
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 9, 0, 9)
        line.setSpacing(14)
        text = QVBoxLayout()
        text.setSpacing(3)
        text.addWidget(label(title, 'field', wrap=True))
        if hint:
            text.addWidget(label(hint, 'hint', wrap=True))
        line.addLayout(text, 1)
        control.setAccessibleName(title)
        line.addWidget(control)
        self.rows.addWidget(row)
        return row
