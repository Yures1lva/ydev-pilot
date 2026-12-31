"""The two hands of Ydev Pilot: plain silhouettes that show what is being done."""

from __future__ import annotations

import math
import random
import time
from collections.abc import Iterable
from dataclasses import astuple, dataclass, field, replace
from typing import Any

from PySide6.QtCore import QLineF, QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ydev_pilot.overlay import theme

TICK_MS = 33
#: Seconds from one gesture to the next. The fingers move over, nothing jumps.
BLEND_SECONDS = 0.22
#: Hands with nothing to do float once and then rest this long. Resting costs nothing.
REST_MS = (5000, 9000)

LIGHT, DARK = QColor("#F5F7FA"), QColor("#181F2A")
PRESSED = QColor("#63ECD4")

#: Seconds of one round of each gesture.
CYCLES = {
    "rest": 2.5,
    "type": 0.6,
    "click": 1.2,
    "touch": 0.8,
    "drag": 1.0,
    "scroll": 1.2,
    "done": 1.5,
}
_PROPS = {"type": "keyboard", "click": "mouse", "touch": "ring"}
_KINDS = {
    "click": "click",
    "double_click": "click",
    "right_click": "click",
    "type": "type",
    "key": "type",
    "drag": "drag",
    "scroll": "scroll",
    "wait": "rest",
    "done": "rest",
    "ask": "rest",
}


def gesture_for(commands: Iterable[dict[str, Any]]) -> str:
    """The gesture for a list of steps. A step that the hands do not know is a touch."""
    kinds = [_KINDS.get(str(command.get("kind", "")), "touch") for command in commands]
    return next((kind for kind in kinds if kind != "rest"), "rest")


@dataclass
class Hand:
    """The right hand, in units of its height. The left one is its mirror image.

    Each finger goes from 0, bent, to 1, straight.
    """

    x: float = 0.62
    y: float = 0.0
    turn: float = 8.0
    index: float = 1.0
    middle: float = 1.0
    ring: float = 1.0
    little: float = 1.0
    thumb: float = 1.0
    #: 1 is an open hand, 0 a fist seen from its side, with the thumb up.
    open: float = 1.0


@dataclass
class Pose:
    left: Hand = field(default_factory=Hand)
    right: Hand = field(default_factory=Hand)
    #: How hard the finger presses. It drives the small rays and the lit button.
    press: float = 0.0
    #: Where the pressing finger is, and how far the mouse has gone aside.
    x: float = 0.0
    y: float = 0.0


def _bump(part: float, start: float, end: float) -> float:
    """0 outside of this part of the round, and one soft rise and fall inside."""
    return math.sin(math.pi * (part - start) / (end - start)) if start < part < end else 0.0


def _slope(part: float, start: float, end: float) -> float:
    part = max(0.0, min(1.0, (part - start) / (end - start)))
    return part * part * (3.0 - 2.0 * part)


def _pointing(hand: Hand, amount: float) -> Hand:
    bent = 1.0 - 0.85 * amount
    return replace(hand, index=1.0 + 0.1 * amount, middle=bent, ring=bent, little=bent)


def pose(gesture: str, seconds: float) -> Pose:
    """Where the hands are at this moment of a gesture."""
    part = (seconds / CYCLES[gesture]) % 1.0
    if gesture == "type":
        first, second = _bump(part, 0.0, 0.5), _bump(part, 0.5, 1.0)
        on_keys = Hand(x=0.66, y=0.22, turn=-6.0, thumb=0.8)
        return Pose(
            replace(_pointing(on_keys, first), y=0.22 - 0.12 * first),
            replace(_pointing(on_keys, second), y=0.22 - 0.12 * second),
            max(first, second),
            -0.6 if first > second else 0.6,
            -0.44,
        )
    if gesture == "click":
        aside = 0.12 * math.sin(2 * math.pi * part)
        press = _bump(part, 0.52, 0.8)
        right = Hand(0.58 + aside, 0.24, -4.0, 1.0 - 0.18 * press, 0.95, 0.6, 0.5, 0.75)
        return Pose(Hand(y=0.08), right, press, 0.52 + aside, -0.56)
    if gesture == "touch":
        press = _bump(part, 0.3, 0.85)
        right = replace(_pointing(Hand(x=0.71, turn=12.0, thumb=0.35), 1.0), y=0.24 - 0.1 * press)
        return Pose(Hand(y=0.08), right, press, 0.56, -0.4)
    if gesture == "drag":
        closed = _slope(part, 0.0, 0.2) - _slope(part, 0.7, 0.9)
        way = _slope(part, 0.2, 0.7) - _slope(part, 0.85, 1.0)
        bent = 1.0 - 0.85 * closed
        right = Hand(0.44 + 0.36 * way, 0.04 * closed, 4.0, bent, bent, bent, bent, bent)
        return Pose(Hand(y=0.04), right)
    if gesture == "scroll":
        swipe = math.sin(2 * math.pi * part)
        right = Hand(0.62, 0.05 + 0.12 * swipe, 0.0, 1.0, 1.0, 0.2, 0.15, 0.4)
        return Pose(Hand(y=0.04), right)
    if gesture == "done":
        up = 0.1 * math.sin(math.pi * min(1.0, part / 0.45))
        thumb = Hand(0.72, 0.1 - up, 82.0, 0.42, 0.5, 0.45, 0.45, 1.05, 0.0)
        return Pose(thumb, replace(thumb))
    # The hands float one after the other, not in step.
    wave = 2 * math.pi * part
    return Pose(
        Hand(y=-0.06 * math.sin(wave), turn=8.0 + 3.0 * math.sin(wave)),
        Hand(y=0.05 * math.sin(wave), turn=8.0 - 3.0 * math.sin(wave)),
    )


