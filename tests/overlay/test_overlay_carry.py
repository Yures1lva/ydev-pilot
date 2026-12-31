"""Dragging the icon and the bar, and the magnet at the sides of the screen."""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent

from conftest import wait_for  # same directory, placed on sys.path by pytest
from ydev_pilot.overlay import carry, theme
from ydev_pilot.overlay.carry import Speed, side
from ydev_pilot.overlay.model_settings import ModelSettingsDialog
from ydev_pilot.overlay.pill import ORB_HEIGHT, ORB_OVER, ORB_SIZE, Pill

ROOM = QRect(0, 25, 1440, 835)
LEFT, RIGHT = -ORB_OVER, 1440 - ORB_SIZE + ORB_OVER


@pytest.fixture
def still() -> Iterator[None]:
    theme.set_reduced_motion(True)
    yield
    theme.set_reduced_motion(None)


@pytest.fixture
def pill(qapp) -> Iterator[Pill]:
    widget = Pill(palette=theme.Palette.for_mode("dark"))
    widget._room = lambda _point: ROOM
    widget.show()
    widget.put_back(ROOM, (0.5, 0.9))
    yield widget
    widget.hide()
    widget.deleteLater()


def mouse(pill: Pill, kind: QEvent.Type, point: QPoint) -> None:
    held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else (
        Qt.MouseButton.LeftButton
    )  # fmt: skip
    button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
    event = QMouseEvent(
        kind, QPointF(pill.mapFromGlobal(point)), QPointF(point), button, held,
        Qt.KeyboardModifier.NoModifier,
    )  # fmt: skip
    handler = {
        QEvent.Type.MouseButtonPress: pill.mousePressEvent,
        QEvent.Type.MouseMove: pill.mouseMoveEvent,
        QEvent.Type.MouseButtonRelease: pill.mouseReleaseEvent,
    }[kind]
    handler(event)


def drag(pill: Pill, way: QPoint, pump, *, release: bool = True) -> QPoint:
    """A slow drag, so that it is no throw. Returns where the pointer is."""
    start = pill._grip().center()
    mouse(pill, QEvent.Type.MouseButtonPress, start)
    for part in (0.3, 0.7, 1.0):
        mouse(pill, QEvent.Type.MouseMove, start + way * part)
    pump(0.12)
    if release:
        mouse(pill, QEvent.Type.MouseButtonRelease, start + way)
    return start + way


def test_what_hides_it_on_the_way_ends_the_way(pill: Pill, pump) -> None:
    theme.set_reduced_motion(False)
    try:
        pill.set_magnet(True)
        pill._is_collapsed = True
        pill._end_morph(False)
        wait_for(lambda: pill._goal is not None, pump, "it did not start")
        pill.hide()
        assert at_rest(pill) and pill.windowOpacity() == 1.0
        pill.show()
        pump(0.05)
        assert pill._grip().x() in {LEFT, RIGHT}
    finally:
        theme.set_reduced_motion(None)


def at_rest(pill: Pill) -> bool:
    return pill._carried is None


def test_the_icon_goes_all_the_way_up_although_the_window_does_not(pill: Pill, pump, still) -> None:
    pill.collapse_to_orb()
    before = pill.geometry()
    where = pill._grip()
    drag(pill, QPoint(200, -2000), pump, release=False)
    # The large window stands still and only what is seen moves.
    assert pill.geometry() == before
    assert pill._carried is not None
    assert pill._carried.pos() == where.topLeft() + QPoint(200, -2000)
    assert pill._carried.windowOpacity() == 1.0 and pill.windowOpacity() == 0.0
    mouse(pill, QEvent.Type.MouseButtonRelease, where.center() + QPoint(200, -2000))
    assert pill._grip().topLeft() == QPoint(where.x() + 200, ROOM.top())
    assert ROOM.contains(pill.geometry())


def test_the_window_shows_only_after_it_is_at_the_new_place(pill: Pill, pump, still) -> None:
    pill.collapse_to_orb()
    seen: list[tuple[QPoint, float, bool]] = []
    drag(pill, QPoint(-300, -400), pump, release=False)
    goal = pill._carried.pos()
    mouse(pill, QEvent.Type.MouseButtonRelease, goal + QPoint(ORB_SIZE, ORB_HEIGHT) / 2)

    def done() -> bool:
        seen.append((pill._grip().topLeft(), pill.windowOpacity(), pill._carried is not None))
        return at_rest(pill)

    wait_for(done, pump, "the picture stayed")
    assert all(place == goal for place, _, _ in seen)
    # At every moment one of the two shows it, and at the start only the picture does.
    assert seen[0][1] == 0.0 and all(opacity == 1.0 or carried for _, opacity, carried in seen)
    assert pill.windowOpacity() == 1.0


def test_a_click_opens_the_bar_and_leaves_no_picture(pill: Pill, still) -> None:
    pill.collapse_to_orb()
    middle = pill._grip().center()
    mouse(pill, QEvent.Type.MouseButtonPress, middle)
    mouse(pill, QEvent.Type.MouseButtonRelease, middle)
    assert not pill.is_collapsed and at_rest(pill) and pill.windowOpacity() == 1.0


def test_the_open_bar_goes_up_too(pill: Pill, pump, still) -> None:
    pill.set_magnet(True)
    where = pill._grip()
    drag(pill, QPoint(0, -2000), pump)
    assert pill._grip().top() == ROOM.top()
    assert pill._grip().x() == where.x()  # the magnet is for the icon


