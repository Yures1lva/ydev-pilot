"""A small, blurred picture of a covered window that shows where Ydev Pilot acts in it."""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QFontMetrics, QImage, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from ydev_pilot.interfaces import Behind
from ydev_pilot.overlay import theme
from ydev_pilot.overlay.theme import Palette, font, rgba

PICTURE = (260, 170)
EDGE = 12
CAPTION = 20
GAP = 24
STAY_MS = 1800


class Miniature(QWidget):
    """Lies in the layer of the arrow, which lets every click through and is in no screenshot.

    A dashed ring stands for a wait, a full one with a dot for a button that was pressed.
    """

    dropped = Signal()

    def __init__(self, palette: Palette, layer: QWidget) -> None:
        super().__init__(layer)
        self._p = palette
        self.behind: Behind | None = None
        self._image = QImage()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._stay = QTimer(self)
        self._stay.setSingleShot(True)
        self._stay.setInterval(STAY_MS)
        self._stay.timeout.connect(self.drop)
        self.hide()

    def show_behind(self, behind: Behind, room: QRect, avoid: Iterable[QRect]) -> bool:
        """Show it in a free corner of the room, or not at all when there is none."""
        small = behind.image
        if min(small.size) < 1:
            return False
        shrink = min(PICTURE[0] / small.width, PICTURE[1] / small.height)
        wide, high = max(1, round(small.width * shrink)), max(1, round(small.height * shrink))
        size = (max(wide, 120) + 2 * EDGE, high + 2 * EDGE + CAPTION)
        corner = _corner(room, size, [area for area in avoid if not area.isEmpty()])
        if corner is None:
            self.drop()
            return False
        self.behind = behind
        data = small.tobytes()
        self._image = QImage(
            data, small.width, small.height, 3 * small.width, QImage.Format.Format_RGB888
        ).copy()
        self.setGeometry(corner)
        self._stay.stop()
        if behind.pressed:
            self._stay.start()
        self.show()
        self.update()
        return True

    def drop(self) -> None:
        """Take it away and forget the picture."""
        self._stay.stop()
        self.behind = None
        self._image = QImage()
        self.hide()
        self.dropped.emit()

    @property
    def picture_rect(self) -> QRectF:
        return QRectF(self.rect().adjusted(EDGE, EDGE, -EDGE, -EDGE - CAPTION))

    @property
    def ring_rect(self) -> QRectF:
        """The ring around the control. It stays large enough to be seen, inside the picture."""
        if self.behind is None:
            return QRectF()
        inside = self.picture_rect
        x, y, width, height = self.behind.spot
        middle = QPointF(
            inside.x() + (x + width / 2) * inside.width(),
            inside.y() + (y + height / 2) * inside.height(),
        )
        ring = QRectF(
            0, 0, max(16.0, width * inside.width() + 6), max(16.0, height * inside.height() + 6)
        )
        ring.moveCenter(middle)
        return ring.intersected(inside)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if self.behind is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        theme.draw_glass(painter, self.rect(), 14, self._p.panel, self._p.border)
        inside = self.picture_rect
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(inside, 6, 6)
        painter.setClipPath(clip)
        painter.drawImage(inside, self._image)
        painter.restore()

        ring, pressed = self.ring_rect, self.behind.pressed
        painter.setBrush(rgba(self._p.accent, 60 if pressed else 24))
        # The whole line below keeps the ring visible on a picture of the same color.
        for color, thick, dashed in (
            (rgba(self._p.panel, 220), 5.0, False),
            (self._p.accent, 2.5, not pressed),
        ):
            pen = QPen(color, thick)
            if dashed:
                pen.setDashPattern([2.0, 1.4])
                pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            painter.setPen(pen)
            painter.drawRoundedRect(ring, 6, 6)
            painter.setBrush(Qt.BrushStyle.NoBrush)
        if pressed:
            painter.setPen(QPen(self._p.panel, 1.5))
            painter.setBrush(self._p.accent)
            painter.drawEllipse(ring.center(), 4.0, 4.0)

        painter.setFont(font(theme.FONT_SMALL_PX))
        painter.setPen(self._p.text)
        line = QRect(EDGE, self.height() - EDGE - CAPTION + 4, self.width() - 2 * EDGE, CAPTION)
        name = QFontMetrics(painter.font()).elidedText(
            self.behind.app, Qt.TextElideMode.ElideRight, line.width()
        )
        painter.drawText(line, Qt.AlignmentFlag.AlignCenter, name)


def _corner(room: QRect, size: tuple[int, int], avoid: list[QRect]) -> QRect | None:
    """A corner where it lies on none of these. The cards come at the top right, so that is last."""
    left, right = room.left() + GAP, room.right() + 1 - GAP - size[0]
    top, bottom = room.top() + GAP, room.bottom() + 1 - GAP - size[1]
    for x, y in ((left, bottom), (left, top), (right, bottom), (right, top)):
        place = QRect(x, y, *size)
        if room.contains(place) and not any(place.intersects(area) for area in avoid):
            return place
    return None
