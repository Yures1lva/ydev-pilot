"""The face of Ydev Pilot: a metal head with a visor, and eyes for every state."""

from __future__ import annotations

import math
import random
import time
from dataclasses import astuple, dataclass

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ydev_pilot.overlay import theme
from ydev_pilot.overlay.theme import rgba

TICK_MS = 33
BLINK_SECONDS = 0.22
#: Between two blinks of a face that has nothing to do. In between it costs nothing.
REST_MS = (2600, 5200)
#: How much of the way to a new look the face goes per tick.
_EASE = 0.28


@dataclass
class Look:
    """Everything in units of the radius: the eyes, where they look, and their slant in degrees."""

    eye_width: float = 0.17
    eye_height: float = 0.36
    gaze_x: float = 0.0
    gaze_y: float = 0.0
    slant: float = 0.0
    #: How far the eyes bend up into a smile, and how much higher one stands than the other.
    smile: float = 0.0
    doubt: float = 0.0


LOOKS = {
    "idle": Look(),
    "listening": Look(eye_width=0.2, eye_height=0.46),
    "thinking": Look(eye_height=0.3, gaze_y=-0.1),
    # It looks down at its hands.
    "acting": Look(eye_width=0.2, eye_height=0.28, gaze_y=0.1, slant=8.0),
    "speaking": Look(eye_height=0.3, gaze_y=-0.09),
    # The question stands at the top right of the screen.
    "asking": Look(eye_width=0.21, eye_height=0.44, gaze_x=0.13, gaze_y=-0.09),
    "paused": Look(eye_width=0.27, eye_height=0.07),
    "error": Look(eye_width=0.2, eye_height=0.26, slant=-20.0, doubt=0.07),
    "done": Look(eye_width=0.34, eye_height=0.1, smile=0.17),
}
#: These stand still once the face has settled.
_STILL = frozenset({"idle", "paused", "error", "done"})
#: A quieter microphone moves nothing. It is on all the time, so this saves a lot of work.
_QUIET = 0.02

WHITE = QColor("#F5F7FA")
#: The color of the eyes tells the state.
LIGHTS = {
    "idle": WHITE,
    "listening": QColor("#60A5FA"),
    "thinking": QColor("#A78BFA"),
    "acting": QColor("#63ECD4"),
    "speaking": QColor("#5BD5F5"),
    "asking": QColor("#FBBF24"),
    "paused": QColor("#94A3B8"),
    "error": QColor("#F87171"),
    "done": QColor("#4ADE80"),
}


