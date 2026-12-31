"""The red and the yellow dot of the open bar."""

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from conftest import wait_for  # same directory, placed on sys.path by pytest
from ydev_pilot.overlay import dots, theme
from ydev_pilot.overlay.pill import Pill

ROOM = QRect(0, 25, 1440, 835)


@pytest.fixture
def pill(qapp, monkeypatch) -> Iterator[Pill]:
    pointer = [QPoint(-500, -500)]
    monkeypatch.setattr(dots.QCursor, "pos", staticmethod(lambda: pointer[0]))
    widget = Pill(palette=theme.Palette.for_mode("dark"))
    widget.pointer = pointer
    widget.show()
    yield widget
    widget.hide()
    widget.deleteLater()


def test_red_is_above_yellow_at_the_left_end(pill: Pill, pump) -> None:
    pump(0.05)
    bar = pill._bar
    red, yellow = (dot.mapTo(bar, dot.rect().center()) for dot in (pill._close, pill._minimize))
    assert red.x() == yellow.x() and red.y() < yellow.y()
    assert red.x() < pill._mic.x()
    assert abs((red.y() + yellow.y()) / 2 - pill._mic.geometry().center().y()) <= 2
    picture = bar.grab().toImage()
    ratio = picture.devicePixelRatio()
    red_seen, yellow_seen = (
        picture.pixelColor(round(place.x() * ratio), round(place.y() * ratio)).name().upper()
        for place in (red, yellow)
    )
    assert (red_seen, yellow_seen) == ("#FF5F57", "#FEBC2E")


def test_the_pointer_shows_the_signs_of_both(pill: Pill, pump) -> None:
    both = pill._close, pill._minimize
    assert not any(dot.shows_sign for dot in both)
    before = [dot.grab().toImage() for dot in both]
    pill.pointer[0] = pill._minimize.mapToGlobal(pill._minimize.rect().center())
    wait_for(lambda: all(dot.shows_sign for dot in both), pump, "the signs did not show")
    assert all(dot.grab().toImage() != old for dot, old in zip(both, before, strict=True))
    pill.pointer[0] = QPoint(-500, -500)
    wait_for(lambda: not any(dot.shows_sign for dot in both), pump, "the signs stayed")


def test_the_dots_do_what_the_cross_and_the_arrow_did(pill: Pill) -> None:
    asked: list[bool] = []
    pill.close_requested.connect(lambda: asked.append(True))
    QTest.mouseClick(pill._close, Qt.MouseButton.LeftButton)
    assert asked == [True] and not pill.is_collapsed
    QTest.mouseClick(pill._minimize, Qt.MouseButton.LeftButton)
    assert pill.is_collapsed and asked == [True]


def test_nothing_looks_for_the_pointer_while_the_bar_is_folded(pill: Pill, pump) -> None:
    assert pill._dots._timer.isActive()
    pill.collapse_to_orb()
    wait_for(lambda: not pill._dots._timer.isActive(), pump, "it went on")


def test_high_contrast_always_shows_the_signs(qapp) -> None:
    widget = Pill(palette=theme.Palette(high_contrast=True))
    assert widget._close.shows_sign and widget._minimize.shows_sign
    widget.deleteLater()


@pytest.mark.parametrize("locale", ["pt-BR", "ar"])
@pytest.mark.parametrize(("place", "right"), [(0.0, False), (1.0, True), (0.3, False)])
def test_the_dots_are_where_the_icon_was_clicked(
    pill: Pill, pump, locale: str, place: float, right: bool
) -> None:
    pill._room = lambda _point: ROOM
    pill.set_locale(locale)
    pill.put_back(ROOM, (1.0 - place, 0.5))  # the other side, before
    pill.collapse_to_orb()
    at = round(place * (ROOM.width() - 80))
    pill._settle(QPoint(at, 400))  # as at the end of a drag
    pump(0.4)
    QTest.mouseClick(pill._orb, Qt.MouseButton.LeftButton)
    pump(0.6)
    middle = pill._dots.geometry().center().x()
    others = [w.geometry().center().x() for w in (pill._mic, pill._field, pill._settings)]
    assert middle > max(others) if right else middle < min(others)
    assert pill._bar.rect().contains(pill._dots.geometry())


def test_a_double_click_on_the_icon_does_not_close_the_bar(pill: Pill, pump) -> None:
    pill.collapse_to_orb()
    pump(0.4)
    asked: list[bool] = []
    pill.close_requested.connect(lambda: asked.append(True))
    pill.expand_from_orb()
    for dot in (pill._close, pill._minimize):
        QTest.mouseClick(dot, Qt.MouseButton.LeftButton)
    assert not asked and not pill.is_collapsed
    pump(QApplication.doubleClickInterval() / 1000 + 0.1)
    QTest.mouseClick(pill._close, Qt.MouseButton.LeftButton)
    assert asked == [True]
