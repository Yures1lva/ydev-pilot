"""The bar comes back where the person left it, on the screen where they left it."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QRect
from test_overlay_app import FakeHotkeys, FakeSession, make_app, wait_for

from ydev_pilot.overlay import strings, theme
from ydev_pilot.overlay.app import OverlayApp
from ydev_pilot.overlay.pill import ORB_OVER, ORB_SIZE, Pill
from ydev_pilot.overlay.places import Places


class Screen:
    def __init__(self, name: str, x: int = 0, width: int = 1440, height: int = 900) -> None:
        self._name, self._box = name, QRect(x, 0, width, height)

    def name(self) -> str:
        return self._name

    def geometry(self) -> QRect:
        return self._box

    def availableGeometry(self) -> QRect:  # noqa: N802
        return self._box.adjusted(0, 25, 0, -40)


def test_each_screen_has_its_own_place(tmp_path: Path) -> None:
    places = Places(tmp_path / "below" / "bar.json")
    one, two = Screen("one"), Screen("two", 1440)
    assert places.on(one) is None and places.screen([one, two], one) is one
    places.save(one, (0.25, 0.1))
    places.save(two, (0.9, 0.5))
    again = Places(tmp_path / "below" / "bar.json")
    assert (again.on(one), again.on(two)) == ((0.25, 0.1), (0.9, 0.5))
    assert again.screen([one, two], one) is two
    assert again.screen([one], one) is one  # the other one was unplugged
    assert again.on(Screen("one", width=800)) is None


@pytest.mark.parametrize(
    "text", ["", "{", "[]", '{"screens": 3}', '{"last": "", "screens": {"one 1440x900": [9, 0.5]}}']
)
def test_a_damaged_file_means_the_usual_place(tmp_path: Path, text: str) -> None:
    file = tmp_path / "bar.json"
    file.write_text(text)
    one = Screen("one")
    assert Places(file).on(one) is None
    assert Places(file).screen([one], one) is one


@pytest.mark.parametrize("collapsed", [False, True])
@pytest.mark.parametrize("place", [(0.5, 0.5), (0.0, 0.0), (1.0, 1.0), (0.3, 0.9)])
def test_it_goes_back_and_stays_on_the_screen(
    qapp, collapsed: bool, place: tuple[float, float]
) -> None:
    theme.set_reduced_motion(True)
    room = Screen("one").availableGeometry()
    pill = Pill(palette=theme.Palette.for_mode("dark"))
    pill._room = lambda _point: room
    pill.place(Screen("one"))
    pill.show()
    try:
        pill.put_back(room, place)
        if collapsed:
            pill.collapse_to_orb()
        # Beside the head the icon is clear, so that part may be over the edge.
        over = ORB_OVER if collapsed else 0
        assert room.contains(pill._grip().adjusted(over, 0, -over, 0))
        _, (x, y) = pill.place_now()
        if collapsed:
            assert abs(x * room.width() - place[0] * room.width()) <= ORB_SIZE
        # Saving and going back again must not let it wander.
        pill.expand_from_orb()
        before = pill._grip()
        pill.put_back(room, pill.place_now()[1])
        assert (pill._grip().topLeft() - before.topLeft()).manhattanLength() <= 2
        if collapsed:
            pill.collapse_to_orb()
            icon = pill._grip()
            for _ in range(3):
                pill.put_back(room, pill.place_now()[1])
            assert (pill._grip().topLeft() - icon.topLeft()).manhattanLength() <= 3
    finally:
        pill.hide()
        pill.deleteLater()
        theme.set_reduced_motion(None)


def test_a_drag_of_the_person_is_kept_and_used_at_the_next_start(
    qapp, backdrop, pump, tmp_path: Path
) -> None:
    places = Places(tmp_path / "bar.json")
    first = OverlayApp(
        FakeSession(), pill=Pill(palette=theme.Palette.for_mode("dark")),
        hotkeys_factory=FakeHotkeys, places=places,
    )  # fmt: skip
    first.start()
    try:
        first.pill.move(first.pill.x(), 0)
        assert not (tmp_path / "bar.json").exists()  # stepping aside is not a choice
        first.pill.moved_by_person.emit()
        left = first.pill._grip().center()
    finally:
        first.close()
    second = OverlayApp(
        FakeSession(), pill=Pill(palette=theme.Palette.for_mode("dark")),
        hotkeys_factory=FakeHotkeys, places=places,
    )  # fmt: skip
    second.start()
    try:
        assert (second.pill._grip().center() - left).manhattanLength() <= 4
    finally:
        second.close()


def test_the_bar_tells_the_program_and_the_step(qapp, backdrop, pump) -> None:
    app, session = make_app(backdrop)
    try:
        session.emit("progress", step=2, total=4, program="VS Code")
        wait_for(
            lambda: app.pill._transcript.text() == "VS Code \u00b7 2/4", pump, "no step is shown"
        )
        session.emit("recovery", cause="window_covered", active=True)
        waits = strings.text(app.locale, "recovering_covered")
        wait_for(lambda: app.pill._transcript.text() == waits, pump, "the wait is not told")
        session.emit("recovery", cause="window_covered", active=False)
        wait_for(
            lambda: app.pill._transcript.text() == "VS Code \u00b7 2/4", pump, "the step is gone"
        )
    finally:
        app.close()
