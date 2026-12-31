"""A window lies in front, but the bar of Ydev Pilot is the active program."""

from typing import Any

import pytest

from fake_desktop import Control, Pane
from test_executor import bench, clock  # noqa: F401


@pytest.fixture
def asleep(bench: Any) -> tuple[Any, Pane]:  # noqa: F811
    """The first click or key only wakes the program, as in Safari."""
    pane = Pane(1, "Page")
    pane.button("Save", lambda: setattr(pane, "typed", "saved"))
    pane.controls.append(Control("textbox", "Name", (20, 100, 200, 30), value=""))
    pane.controls.append(Control("listitem", "Card", (20, 200, 80, 30), lambda: None))
    pane.controls.append(Control("listitem", "Box", (300, 200, 80, 30), lambda: None))
    desk = bench(pane)
    desktop = desk.desktop
    desktop.sleeps = True
    desktop.awake = lambda window: not desktop.sleeps
    wake = desktop.activate

    def activate(window: Any) -> bool:
        desktop.sleeps = False
        return wake(window)

    desktop.activate = activate

    def sleepy(plain: Any) -> Any:
        def do(*args: Any, **options: Any) -> None:
            if desktop.sleeps:
                desktop.sleeps = False
                desktop.events.append(("lost",))
                return
            plain(*args, **options)

        return do

    for name in ("click", "drag", "type_text", "press_keys"):
        setattr(desktop, name, sleepy(getattr(desktop, name)))
    return desk, pane


@pytest.mark.parametrize(
    "request_", ["Click Save", "Type Ana into Name", "Drag Card to Box", "Press f5"]
)
def test_the_first_action_reaches_the_program(asleep: Any, request_: str) -> None:
    desk, pane = asleep
    pane.on_key = lambda keys: setattr(pane, "typed", "keys")
    desk.say(request_)
    events = [event[0] for event in desk.desktop.events]
    assert "lost" not in events
    assert events.count("activate") == 1


def test_text_for_a_field_with_the_caret_waits_for_the_program(asleep: Any) -> None:
    desk, pane = asleep
    pane.focused = pane.controls[1]
    assert desk.say("Type Ana").ok
    assert pane.controls[1].value == "Ana"


def test_dragging_between_points_wakes_the_program(asleep: Any) -> None:
    desk, _ = asleep
    desk.executor().drag_between((110, 255), (390, 255))
    kinds = [event[0] for event in desk.desktop.events]
    assert "drag" in kinds and "lost" not in kinds


def test_an_active_program_is_left_alone(asleep: Any) -> None:
    desk, pane = asleep
    desk.desktop.sleeps = False
    assert desk.say("Click Save").ok and pane.typed == "saved"
    assert not [event for event in desk.desktop.events if event[0] == "activate"]
