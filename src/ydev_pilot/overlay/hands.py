"""The hands of Ydev Pilot. They come while it does something, and leave afterwards.

The robot looks at the person, and so do its hands: the knuckles are up, and the fingers come
down to the keys, the mouse or the screen in front of it.
"""

from __future__ import annotations

import math
import time
from collections.abc import Iterable
from dataclasses import astuple, dataclass, replace
from typing import Any

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from ydev_pilot.overlay import theme
from ydev_pilot.overlay.theme import rgba

TICK_MS = 33
#: Seconds in which the hands come, leave, or go over to another gesture.
BLEND_SECONDS = 0.24

LIT = QColor("#63ECD4")
_EDGE = QColor("#12161D")

#: Seconds of one round of each gesture. At "rest" there are no hands.
CYCLES = {"rest": 0.0, "type": 0.7, "click": 1.2, "touch": 0.9, "drag": 1.4, "scroll": 1.0}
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
    """The hand on the right, in units of its height. The other one is its mirror image.

    A finger goes from 0, bent, to 1, stretched down to what it touches.
    """

    x: float = 0.0
    y: float = 0.0
    turn: float = 0.0
    index: float = 0.6
    middle: float = 0.6
    little: float = 0.5
    thumb: float = 0.6


@dataclass
class Pose:
    right: Hand
    #: Only typing takes both hands.
    left: Hand | None = None
    #: How hard the finger presses, and which hand does it.
    press: float = 0.0
    side: float = 1.0
    #: How far the thing below the hand has moved.
    way: float = 0.0


def _bump(part: float, start: float, end: float) -> float:
    """0 outside of this part of the round, and one soft rise and fall inside."""
    return math.sin(math.pi * (part - start) / (end - start)) if start < part < end else 0.0


def _slope(part: float, start: float, end: float) -> float:
    part = max(0.0, min(1.0, (part - start) / (end - start)))
    return part * part * (3.0 - 2.0 * part)


def pose(gesture: str, seconds: float) -> Pose:
    """Where the hands are at this moment of a gesture."""
    part = (seconds / CYCLES[gesture]) % 1.0 if CYCLES[gesture] else 0.0
    if gesture == "type":
        first, second = _bump(part, 0.0, 0.5), _bump(part, 0.5, 1.0)

        def on_keys(press: float) -> Hand:
            return Hand(0.62, -0.2 + 0.1 * press, 7.0, 0.55 + 0.45 * press, 0.6, 0.5, 0.5)

        return Pose(
            on_keys(second),
            on_keys(first),
            max(first, second),
            -1.0 if first > second else 1.0,
        )
    if gesture == "click":
        aside = 0.16 * math.sin(2 * math.pi * part)
        press = _bump(part, 0.55, 0.85)
        hand = Hand(aside + 0.06, -0.2 + 0.05 * press, 4.0, 0.6 + 0.3 * press, 0.62, 0.55, 0.7)
        return Pose(hand, press=press, way=aside)
    if gesture == "touch":
        press = _bump(part, 0.25, 0.85)
        return Pose(Hand(0.1, -0.3 + 0.12 * press, 6.0, 1.0, 0.12, 0.1, 0.35), press=press)
    if gesture == "drag":
        way = _slope(part, 0.15, 0.6) - _slope(part, 0.8, 1.0)
        held = _slope(part, 0.0, 0.12) - _slope(part, 0.64, 0.76)
        bent = 0.75 - 0.4 * held
        aside = -0.4 + 0.8 * way
        return Pose(
            Hand(aside, -0.24 + 0.08 * held, 0.0, bent, bent, bent, bent), press=held, way=aside
        )
    if gesture == "scroll":
        swipe = math.sin(2 * math.pi * part)
        hand = Hand(0.06, -0.2, 4.0, 0.7 + 0.2 * swipe, 0.5, 0.45, 0.7)
        return Pose(hand, press=1.0, way=swipe)
    return Pose(Hand())


def _mix(a: Hand | None, b: Hand | None, part: float) -> Hand | None:
    if a is None or b is None:
        return b
    return Hand(*(x + (y - x) * part for x, y in zip(astuple(a), astuple(b), strict=True)))


