"""The bar grows out of the floating icon and goes back into it, as one shape."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsEffect, QWidget

from ydev_pilot.overlay.face import Face
from ydev_pilot.overlay.theme import Palette

OPEN_MS = 380
CLOSE_MS = 300
#: The controls come in and leave while the shape is at least this far open.
_CONTENT_FROM = 0.72
#: The glass is there from this part of the way on. Before that there is only the face.
_GLASS_BY = 0.16
_SLIDE = 14.0


def curve(opening: bool) -> QEasingCurve:
    """Opening starts fast and lands softly. Closing leaves softly and lands softly."""
    easing = QEasingCurve(QEasingCurve.Type.BezierSpline)
    first, second = ((0.2, 0.75), (0.2, 1.0)) if opening else ((0.45, 0.0), (0.15, 1.0))
    easing.addCubicBezierSegment(QPointF(*first), QPointF(*second), QPointF(1.0, 1.0))
    return easing


def _between(a: float, b: float, part: float) -> float:
    return a + (b - a) * part


def _part(value: float, start: float, end: float) -> float:
    return max(0.0, min(1.0, (value - start) / (end - start)))


def _faded(picture: QPixmap, opacity: float) -> QPixmap:
    # The opacity of a painter does not add up with CompositionMode_Plus, so it is applied here.
    result = QPixmap(picture)
    painter = QPainter(result)
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    painter.fillRect(result.rect(), QColor(0, 0, 0, round(255 * opacity)))
    painter.end()
    return result


class Morph(QGraphicsEffect):
    """Paints the bar part of the way between the icon and its whole size.

    The bar keeps its place and its size, so nothing in it is laid out again and the window never
    moves. ``ends`` gives the middle and the radius of the face in the icon and in the bar.
    """

    def __init__(
        self,
        bar: QWidget,
        palette: Palette,
        radius: float,
        face: Face,
        ends: Callable[[], tuple[QPointF, float, QPointF, float]],
        open_: float,
    ) -> None:
        super().__init__(bar)
        self._bar = bar
        self._p = palette
        self._radius = radius
        self._face = face
        self._ends = ends
        self.open = open_

    def set_open(self, value: float) -> None:
        self.open = float(value)
        self.update()

    def shape(self) -> QRectF:
        """The glass at this moment."""
        body = QRectF(self._bar.body_rect).adjusted(0, 0, -1, -1)
        center, radius, _, _ = self._ends()
        start = QRectF(center.x() - radius, center.y() - radius, 2 * radius, 2 * radius)
        return QRectF(
            QPointF(
                _between(start.left(), body.left(), self.open),
                _between(start.top(), body.top(), self.open),
            ),
            QPointF(
                _between(start.right(), body.right(), self.open),
                _between(start.bottom(), body.bottom(), self.open),
            ),
        )

    def draw(self, painter: QPainter) -> None:
        offset = QPoint()
        source = self.sourcePixmap(
            Qt.CoordinateSystem.LogicalCoordinates, offset, QGraphicsEffect.PixmapPadMode.NoPad
        )
        body = self.shape()
        corner = min(self._radius, body.height() / 2)
        glass = QPainterPath()
        glass.addRoundedRect(body, corner, corner)
        start, small, end, large = self._ends()
        content = _part(self.open, _CONTENT_FROM, 1.0)
        # The glass and the controls are blended on their own, so the glass keeps its strength.
        layer = QPixmap(source.size())
        layer.setDevicePixelRatio(source.devicePixelRatio())
        layer.fill(QColor(0, 0, 0, 0))
        blend = QPainter(layer)
        blend.setRenderHint(QPainter.RenderHint.Antialiasing)
        blend.translate(-offset)
        blend.setOpacity(1.0 - content)
        blend.setPen(QPen(self._p.border, 1.0))
        blend.setBrush(self._p.panel)
        blend.drawPath(glass)
        if content > 0.0:
            side = 1.0 if end.x() <= start.x() else -1.0
            slide = QPointF(side * _SLIDE * (1.0 - content), 0.0)
            blend.setClipPath(glass)
            blend.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
            blend.setOpacity(1.0)
            blend.drawPixmap(QPointF(offset) - slide, _faded(source, content))
        blend.end()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(_part(self.open, 0.0, _GLASS_BY))
        painter.drawPixmap(offset, layer)
        painter.setOpacity(1.0)
        middle = QPointF(
            _between(start.x(), end.x(), self.open), _between(start.y(), end.y(), self.open)
        )
        self._face.paint(painter, middle, _between(small, large, self.open))
        painter.restore()
