"""The icon or the bar on its way, while a person drags it and while it glides to an edge.

The window of the bar is much larger than what one sees of it. macOS keeps it below the menu bar,
so the icon inside could not go up, and a move of the window shows for a moment where the icon was
inside before. So a small window of its own carries the picture, and the large one follows at the
end, while it cannot be seen.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRect, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from ydev_pilot.overlay import theme

#: The large window gets this long to paint itself at its new place, before the two change over.
LAND_MS = 70
#: Movement older than this no longer counts for a throw.
_RECENT_S = 0.09
#: Slower than this, in points a second, it is put down and not thrown.
_THROW_SPEED = 300.0
#: How far a throw goes on: this many seconds at the speed it had.
_THROW_SIDE_S, _THROW_HEIGHT_S = 0.2, 0.3


class Speed:
    """How fast the hand moved at the end of a drag."""

    def __init__(self) -> None:
        self._points: deque[tuple[float, QPoint]] = deque(maxlen=12)

    def note(self, point: QPoint) -> None:
        self._points.append((time.monotonic(), QPoint(point)))

    def now(self) -> QPointF:
        end = time.monotonic()
        recent = [(at, point) for at, point in self._points if end - at <= _RECENT_S]
        if len(recent) < 2 or recent[-1][0] <= recent[0][0]:
            return QPointF()
        way = recent[-1][1] - recent[0][1]
        speed = QPointF(way) / (recent[-1][0] - recent[0][0])
        return speed if speed.manhattanLength() >= _THROW_SPEED else QPointF()


def side(place: QRect, room: QRect, speed: QPointF, over: int) -> QPoint:
    """Where the magnet pulls it: the side it is nearer to, or the one it is thrown to.

    It may stand over the edge of the screen by this much, which is its clear margin.
    """
    aim = place.x() + place.width() / 2 + speed.x() * _THROW_SIDE_S
    left = aim < room.x() + room.width() / 2
    x = room.x() - over if left else room.x() + room.width() - place.width() + over
    y = round(place.y() + speed.y() * _THROW_HEIGHT_S)
    return QPoint(x, min(max(y, room.y()), room.y() + room.height() - place.height()))


class Carried(QWidget):
    """A picture of the icon or the bar in a window of its own. It takes no clicks."""

    def __init__(self, paint: Callable[[QPainter], None], place: QRect) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._paint = paint
        self._glide: QVariantAnimation | None = None
        # The face goes on to blink and to look around.
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self.update)
        self._timer.start()
        self.setGeometry(place)
        self.setWindowOpacity(0.0)  # painted, but not to be seen yet
        self.show()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        self._paint(painter)
        painter.end()

    def glide(self, goal: QPoint, done: Callable[[], None]) -> None:
        """Go there. It leaves fast, and the edge of the screen pulls it in at the end."""
        start = self.pos()
        way = goal - start
        if theme.reduced_motion() or way.manhattanLength() < 2:
            self.move(goal)
            done()
            return
        across = QEasingCurve(QEasingCurve.Type.OutBack)
        across.setOvershoot(0.8)
        down = QEasingCurve(QEasingCurve.Type.OutCubic)

        def step(part: float) -> None:
            self.move(
                round(start.x() + way.x() * across.valueForProgress(part)),
                round(start.y() + way.y() * down.valueForProgress(part)),
            )

        motion = QVariantAnimation(self)
        motion.setStartValue(0.0)
        motion.setEndValue(1.0)
        motion.setDuration(min(520, 240 + way.manhattanLength() // 4))
        motion.valueChanged.connect(step)
        motion.finished.connect(done)
        self._glide = motion
        motion.start()

    def drop(self) -> None:
        if self._glide is not None:
            self._glide.blockSignals(True)
            self._glide.stop()
        self._timer.stop()
        self.hide()
        self.deleteLater()