class Hands(QObject):
    """Moves and paints the hands for the widget that shows them."""

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner)
        self._owner = owner
        self.gesture = "rest"
        self._before = "rest"
        self._last: Pose | None = None
        self._since = -math.inf
        self._next: str | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

    @property
    def moving(self) -> bool:
        return self._timer.isActive()

    @property
    def shown(self) -> float:
        """0 without hands, 1 with hands, and between while they come or leave."""
        part = 1.0 if theme.reduced_motion() else _slope(self._seconds, 0.0, BLEND_SECONDS)
        if self.gesture == "rest":
            return 0.0 if self._before == "rest" else 1.0 - part
        return part if self._before == "rest" else 1.0

    @property
    def _seconds(self) -> float:
        return time.monotonic() - self._since

    def play(self, gesture: str) -> None:
        """Show this gesture now, until another one follows."""
        gesture = gesture if gesture in CYCLES else "rest"
        self._next = None
        if gesture == self.gesture:
            return
        self._last = self._now() if self.shown > 0.0 else None
        self._before, self.gesture = self.gesture, gesture
        self._since = time.monotonic()
        self.wake()

    def follow(self, gesture: str) -> None:
        """Show this gesture once the present one was seen whole.

        A step often takes less time than its gesture.
        """
        if not self.moving or self._seconds >= CYCLES[self.gesture]:
            self.play(gesture)
        else:
            self._next = gesture

    def wake(self) -> None:
        if theme.reduced_motion():
            self.sleep()
        elif self._owner.isVisible() and self.shown + (self.gesture != "rest") > 0.0:
            self._timer.start()
        self._owner.update()

    def sleep(self) -> None:
        self._timer.stop()
        if self._next is not None:
            self.gesture, self._next = self._next, None
        self._before, self._last = self.gesture, None

    def _tick(self) -> None:
        if not self._owner.isVisible():
            self.sleep()
            return
        if self._next is not None and self._seconds >= CYCLES[self.gesture]:
            self.play(self._next)
        elif self.gesture == "rest" and self._seconds >= BLEND_SECONDS:
            self.sleep()
        self._owner.update()

    def _now(self) -> Pose:
        if theme.reduced_motion():
            return pose(self.gesture, 0.0)
        if self.gesture == "rest" and self._last is not None:
            return self._last
        goal = pose(self.gesture, self._seconds)
        part = _slope(self._seconds, 0.0, BLEND_SECONDS)
        if self._last is None or part >= 1.0:
            return goal
        return replace(
            goal,
            right=_mix(self._last.right, goal.right, part) or goal.right,
            left=_mix(self._last.left, goal.left, part),
            press=goal.press * part,
        )

    def paint(self, painter: QPainter, center: QPointF, height: float) -> None:
        """Paint the hands, each this high. All reaches 1.25 heights aside, 0.75 up and down."""
        shown = self.shown
        if shown <= 0.0:
            return
        now = self._now()
        gesture = self._before if self.gesture == "rest" else self.gesture
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(center)
        # They come down from behind the head, and go back there.
        painter.translate(0.0, -0.45 * height * (1.0 - shown))
        painter.scale(height * (0.35 + 0.65 * shown), height * (0.35 + 0.65 * shown))
        _PROPS[gesture](painter, now)
        for hand, side in ((now.left, -1.0), (now.right, 1.0)):
            if hand is not None:
                painter.save()
                painter.scale(side, 1.0)
                _paint_hand(painter, hand)
                painter.restore()
        painter.restore()


def _metal(top: float, bottom: float, *colors: str) -> QLinearGradient:
    shade = QLinearGradient(0.0, top, 0.0, bottom)
    for number, color in enumerate(colors):
        shade.setColorAt(number / (len(colors) - 1), QColor(color))
    return shade


