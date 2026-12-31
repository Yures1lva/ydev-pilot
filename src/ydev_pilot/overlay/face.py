"""The face of Ydev Pilot: a metal head with a visor, and lights and eyes for every state."""

from __future__ import annotations

import math
import random
import time
from dataclasses import astuple, dataclass

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QConicalGradient, QLinearGradient, QPainter, QPainterPath, QPen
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
    "acting": Look(eye_width=0.2, eye_height=0.25, slant=14.0),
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

BLUE, MINT = QColor("#60A5FA"), QColor("#63ECD4")
#: The lights in the rim. A face with nothing to do shows blue and mint.
LIGHTS = {
    "listening": BLUE,
    "thinking": QColor("#A78BFA"),
    "acting": MINT,
    "speaking": QColor("#5BD5F5"),
    "asking": QColor("#FBBF24"),
    "paused": QColor("#94A3B8"),
    "error": QColor("#F87171"),
    "done": QColor("#4ADE80"),
}
#: The rim goes from the head, 1.0, to here.
_RIM = 1.17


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
        """Paint the face. Its waves and its badge reach 1.42 times the radius."""
        still = theme.reduced_motion()
        clock = 0.0 if still else time.monotonic() - self._since
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self.mood == "asking":
            # Two small hops, then a rest.
            hop = clock % 1.6
            if hop < 0.7:
                center = center - QPointF(0.0, 0.16 * radius * abs(math.sin(hop / 0.35 * math.pi)))
        elif self.mood == "listening" and not self._resting:
            self._paint_waves(painter, center, radius, clock)
        self._paint_head(painter, center, radius)
        self._paint_lights(painter, center, radius, clock)
        self._paint_eyes(painter, center, radius, clock)
        if self.mood == "asking":
            spot = center + QPointF(0.84 * radius, -0.84 * radius)
            painter.setPen(QPen(QColor("#181F2A"), 0.1 * radius))
            painter.setBrush(LIGHTS["asking"])
            painter.drawEllipse(spot, 0.25 * radius, 0.25 * radius)
        painter.restore()

    def _paint_waves(
        self, painter: QPainter, center: QPointF, radius: float, clock: float
    ) -> None:
        # The louder the voice, the clearer the waves go out.
        loud = min(1.0, 0.25 + 2.5 * self.level)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for shift in (0.0, 0.5):
            phase = (clock / 1.5 + shift) % 1.0
            alpha = round(210 * loud * (1.0 - phase))
            painter.setPen(QPen(rgba(LIGHTS["listening"], alpha), max(1.2, 0.09 * radius)))
            reach = radius * (_RIM + 0.19 * phase)
            painter.drawEllipse(center, reach, reach)

    def _paint_head(self, painter: QPainter, center: QPointF, radius: float) -> None:
        def metal(reach: float, *stops: tuple[float, str]) -> QLinearGradient:
            down = QPointF(0.0, reach * radius)
            shade = QLinearGradient(center - down, center + down)
            for at, color in stops:
                shade.setColorAt(at, QColor(color))
            return shade

        painter.setPen(QPen(QColor(255, 255, 255, 70), max(0.8, 0.03 * radius)))
        painter.setBrush(metal(_RIM, (0.0, "#59606C"), (0.5, "#363B45"), (1.0, "#262A32")))
        painter.drawEllipse(center, _RIM * radius, _RIM * radius)
        painter.setPen(QPen(QColor("#12161D"), max(0.6, 0.045 * radius)))
        painter.setBrush(
            metal(1.0, (0.0, "#98A3B5"), (0.3, "#5C6980"), (0.6, "#3B485B"), (1.0, "#6B7890"))
        )
        painter.drawEllipse(center, radius, radius)
        visor = QRectF(-0.79 * radius, -0.46 * radius, 1.58 * radius, 0.92 * radius)
        painter.setPen(QPen(QColor(255, 255, 255, 46), max(0.5, 0.025 * radius)))
        painter.setBrush(QColor("#05070B"))
        painter.drawRoundedRect(visor.translated(center), 0.46 * radius, 0.46 * radius)

    def _paint_lights(
        self, painter: QPainter, center: QPointF, radius: float, clock: float
    ) -> None:
        """The lights in the rim. Angles count from the right, against the clock."""
        around = 0.5 * (1.0 + _RIM) * radius
        box = QRectF(center.x() - around, center.y() - around, 2 * around, 2 * around)
        width = max(1.3, 0.075 * radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        def arc(brush: QColor | QConicalGradient, middle: float, length: float) -> None:
            # A wide, faint line below the light is its glow.
            pen = QPen(brush, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            if isinstance(brush, QColor):
                painter.setPen(
                    QPen(
                        rgba(brush, round(brush.alpha() * 0.28)),
                        2.0 * width,
                        Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap,
                    )
                )
                painter.drawArc(box, round((middle - length / 2) * 16), round(length * 16))
            painter.setPen(pen)
            painter.drawArc(box, round((middle - length / 2) * 16), round(length * 16))

        if self.mood == "idle":
            arc(BLUE, 90.0, 40.0)
            arc(MINT, 270.0, 18.0)
            for middle, sign in ((0.0, 1.0), (180.0, -1.0)):
                for piece in range(8):
                    # Blue at the top of each side, mint at its bottom.
                    part = piece / 7
                    arc(
                        QColor.fromRgbF(
                            BLUE.redF() + (MINT.redF() - BLUE.redF()) * part,
                            BLUE.greenF() + (MINT.greenF() - BLUE.greenF()) * part,
                            BLUE.blueF() + (MINT.blueF() - BLUE.blueF()) * part,
                        ),
                        middle + sign * (21.0 - 42.0 * part),
                        6.5,
                    )
            return
        light = QColor(LIGHTS[self.mood])
        if self.mood == "thinking":
            # One light runs around the rim with a fading tail.
            arc(rgba(light, 45), 0.0, 360.0)
            head = (-clock * 170.0) % 360.0
            tail = QConicalGradient(center, head)
            tail.setColorAt(0.0, light)
            tail.setColorAt(0.12, light)
            tail.setColorAt(0.55, rgba(light, 0))
            tail.setColorAt(1.0, rgba(light, 0))
            arc(tail, head + 100.0, 200.0)
        elif self.mood == "acting":
            strength = 190 + round(65 * math.sin(clock * 5.0))
            for middle in (0.0, 90.0, 180.0, 270.0):
                arc(rgba(light, strength), middle, 46.0)
        elif self.mood in {"paused", "error"}:
            for middle in (0.0, 180.0):
                arc(light, middle, 60.0)
        else:
            strength = {
                "listening": 150 + round(105 * min(1.0, 3.0 * self.level)),
                "speaking": 175 + round(80 * math.sin(clock * 6.0)),
                "asking": 185 + round(70 * math.sin(clock * 4.0)),
            }.get(self.mood, 255)
            arc(rgba(light, strength), 0.0, 360.0)

    def _paint_eyes(
        self, painter: QPainter, center: QPointF, radius: float, clock: float
    ) -> None:
        look = self.look
        gaze_x, height = look.gaze_x, look.eye_height
        if self.mood == "thinking":
            gaze_x += 0.14 * math.sin(clock * 2.4)
        elif self.mood == "acting":
            gaze_x += 0.05 * math.sin(clock * 5.0)
        if self._blink_at is not None:
            part = min(1.0, (time.monotonic() - self._blink_at) / BLINK_SECONDS)
            height = max(0.05, height * (1.0 - math.sin(math.pi * part)))
        white = QColor("#F5F7FA")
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
                painter.setPen(QPen(white, thick, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            else:
                eye.addRoundedRect(QRectF(-wide / 2, -high / 2, wide, high), thick / 2, thick / 2)
                painter.setPen(QPen(rgba(white, 50), 0.07 * radius))
                painter.setBrush(white)
            painter.drawPath(eye)
            painter.restore()
        if self.mood == "speaking":
            open_ = 0.04 + 0.09 * abs(math.sin(clock * 9.0) * math.sin(clock * 3.7 + 1.0))
            mouth = QRectF(-0.17 * radius, -open_ * radius, 0.34 * radius, 2 * open_ * radius)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(white)
            painter.drawRoundedRect(
                mouth.translated(center + QPointF(0.0, 0.28 * radius)),
                open_ * radius,
                open_ * radius,
            )


class StatusFace(QWidget):
    """The small face in the bar."""

    RADIUS = 10.5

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
