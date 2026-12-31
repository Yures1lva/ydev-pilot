"""The face of the floating icon and of the bar."""

import time
from collections.abc import Iterator

import pytest
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QWidget

from conftest import wait_for  # same directory, placed on sys.path by pytest
from ydev_pilot.overlay import theme
from ydev_pilot.overlay.face import LIGHTS, LOOKS, Face, StatusFace
from ydev_pilot.overlay.pill import ORB_HEIGHT, ORB_SIZE, Pill
from ydev_pilot.overlay.theme import Status


@pytest.fixture
def motion() -> Iterator[None]:
    theme.set_reduced_motion(False)
    yield
    theme.set_reduced_motion(None)


def test_every_state_of_the_bar_has_a_look_of_its_own() -> None:
    assert {status.value for status in Status} | {"asking", "done"} == set(LOOKS)
    assert set(LIGHTS) == set(LOOKS) - {"idle"}
    assert len({light.name() for light in LIGHTS.values()}) == len(LIGHTS)
    looks = [vars(look) for look in LOOKS.values()]
    assert all(looks.count(look) == 1 for look in looks)


@pytest.mark.parametrize("mood", LOOKS)
def test_nothing_of_the_face_is_cut_off(qapp, mood: str, monkeypatch) -> None:
    owner = QWidget()
    face = Face(owner)
    face.mood, face.look, face.level = mood, LOOKS[mood], 1.0
    start = time.monotonic()
    for step in range(24):
        monkeypatch.setattr(time, "monotonic", lambda now=start + step / 7: now)
        image = QImage(100, 100, QImage.Format.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        face.paint(painter, QPointF(50, 50), 20.0)
        painter.end()
        reach = 29  # 1.42 times the radius, and a pixel of smoothing
        for i in range(100):
            for x, y in ((i, 50 - reach - 1), (i, 50 + reach + 1), (50 - reach - 1, i),
                         (50 + reach + 1, i)):  # fmt: skip
                assert image.pixelColor(x, y).alpha() == 0, (mood, step, x, y)


def test_a_face_with_nothing_to_do_stands_still_between_two_blinks(qapp, pump, motion) -> None:
    widget = StatusFace()
    widget.show()
    wait_for(lambda: not widget.face.moving, pump, "the idle face kept moving")
    assert widget.face._rest.isActive()
    widget.face._blink()
    assert widget.face.moving

    # The microphone is always on. Silence moves nothing, a voice does.
    widget.face.set_mood("listening")
    wait_for(lambda: not widget.face.moving, pump, "silence kept the face moving")
    widget.face.set_level(0.4)
    assert widget.face.moving

    widget.face.set_mood("acting")
    pump(0.4)
    assert widget.face.moving
    widget.hide()
    assert not widget.face.moving and not widget.face._rest.isActive()


def test_reduced_motion_shows_every_look_without_moving(qapp) -> None:
    theme.set_reduced_motion(True)
    try:
        widget = StatusFace()
        widget.show()
        for mood, look in LOOKS.items():
            widget.face.set_mood(mood)
            assert widget.face.look == look and not widget.face.moving
    finally:
        theme.set_reduced_motion(None)


def test_the_icon_and_the_bar_show_the_same_face(qapp, backdrop) -> None:
    pill = Pill(backdrop)
    faces = pill._orb.face, pill._dot.face
    assert (pill._orb.width(), pill._orb.height()) == (ORB_SIZE, ORB_HEIGHT)
    pill.set_state("acting")
    assert {face.mood for face in faces} == {"acting"}
    pill.set_asking(True)
    assert {face.mood for face in faces} == {"asking"}
    pill.set_takeover(True)
    assert {face.mood for face in faces} == {"paused"}
    pill.set_takeover(False)
    assert {face.mood for face in faces} == {"asking"}
    pill.set_asking(False)
    assert {face.mood for face in faces} == {"acting"}