def _mix(a: Hand, b: Hand, part: float) -> Hand:
    return Hand(*(x + (y - x) * part for x, y in zip(astuple(a), astuple(b), strict=True)))


class Hands(QObject):
    """Moves and paints the hands for the widget that shows them."""

    def __init__(self, owner: QWidget, *, floats: bool = True) -> None:
        super().__init__(owner)
        self._owner = owner
        #: Whether resting hands float from time to time.
        self._floats = floats
        self.gesture = "rest"
        self._before: Pose | None = None
        self._prop_before = ""
        self._since = time.monotonic()
        self._next: str | None = None
        self._came = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self._pause = QTimer(self)
        self._pause.setSingleShot(True)
        self._pause.timeout.connect(self._float)

    @property
    def moving(self) -> bool:
        return self._timer.isActive()

    @property
    def busy(self) -> bool:
        """Whether the hands do something, or are still on their way back to rest."""
        return self.gesture != "rest" or self._before is not None

    def play(self, gesture: str) -> None:
        """Show this gesture now, until another one follows."""
        gesture = gesture if gesture in CYCLES else "rest"
        self._next = None
        if gesture == self.gesture:
            return
        self._before, self._prop_before = self._now(), _PROPS.get(self.gesture, "")
        self.gesture = gesture
        self._since = time.monotonic()
        self.wake()

    def follow(self, gesture: str) -> None:
        """Show this gesture once the present one was seen whole.

        A step often takes less time than its gesture.
        """
        left = CYCLES[self.gesture] - (time.monotonic() - self._since)
        if self.gesture == "rest" or left <= 0 or not self.moving:
            self.play(gesture)
        else:
            self._next = gesture

    def appear(self) -> None:
        """Grow to the full size, now that the widget shows."""
        self._came = self._since = time.monotonic()
        self.wake()

    def wake(self) -> None:
        if theme.reduced_motion():
            self.sleep()
        elif self._owner.isVisible() and (self.busy or self._floats):
            self._pause.stop()
            self._timer.start()
        self._owner.update()

    def sleep(self) -> None:
        self._timer.stop()
        self._pause.stop()
        self._before = None
        if self._next is not None:
            self.gesture, self._next = self._next, None

    def _float(self) -> None:
        self._since = time.monotonic()
        self.wake()

    def _tick(self) -> None:
        if not self._owner.isVisible():
            self.sleep()
            return
        seconds = time.monotonic() - self._since
        if seconds >= BLEND_SECONDS:
            self._before = None
        if seconds >= CYCLES[self.gesture]:
            if self._next is not None:
                self.play(self._next)
            elif self.gesture == "done":
                self.play("rest")
            elif self.gesture == "rest":
                self._timer.stop()
                self._pause.start(random.randint(*REST_MS))
        if not self.busy and not self._floats:
            self._timer.stop()
            self._pause.stop()
        self._owner.update()

    def _now(self) -> Pose:
        if theme.reduced_motion():
            return pose(self.gesture, 0.0)
        seconds = time.monotonic() - self._since
        if self.gesture == "rest" and not self.moving:
            seconds = 0.0
        goal = pose(self.gesture, seconds)
        if self._before is None:
            return goal
        part = _slope(seconds, 0.0, BLEND_SECONDS)
        return Pose(
            _mix(self._before.left, goal.left, part),
            _mix(self._before.right, goal.right, part),
            goal.press * part,
            goal.x,
            goal.y,
        )

    def paint(self, painter: QPainter, center: QPointF, height: float, dark: bool) -> None:
        """Paint both hands, each this high. They reach 1.3 heights aside and 0.8 up and down."""
        now = self._now()
        ink, edge = (LIGHT, DARK) if dark else (DARK, LIGHT)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(center)
        if self.moving:
            height *= 0.4 + 0.6 * _slope(time.monotonic() - self._came, 0.0, BLEND_SECONDS)
        painter.scale(height, height)
        shown = 1.0
        if self._before is not None:
            shown = _slope(time.monotonic() - self._since, 0.0, BLEND_SECONDS)
        prop = _PROPS.get(self.gesture, "")
        if self._before is not None and self._prop_before != prop:
            calm = replace(now, press=0.0)
            self._paint_prop(painter, self._prop_before, calm, ink, edge, 1.0 - shown)
        self._paint_prop(
            painter, prop, now, ink, edge, 1.0 if self._prop_before == prop else shown
        )
        for hand, side in ((now.left, -1.0), (now.right, 1.0)):
            painter.save()
            painter.scale(side, 1.0)
            _paint_hand(painter, hand, ink, edge)
            painter.restore()
        if prop and now.press > 0.05:
            _paint_rays(painter, now, ink, edge)
        painter.restore()

    def _paint_prop(
        self, painter: QPainter, prop: str, now: Pose, ink: QColor, edge: QColor, shown: float
    ) -> None:
        if not prop or shown <= 0.0:
            return
        painter.setOpacity(shown)
        pressed = PRESSED if now.press > 0.35 else ink
        if prop == "keyboard":
            _paint_keyboard(painter, now, ink, edge)
        elif prop == "mouse":
            _paint_mouse(painter, now.x, ink, edge, pressed)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for color, width in ((edge, 0.17), (pressed, 0.08)):
                painter.setPen(QPen(color, width))
                reach = 0.17 + 0.05 * now.press
                painter.drawEllipse(QPointF(now.x, now.y), reach, reach)
        painter.setOpacity(1.0)


