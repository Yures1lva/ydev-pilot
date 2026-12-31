"""The red and the yellow dot of the open bar, as on a window of macOS."""

from __future__ import annotations

from PySide6.QtCore import QDeadlineTimer, QPointF, QSize, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QCursor,
    QHideEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QShowEvent,
)
from PySide6.QtWidgets import QAbstractButton, QApplication, QVBoxLayout, QWidget

from ydev_pilot.overlay.theme import Palette

RADIUS = 6.5
#: What takes the click is larger than the dot that one sees.
_BUTTON = QSize(26, 21)
#: Fill, edge and sign of each dot.
_COLOURS = {
    "close": ("#FF5F57", "#E0443E", "#5C0A06"),
    "minimize": ("#FEBC2E", "#D89E24", "#6B4200"),
}
_LOOK_MS = 80


class Dot(QAbstractButton):
    """One dot. Its sign shows only while the pointer is here, or the keyboard."""

    def __init__(self, kind: str, palette: Palette, parent: QWidget) -> None:
        super().__init__(parent)
        self._kind, self._palette, self._near = kind, palette, False
        self.setFixedSize(_BUTTON)
        self.rests = QDeadlineTimer(0)

    @property
    def shows_sign(self) -> bool:
        return self._near or self.hasFocus() or self._palette.high_contrast

    def set_near(self, near: bool) -> None:
        if near != self._near:
            self._near = near
            self.update()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self.rests.hasExpired():
            super().mousePressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        fill, edge, sign = (QColor(name) for name in _COLOURS[self._kind])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(QPointF(self.width() / 2, self.height() / 2))
        painter.setPen(QPen(edge, 1))
        painter.setBrush(fill.darker(125) if self.isDown() else fill)
        painter.drawEllipse(QPointF(), RADIUS, RADIUS)
        if self.shows_sign:
            painter.setPen(
                QPen(sign, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            )
            if self._kind == "close":
                painter.drawLine(QPointF(-2.4, -2.4), QPointF(2.4, 2.4))
                painter.drawLine(QPointF(2.4, -2.4), QPointF(-2.4, 2.4))
            else:
                painter.drawLine(QPointF(-3.2, 0), QPointF(3.2, 0))
        if self.hasFocus():
            painter.setPen(QPen(self._palette.accent, 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(), RADIUS + 2.5, RADIUS + 2.5)
        painter.end()


class WindowDots(QWidget):
    """Red above yellow. The pointer on one of them shows the sign of both."""

    def __init__(self, palette: Palette, parent: QWidget) -> None:
        super().__init__(parent)
        self.close_dot = Dot("close", palette, self)
        self.minimize_dot = Dot("minimize", palette, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.close_dot)
        layout.addWidget(self.minimize_dot)
        self.setFixedSize(_BUTTON.width(), _BUTTON.height() * 2)
        # macOS reports no pointer to the bar while another program is in front, which is most of
        # the time here. So look where it is.
        self._timer = QTimer(self)
        self._timer.setInterval(_LOOK_MS)
        self._timer.timeout.connect(self._look)

    def wait(self) -> None:
        """Take no click for a moment.

        The bar opens with the dots under the pointer, so the second half of a double click on the
        icon would close it again.
        """
        for dot in (self.close_dot, self.minimize_dot):
            dot.rests = QDeadlineTimer(QApplication.doubleClickInterval())

    def _look(self) -> None:
        near = self.rect().contains(self.mapFromGlobal(QCursor.pos()))
        for dot in (self.close_dot, self.minimize_dot):
            dot.set_near(near)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self._look()
        self._timer.start()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)