def _paint_hand(painter: QPainter, hand: Hand) -> None:
    painter.translate(hand.x, hand.y)
    painter.rotate(hand.turn)
    painter.setPen(QPen(_EDGE, 0.045))
    # The thumb is on the side of the other hand.
    painter.save()
    painter.translate(-0.25, 0.08)
    painter.rotate(24.0)
    _finger(painter, 0.19, 0.16 + 0.24 * hand.thumb)
    painter.restore()
    for x, bent, slant, long in (
        (0.27, hand.little, -9.0, 0.36),
        (0.075, hand.middle, -2.0, 0.42),
        (-0.125, hand.index, 4.0, 0.42),
    ):
        painter.save()
        painter.translate(x, 0.1)
        painter.rotate(slant)
        _finger(painter, 0.2, 0.18 + long * bent)
        painter.restore()
    back = QPainterPath()
    back.addRoundedRect(QRectF(-0.33, -0.36, 0.72, 0.56), 0.27, 0.27)
    painter.setBrush(_metal(-0.36, 0.2, "#A3AEC0", "#5C6980", "#3B485B"))
    painter.drawPath(back)
    # A light on its back, as on the hands of the drawing.
    painter.setPen(QPen(LIT, 0.06, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(-0.07, -0.21), QPointF(0.13, -0.21))


def _finger(painter: QPainter, width: float, length: float) -> None:
    painter.setBrush(_metal(0.0, length, "#5C6980", "#93A0B5", "#D3DAE6"))
    painter.drawRoundedRect(QRectF(-width / 2, 0.0, width, length), width / 2, width / 2)


def _paint_keyboard(painter: QPainter, now: Pose) -> None:
    # Its far edge is shorter: it lies in front of the robot.
    slab = QPainterPath()
    slab.moveTo(-0.98, 0.14)
    slab.lineTo(0.98, 0.14)
    slab.lineTo(1.16, 0.6)
    slab.lineTo(-1.16, 0.6)
    slab.closeSubpath()
    pen = QPen(QColor("#6B7890"), 0.1)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(QColor("#262C37"))
    painter.drawPath(slab)
    painter.setPen(Qt.PenStyle.NoPen)
    for row, (y, step) in enumerate(((0.2, 0.36), (0.41, 0.4))):
        for key in range(-2, 3):
            lit = row == 1 and now.press > 0.3 and key == now.side
            wide, high = (0.36, 0.16) if lit else (0.27, 0.12)
            painter.setBrush(LIT if lit else QColor("#8B98AD"))
            place = QRectF(key * step - wide / 2, y + (0.12 - high) / 2, wide, high)
            painter.drawRoundedRect(place, 0.04, 0.04)


def _paint_mouse(painter: QPainter, x: float, button: QColor, wheel: QColor) -> None:
    body = QPainterPath()
    body.addRoundedRect(QRectF(x - 0.42, 0.02, 0.84, 0.62), 0.36, 0.3)
    painter.setPen(QPen(QColor("#6B7890"), 0.06))
    painter.setBrush(_metal(0.0, 0.64, "#3B4454", "#262C37"))
    painter.drawPath(body)
    painter.setPen(QPen(button, 0.07, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(x - 0.24, 0.52), QPointF(x - 0.1, 0.55))
    painter.setPen(QPen(wheel, 0.09, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(x + 0.04, 0.45), QPointF(x + 0.04, 0.54))


def _with_mouse(painter: QPainter, now: Pose) -> None:
    dim = QColor("#8B98AD")
    _paint_mouse(painter, now.way, LIT if now.press > 0.3 else dim, dim)


def _with_wheel(painter: QPainter, now: Pose) -> None:
    _paint_mouse(painter, 0.0, QColor("#8B98AD"), LIT)
    # Two small arrows tell the way the page goes.
    for side, way in ((-0.78, -1.0), (0.78, 1.0)):
        strength = 90 + round(165 * max(0.0, now.way * way))
        pen = QPen(rgba(LIT, strength), 0.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        arrow = QPainterPath()
        arrow.moveTo(side - 0.13, 0.3 - 0.07 * way)
        arrow.lineTo(side, 0.3 + 0.07 * way)
        arrow.lineTo(side + 0.13, 0.3 - 0.07 * way)
        painter.drawPath(arrow)


def _with_spot(painter: QPainter, now: Pose) -> None:
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for reach, strength in ((0.2, 255), (0.36, 130)):
        wide = reach * (0.8 + 0.4 * now.press)
        painter.setPen(QPen(rgba(LIT, round(strength * (0.35 + 0.65 * now.press))), 0.06))
        painter.drawEllipse(QPointF(0.0, 0.5), 1.5 * wide, 0.55 * wide)


def _with_card(painter: QPainter, now: Pose) -> None:
    lift = 0.05 * now.press
    card = QRectF(now.way - 0.3, 0.12 - lift, 0.6, 0.48)
    painter.setPen(QPen(LIT if now.press > 0.5 else QColor("#6B7890"), 0.06))
    painter.setBrush(QColor("#262C37"))
    painter.drawRoundedRect(card, 0.09, 0.09)
    painter.setPen(QPen(QColor("#8B98AD"), 0.05, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    painter.drawLine(QPointF(now.way - 0.16, 0.5 - lift), QPointF(now.way + 0.16, 0.5 - lift))


_PROPS = {
    "rest": lambda painter, now: None,
    "type": _paint_keyboard,
    "click": _with_mouse,
    "touch": _with_spot,
    "drag": _with_card,
    "scroll": _with_wheel,
}
