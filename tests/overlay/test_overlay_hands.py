"""The two hands below the floating icon and in the bar."""

from collections.abc import Iterator
from dataclasses import astuple, replace

import pytest
from PySide6.QtCore import QPoint, QPointF, QRect
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QWidget

from conftest import wait_for  # same directory, placed on sys.path by pytest
from ydev_pilot.overlay import hands as module
from ydev_pilot.overlay import theme
from ydev_pilot.overlay.hands import CYCLES, Hands, gesture_for, pose
from ydev_pilot.overlay.pill import ORB_HEIGHT, Pill
from ydev_pilot.session.backend import _command


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(module, "time", clock)
    return clock


@pytest.fixture
def motion() -> Iterator[None]:
    theme.set_reduced_motion(False)
    yield
    theme.set_reduced_motion(None)


@pytest.fixture
def shown(qapp, motion) -> Iterator[QWidget]:
    widget = QWidget()
    widget.show()
    yield widget
    widget.hide()
    widget.deleteLater()


@pytest.fixture
def pill(qapp, backdrop, motion) -> Iterator[Pill]:
    widget = Pill(backdrop)
    widget.show()
    yield widget
    widget.hide()
    widget.deleteLater()


def picture(hands: Hands, dark: bool = True) -> QImage:
    image = QImage(200, 200, QImage.Format.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    hands.paint(painter, QPointF(100, 100), 40.0, dark)
    painter.end()
    return image


def numbers(at) -> list[float]:
    """The turn counts in quarters of a circle, so that all numbers are about as large."""
    return [*astuple(replace(at.left, turn=at.left.turn / 90)),
            *astuple(replace(at.right, turn=at.right.turn / 90))]  # fmt: skip


@pytest.mark.parametrize(
    ("action", "arguments", "gesture"),
    [
        ("click", {"target": "Save"}, "click"),
        ("click", {"target": "Save", "double": True}, "click"),
        ("click", {"target": "Save", "button": "right"}, "click"),
        ("type_text", {"text": "x"}, "type"),
        ("set", {"target": "Name"}, "type"),
        ("search", {"target": "Name"}, "type"),
        ("press_keys", {"keys": ["enter"]}, "type"),
        ("scroll", {"direction": "down"}, "scroll"),
        ("drag", {}, "drag"),
        ("drag_between", {}, "drag"),
        ("open", {"what": "Safari"}, "touch"),
        ("wait", {}, "rest"),
        ("ask_user", {}, "rest"),
    ],
)
def test_the_hands_show_what_the_step_does(action: str, arguments: dict, gesture: str) -> None:
    assert gesture_for([_command("c", action, arguments)]) == gesture
    assert gesture_for([{"kind": "wait"}, _command("c", action, arguments)]) == gesture
    assert gesture_for([]) == "rest"


@pytest.mark.parametrize("gesture", CYCLES)
def test_a_gesture_stays_in_its_place_and_ends_where_it_began(
    shown: QWidget, clock: Clock, gesture: str
) -> None:
    hands = Hands(shown)
    hands.gesture = gesture
    pictures = set()
    for step in range(20):
        clock.now += CYCLES[gesture] / 20
        image = picture(hands)
        pictures.add(bytes(image.constBits()))
        box = _painted(image)
        assert QRect(QPoint(44, 58), QPoint(156, 140)).contains(box), (gesture, step, box)
    # The resting hands of a timer that stands still do not move.
    assert len(pictures) >= 5 or gesture == "rest"
    if gesture != "done":
        first, last = numbers(pose(gesture, 0.0)), numbers(pose(gesture, CYCLES[gesture] - 1e-6))
        assert last == pytest.approx(first, abs=0.01)


def _painted(image: QImage) -> QRect:
    spots = [
        (x, y)
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() > 8
    ]
    xs, ys = [x for x, _ in spots], [y for _, y in spots]
    return QRect(QPoint(min(xs), min(ys)), QPoint(max(xs), max(ys)))


def test_one_gesture_goes_over_into_the_next_without_a_jump(shown: QWidget, clock: Clock) -> None:
    hands = Hands(shown)
    hands.play("click")
    clock.now += 0.7
    hands._tick()
    before = numbers(hands._now())
    hands.play("done")
    assert numbers(hands._now()) == pytest.approx(before)
    largest = 0.0
    for _ in range(12):
        clock.now += 0.02
        after = numbers(hands._now())
        largest = max(largest, *(abs(a - b) for a, b in zip(after, before, strict=True)))
        before = after
    assert largest < 0.3
    assert before == pytest.approx(numbers(pose("done", 0.24)))


def test_a_quick_step_still_shows_its_whole_gesture(shown: QWidget, clock: Clock) -> None:
    hands = Hands(shown)
    hands.play("type")
    clock.now += 0.1
    hands.follow("done")
    hands._tick()
    assert hands.gesture == "type"
    clock.now += CYCLES["type"]
    hands._tick()
    assert hands.gesture == "done"
    clock.now += CYCLES["done"]
    hands._tick()
    assert hands.gesture == "rest"
    # The next step does not wait for the end of a gesture, and nothing old comes after it.
    hands.play("type")
    hands.follow("done")
    hands.play("click")
    clock.now += CYCLES["click"]
    hands._tick()
    assert hands.gesture == "click"


def test_resting_hands_float_once_and_then_cost_nothing(shown: QWidget, clock: Clock) -> None:
    hands = Hands(shown)
    hands.appear()
    assert hands.moving
    clock.now += CYCLES["rest"]
    hands._tick()
    assert not hands.moving and hands._pause.isActive()
    hands._float()
    assert hands.moving
    shown.hide()
    hands._tick()
    assert not hands.moving and not hands._pause.isActive()


def test_reduced_motion_shows_the_gesture_without_moving(shown: QWidget) -> None:
    theme.set_reduced_motion(True)
    hands = Hands(shown)
    hands.play("click")
    assert hands.gesture == "click" and not hands.moving
    assert numbers(hands._now()) == numbers(pose("click", 0.0))
    hands.follow("rest")
    assert hands.gesture == "rest" and not hands.busy


def test_the_hands_are_white_on_dark_and_black_on_light(shown: QWidget) -> None:
    hands = Hands(shown)
    palm = QPoint(125, 111)
    assert picture(hands, dark=True).pixelColor(palm).lightness() > 230
    assert picture(hands, dark=False).pixelColor(palm).lightness() < 50


def step(pill: Pill, kind: str = "click") -> None:
    pill.set_actions([{"id": "c1", "kind": kind, "label": "Click Send"}])


def gestures(pill: Pill) -> set[str]:
    return {pill._orb.hands.gesture, pill._status_label.hands.gesture}


def calm(pill: Pill) -> None:
    pill.set_session_state(
        listening=True, speaking=False, acting=False, mic_muted=False, reply_voice=True
    )


def test_a_task_ends_with_thumbs_up_and_happy_eyes(pill: Pill, pump) -> None:
    pill._happy.setInterval(1000)
    pill.begin_response("r1", "act")
    step(pill, "type")
    assert gestures(pill) == {"type"}
    label = pill._status_label
    assert label.hands.busy
    pill.set_action_results([{"id": "c1", "ok": True}])
    assert label.hands.gesture == "type"  # it is seen whole
    pill.finish_response("completed")
    calm(pill)
    assert pill._dot.face.mood == pill._orb.face.mood == "done"
    wait_for(lambda: label.hands.gesture == "done", pump, "no thumbs up", 3)
    wait_for(lambda: pill._dot.face.mood == "listening", pump, "the face stayed happy", 3)
    wait_for(lambda: not label.hands.busy, pump, "the word of the state did not come back", 4)
    wait_for(lambda: not label.hands.moving, pump, "hands that do not show kept moving")


@pytest.mark.parametrize(
    ("kind", "status"),
    [("click", "failed"), ("click", "asked"), ("wait", "completed"), ("", "completed")],
)
def test_only_a_step_that_worked_is_cheered(pill: Pill, kind: str, status: str) -> None:
    pill.begin_response("r1", "act")
    if kind:
        step(pill, kind)
    pill.finish_response(status)
    calm(pill)
    assert pill._dot.face.mood == "listening"
    assert "done" not in {pill._orb.hands._next, pill._status_label.hands._next}
    assert "done" not in gestures(pill)


def test_a_new_task_ends_the_cheer_of_the_last_one(pill: Pill) -> None:
    pill.begin_response("r1", "act")
    step(pill)
    pill.finish_response("completed")
    pill.begin_response("r2", "act")
    calm(pill)
    assert pill._dot.face.mood == "listening"


def test_the_hands_let_go_when_the_person_takes_the_mouse(pill: Pill) -> None:
    pill.begin_response("r1", "act")
    step(pill)
    pill.set_takeover(True)
    assert gestures(pill) == {"rest"}
    step(pill)
    assert gestures(pill) == {"rest"}


def test_the_icon_stays_where_it_is_dropped_at_any_height(qapp) -> None:
    theme.set_reduced_motion(True)
    room = QRect(0, 0, 1440, 860)
    pill = Pill(palette=theme.Palette.for_mode("dark"))
    assert pill.isWindow()
    pill._room = lambda _point: room
    pill.show()
    pill.collapse_to_orb()
    try:
        for top in range(0, room.height() - ORB_HEIGHT + 1, 47):
            pill.move(QPoint(300, top) - pill._orb.pos())
            pill._settle()
            assert abs(pill._orb.geometry().translated(pill.pos()).y() - top) <= 1
            assert room.contains(pill._orb.geometry().translated(pill.pos()))
    finally:
        pill.hide()
        pill.deleteLater()
        theme.set_reduced_motion(None)