class Face(QObject):
    """Moves and paints the face for the widget that shows it."""

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner)
        self._owner = owner
        self.mood = "idle"
        self.level = 0.0
        self.look = Look()
        self._since = time.monotonic()
        self._blink_at: float | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._rest = QTimer(self)
        self._rest.setSingleShot(True)
        self._rest.timeout.connect(self._blink)

    def set_mood(self, mood: str) -> None:
        mood = mood if mood in LOOKS else "idle"
        if mood == self.mood:
            return
        self.mood = mood
        self._since = time.monotonic()
        self.wake()

    def set_level(self, level: float) -> None:
        self.level = max(0.0, min(1.0, float(level)))
        if self.mood == "listening" and self.level > _QUIET and not self.moving:
            self.wake()

    @property
    def _resting(self) -> bool:
        return self.mood in _STILL or (self.mood == "listening" and self.level <= _QUIET)

    @property
    def moving(self) -> bool:
        return self._timer.isActive()

    def wake(self) -> None:
        """Start to move, as far as there is something to show."""
        if theme.reduced_motion():
            self.sleep()
            self.look = Look(*astuple(LOOKS[self.mood]))
        elif self._owner.isVisible():
            self._timer.start()
        self._owner.update()

    def sleep(self) -> None:
        self._timer.stop()
        self._rest.stop()
        self._blink_at = None

    def _blink(self) -> None:
        self._blink_at = time.monotonic()
        self.wake()

    def _tick(self) -> None:
        if not self._owner.isVisible():
            self.sleep()
            return
        settled = self._approach(LOOKS[self.mood])
        if self._blink_at is not None and time.monotonic() - self._blink_at >= BLINK_SECONDS:
            self._blink_at = None
        if self._resting and settled and self._blink_at is None:
            self._timer.stop()
            if self.mood in {"idle", "listening"}:
                self._rest.start(random.randint(*REST_MS))
        self._owner.update()

    def _approach(self, goal: Look) -> bool:
        now, wanted = astuple(self.look), astuple(goal)
        if all(abs(a - b) < 0.004 for a, b in zip(now, wanted, strict=True)):
            self.look = Look(*wanted)
            return True
        self.look = Look(*(a + (b - a) * _EASE for a, b in zip(now, wanted, strict=True)))
        return False

    def paint(self, painter: QPainter, center: QPointF, radius: float) -> None:
        """Paint the face. With its hop and its badge it reaches 1.3 times the radius."""
        still = theme.reduced_motion()
        clock = 0.0 if still else time.monotonic() - self._since
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.mood == "asking":
            # Two small hops, then a rest.
            hop = clock % 1.6
            if hop < 0.7:
                center = center - QPointF(0.0, 0.16 * radius * abs(math.sin(hop / 0.35 * math.pi)))
        self._paint_head(painter, center, radius)
        self._paint_eyes(painter, center, radius, clock)
        if self.mood == "asking":
            spot = center + QPointF(0.84 * radius, -0.84 * radius)
            painter.setPen(QPen(QColor("#181F2A"), 0.1 * radius))
            painter.setBrush(LIGHTS["asking"])
            painter.drawEllipse(spot, 0.25 * radius, 0.25 * radius)
        painter.restore()

    def _paint_head(self, painter: QPainter, center: QPointF, radius: float) -> None:
        shade = QLinearGradient(center - QPointF(0.0, radius), center + QPointF(0.0, radius))
        for at, color in ((0.0, "#A3AEC0"), (0.3, "#5C6980"), (0.65, "#3B485B"), (1.0, "#66738A")):
            shade.setColorAt(at, QColor(color))
        painter.setPen(QPen(QColor("#12161D"), max(0.8, 0.045 * radius)))
        painter.setBrush(shade)
        painter.drawEllipse(center, radius, radius)
        visor = QRectF(-0.79 * radius, -0.46 * radius, 1.58 * radius, 0.92 * radius)
        painter.setPen(QPen(QColor(255, 255, 255, 46), max(0.5, 0.025 * radius)))
        painter.setBrush(QColor("#05070B"))
        painter.drawRoundedRect(visor.translated(center), 0.46 * radius, 0.46 * radius)

    def _paint_eyes(
        self, painter: QPainter, center: QPointF, radius: float, clock: float
    ) -> None:
        look = self.look
        gaze_x, height = look.gaze_x, look.eye_height
        if self.mood == "thinking":
            gaze_x += 0.14 * math.sin(clock * 2.4)
        elif self.mood == "acting":
            gaze_x += 0.05 * math.sin(clock * 5.0)
        elif self.mood == "listening":
            # The louder the voice, the wider the eyes.
            height += 0.15 * min(1.0, 3.0 * self.level)
        if self._blink_at is not None:
            part = min(1.0, (time.monotonic() - self._blink_at) / BLINK_SECONDS)
            height = max(0.05, height * (1.0 - math.sin(math.pi * part)))
        light = LIGHTS[self.mood]
        if self.mood in {"asking", "speaking"}:
            light = light.lighter(112 + round(12 * math.sin(clock * 4.0)))
        for side in (-1.0, 1.0):
            painter.save()
            painter.translate(
                center
                + QPointF(
                    (gaze_x + side * 0.3) * radius, (look.gaze_y - side * look.doubt) * radius
                )
            )
            painter.rotate(side * look.slant)
            wide, high = look.eye_width * radius, height * radius
            thick = min(wide, high)
            eye = QPainterPath()
            if look.smile > 0.02:
                bend = look.smile * radius
                eye.moveTo(-(wide - thick) / 2, bend / 2)
                eye.quadTo(0.0, -1.5 * bend, (wide - thick) / 2, bend / 2)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(light, thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            else:
                eye.addRoundedRect(QRectF(-wide / 2, -high / 2, wide, high), thick / 2, thick / 2)
                painter.setPen(QPen(rgba(light, 70), 0.1 * radius))
                painter.setBrush(light)
            painter.drawPath(eye)
            painter.restore()
        if self.mood == "speaking":
            open_ = 0.04 + 0.09 * abs(math.sin(clock * 9.0) * math.sin(clock * 3.7 + 1.0))
            mouth = QRectF(-0.17 * radius, -open_ * radius, 0.34 * radius, 2 * open_ * radius)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(light)
            painter.drawRoundedRect(
                mouth.translated(center + QPointF(0.0, 0.28 * radius)),
                open_ * radius,
                open_ * radius,
            )


class StatusFace(QWidget):
    """The small face in the bar."""

    RADIUS = 11.5

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(30, 30)
        #: The face is on its way between the icon and the bar and is painted there.
        self.travels = False
        self.face = Face(self)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.face.wake()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self.face.sleep()

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self.travels:
            self.face.paint(QPainter(self), self.middle, self.RADIUS)

    @property
    def middle(self) -> QPointF:
        return QPointF(self.width() / 2, self.height() / 2)
