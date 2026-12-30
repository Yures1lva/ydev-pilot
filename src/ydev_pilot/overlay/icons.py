"""The icons of Ydev Pilot: one set, drawn with the same round line on a grid of 24."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

GRID = 24.0
LINE = 2.0


def _lines(path: QPainterPath, *points: tuple[float, float]) -> None:
    path.moveTo(*points[0])
    for point in points[1:]:
        path.lineTo(*point)


def _arc(path: QPainterPath, x: float, y: float, radius: float, start: float, by: float) -> None:
    """An arc around a point. The angles go against the clock, from three o'clock."""
    box = QRectF(x - radius, y - radius, 2 * radius, 2 * radius)
    path.arcMoveTo(box, start)
    path.arcTo(box, start, by)


def _mic(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(9.0, 3.0, 6.0, 11.5), 3.0, 3.0)
    _arc(path, 12.0, 11.0, 6.5, 180.0, 180.0)
    _lines(path, (12.0, 17.5), (12.0, 21.0))


def _horn(path: QPainterPath) -> None:
    _lines(path, (11.0, 5.0), (6.8, 8.8), (3.5, 8.8), (3.5, 15.2), (6.8, 15.2), (11.0, 19.0))
    path.closeSubpath()


def _speaker(path: QPainterPath) -> None:
    _horn(path)
    _arc(path, 11.5, 12.0, 4.6, -40.0, 80.0)
    _arc(path, 11.5, 12.0, 8.8, -45.0, 90.0)


def _speaker_off(path: QPainterPath) -> None:
    _horn(path)
    _lines(path, (15.5, 9.5), (20.5, 14.5))
    _lines(path, (20.5, 9.5), (15.5, 14.5))


def _history(path: QPainterPath) -> None:
    _arc(path, 12.0, 12.0, 8.5, 180.0, 315.0)
    path.lineTo(3.5, 8.4)
    _lines(path, (3.5, 3.8), (3.5, 8.4), (8.1, 8.4))
    _lines(path, (12.0, 7.6), (12.0, 12.2), (15.2, 14.0))


def _settings(path: QPainterPath) -> None:
    for y, knob in ((7.5, 15.0), (16.5, 9.0)):
        path.addEllipse(QPointF(knob, y), 2.6, 2.6)
        _lines(path, (3.8, y), (knob - 2.6, y))
        _lines(path, (knob + 2.6, y), (20.2, y))


def _fold(path: QPainterPath) -> None:
    _lines(path, (6.0, 9.3), (12.0, 15.3), (18.0, 9.3))


def _close(path: QPainterPath) -> None:
    _lines(path, (6.8, 6.8), (17.2, 17.2))
    _lines(path, (17.2, 6.8), (6.8, 17.2))


def _stop(path: QPainterPath) -> None:
    path.addRoundedRect(QRectF(7.0, 7.0, 10.0, 10.0), 2.2, 2.2)


def _pause(path: QPainterPath) -> None:
    for x in (9.0, 15.0):
        _lines(path, (x, 7.0), (x, 17.0))


def _resume(path: QPainterPath) -> None:
    _lines(path, (8.5, 6.5), (17.5, 12.0), (8.5, 17.5))
    path.closeSubpath()


_SHAPES: dict[str, Callable[[QPainterPath], None]] = {
    "mic": _mic,
    "mic_off": _mic,
    "speaker": _speaker,
    "speaker_off": _speaker_off,
    "history": _history,
    "settings": _settings,
    "fold": _fold,
    "close": _close,
    "stop": _stop,
    "pause": _pause,
    "resume": _resume,
}
NAMES = tuple(_SHAPES)


def pixmap(name: str, color: QColor, size: int = 20, scale: int = 2) -> QPixmap:
    image = QPixmap(size * scale, size * scale)
    image.fill(QColor(0, 0, 0, 0))
    image.setDevicePixelRatio(float(scale))
    path = QPainterPath()
    _SHAPES[name](path)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / GRID, size / GRID)

    def pen(width: float) -> QPen:
        return QPen(
            color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin
        )

    painter.setPen(pen(LINE))
    painter.setBrush(color if name == "stop" else Qt.BrushStyle.NoBrush)
    painter.drawPath(path)
    if name == "mic_off":
        # A clear edge keeps the stroke apart from the microphone behind it.
        slash = QPointF(4.5, 3.5), QPointF(19.5, 20.5)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.setPen(pen(2.5 * LINE))
        painter.drawLine(*slash)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setPen(pen(LINE))
        painter.drawLine(*slash)
    painter.end()
    return image


def icon(name: str, color: QColor, size: int = 20) -> QIcon:
    result = QIcon()
    for scale in (1, 2):
        result.addPixmap(pixmap(name, color, size, scale))
    return result