def _line(painter: QPainter, line: QLineF, width: float, color: QColor) -> None:
    painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(line)


def _finger(x: float, y: float, angle: float, length: float) -> QLineF:
    way = math.radians(angle)
    return QLineF(x, y, x + math.sin(way) * length, y - math.cos(way) * length)


def _paint_hand(painter: QPainter, hand: Hand, ink: QColor, edge: QColor) -> None:
    painter.translate(hand.x, hand.y)
    painter.rotate(hand.turn)
    thumb = -88.0 + 31.0 * hand.open
    # Base, angle, length and width of each finger, and how straight it is.
    parts = [
        (_finger(-0.19, 0.06, -17.0 * hand.open, 0.08 + 0.28 * hand.index), 0.165),
        (_finger(-0.06, 0.02, -5.0 * hand.open, 0.08 + 0.32 * hand.middle), 0.165),
        (_finger(0.08, 0.03, 8.0 * hand.open, 0.08 + 0.29 * hand.ring), 0.16),
        (_finger(0.2, 0.09, 22.0 * hand.open, 0.08 + 0.21 * hand.little), 0.15),
        (_finger(-0.14, 0.28, thumb, 0.08 + 0.26 * hand.thumb), 0.175),
    ]
    palm = QRectF(-0.285, -0.04, 0.57, 0.54)
    # A thin edge in the other color keeps the hands clear on any background.
    for color, more in ((edge, 0.05), (ink, 0.0)):
        for line, width in parts:
            _line(painter, line, width + 2 * more, color)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(palm.adjusted(-more, -more, more, more), 0.26, 0.26)
    if hand.open < 0.5:
        # Seen from the side, the bent fingers lie on each other.
        for x in (-0.125, 0.01, 0.14):
            _line(painter, QLineF(x, -0.2, x, 0.04), 0.045, edge)


def _paint_keyboard(painter: QPainter, now: Pose, ink: QColor, edge: QColor) -> None:
    painter.setPen(QPen(edge, 0.17))
    body = QRectF(-1.05, -0.6, 2.1, 0.82)
    painter.drawRoundedRect(body, 0.14, 0.14)
    painter.setPen(QPen(ink, 0.07))
    painter.setBrush(edge)
    painter.drawRoundedRect(body, 0.14, 0.14)
    painter.setPen(Qt.PenStyle.NoPen)
    for row, count in enumerate((6, 5)):
        for key in range(count):
            x = (key - (count - 1) / 2) * 0.32
            lit = row == 0 and now.press > 0.35 and abs(x - now.x) < 0.2
            painter.setBrush(PRESSED if lit else ink)
            painter.drawRoundedRect(QRectF(x - 0.1, -0.49 + row * 0.25, 0.2, 0.15), 0.04, 0.04)


def _paint_mouse(
    painter: QPainter, x: float, ink: QColor, edge: QColor, pressed: QColor
) -> None:
    body = QRectF(x - 0.27, -0.6, 0.54, 0.84)
    painter.setBrush(edge)
    for color, width in ((edge, 0.17), (ink, 0.07)):
        painter.setPen(QPen(color, width))
        painter.drawRoundedRect(body, 0.27, 0.27)
    if pressed != ink:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(pressed)
        painter.drawPie(QRectF(x - 0.22, -0.55, 0.44, 0.5), 90 * 16, 90 * 16)
    _line(painter, QLineF(x, -0.58, x, -0.3), 0.06, ink)


def _paint_rays(painter: QPainter, now: Pose, ink: QColor, edge: QColor) -> None:
    painter.setOpacity(min(1.0, now.press * 1.4))
    for angle in (-38.0, 0.0, 38.0):
        way = math.radians(angle)
        near, far = 0.17 + 0.04 * now.press, 0.25 + 0.06 * now.press
        line = QLineF(
            now.x + math.sin(way) * near,
            now.y - math.cos(way) * near,
            now.x + math.sin(way) * far,
            now.y - math.cos(way) * far,
        )
        _line(painter, line, 0.13, edge)
        _line(painter, line, 0.065, ink)
    painter.setOpacity(1.0)