def test_the_magnet_brings_the_icon_to_the_nearer_side(pill: Pill, pump, still) -> None:
    pill.set_magnet(True)
    places = []
    pill.moved_by_person.connect(lambda: places.append(pill._grip().x()))
    pill.collapse_to_orb()
    wait_for(lambda: at_rest(pill) and pill._grip().x() in {LEFT, RIGHT}, pump, "not at a side")
    assert places == []
    drag(pill, QPoint(600 - pill._grip().center().x(), -100), pump)
    assert pill._grip().x() == LEFT
    drag(pill, QPoint(900, -100), pump)
    assert pill._grip().x() == RIGHT
    assert places == [LEFT, RIGHT]
    # It opens and folds there, and it is there again after a start.
    pill.expand_from_orb()
    assert ROOM.contains(pill._grip())
    pill.collapse_to_orb()
    assert pill._grip().x() == RIGHT
    _, share = pill.place_now()
    pill.put_back(ROOM, share)
    assert pill._grip().x() == RIGHT


def test_without_the_magnet_it_stays_where_it_is_dropped(pill: Pill, pump, still) -> None:
    pill.collapse_to_orb()
    before = pill._grip().topLeft()
    drag(pill, QPoint(-150, -200), pump)
    assert pill._grip().topLeft() == before + QPoint(-150, -200)
    pill.set_magnet(True)  # the choice in the settings works at once
    wait_for(lambda: at_rest(pill) and pill._grip().x() == LEFT, pump, "it did not go to the side")


def test_the_way_to_the_side_is_seen(pill: Pill, pump) -> None:
    theme.set_reduced_motion(False)
    try:
        pill.set_magnet(True)
        pill._is_collapsed = True
        pill._end_morph(False)
        places = set()

        def done() -> bool:
            if pill._carried is not None:
                places.add(pill._carried.x())
            return at_rest(pill) and pill._grip().x() in {LEFT, RIGHT}

        wait_for(done, pump, "it did not arrive", 3)
        assert len(places) > 5
    finally:
        theme.set_reduced_motion(None)


def test_a_new_step_does_not_wait_for_the_way(pill: Pill, pump) -> None:
    theme.set_reduced_motion(False)
    try:
        pill.set_magnet(True)
        pill._is_collapsed = True
        pill._end_morph(False)
        wait_for(lambda: pill._goal is not None, pump, "it did not start")
        pill.step_aside((600, 300, 10, 10))
        assert at_rest(pill) and pill.windowOpacity() == 1.0
        assert pill._grip().x() in {LEFT, RIGHT}
    finally:
        theme.set_reduced_motion(None)


@pytest.mark.parametrize(
    ("x", "y", "speed", "goal"),
    [
        (300, 400, (0, 0), (LEFT, 400)),
        (900, 400, (0, 0), (RIGHT, 400)),
        (300, 400, (3000, 0), (RIGHT, 400)),
        (900, 400, (-3000, 0), (LEFT, 400)),
        (900, 700, (0, -1000), (RIGHT, 400)),
        (900, 700, (0, -9000), (RIGHT, ROOM.top())),
        (900, 100, (0, 9000), (RIGHT, ROOM.bottom() + 1 - ORB_HEIGHT)),
    ],
)
def test_a_throw_goes_on_and_stays_on_the_screen(x, y, speed, goal) -> None:
    place = QRect(x, y, ORB_SIZE, ORB_HEIGHT)
    assert side(place, ROOM, QPointF(*speed), ORB_OVER) == QPoint(*goal)


def test_only_a_fast_end_is_a_throw(monkeypatch) -> None:
    now = [10.0]
    monkeypatch.setattr(carry.time, "monotonic", lambda: now[0])
    speed = Speed()
    for number in range(5):
        now[0] += 0.016
        speed.note(QPoint(0, -30 * number))
    assert speed.now().y() == pytest.approx(-1875)
    now[0] += 0.2  # held still before it was let go
    assert speed.now() == QPointF()
    for number in range(5):
        now[0] += 0.016
        speed.note(QPoint(number, 0))
    assert speed.now() == QPointF()


@pytest.mark.parametrize("on", [True, False])
def test_the_magnet_is_a_choice_in_the_settings(qapp, on: bool, monkeypatch) -> None:
    kept: list[dict] = []
    dialog = ModelSettingsDialog(
        "pt-BR", config={"magnet": not on}, runtimes=[], saver=lambda config: kept.append(config)
    )
    assert dialog.icon_panel.magnet.isChecked() is not on
    assert dialog.saved_magnet is None
    dialog.icon_panel.magnet.setChecked(on)
    monkeypatch.setattr(dialog, "_validate_models", lambda: True)
    assert dialog._save_config()
    assert kept[0]["magnet"] is on and dialog.saved_magnet is on
    dialog.deleteLater()


def test_the_choice_can_be_read_on_a_dark_window(qapp) -> None:
    palette = theme.Palette.for_mode("dark")
    dialog = ModelSettingsDialog(
        "en", config={}, runtimes=[], saver=lambda _config: None, palette=palette
    )
    box = dialog.icon_panel.magnet
    assert box.isChecked()  # on until the person turns it off
    box.ensurePolished()
    assert box.palette().windowText().color() == palette.text
    dialog.deleteLater()
