"""The buttons of the Calculator are pressed without the mouse, and the person keeps theirs."""

from dataclasses import replace
from typing import Any

import pytest

from calculator import calculator, display
from fake_desktop import Pane
from test_a11y_ax import WINDOW, FakeElement, FakeValueRef, make_source
from test_one_answer import Planner
from test_only_window import ask, start  # noqa: F401
from ydev_pilot import api
from ydev_pilot.a11y import ax
from ydev_pilot.safety.killswitch import KillSwitch
from ydev_pilot.safety.takeover import TakeoverWatcher


def direct(desk: Any, works: bool = True) -> list[str]:
    """Give the pretend desktop the press of the Mac, for the Calculator only."""
    presses: list[str] = []
    read = desk._elements

    def elements(pane: Any, first: int) -> list[Any]:
        found = read(pane, first)
        if pane.app != "Calculadora":
            return found
        return [
            replace(e, ref=f"{pane.id}/{e.id}") if e.role == "button" else e for e in found
        ]

    def invoke(element: Any, *, timeout_s: float = 1.0) -> bool:
        if not works:
            return False
        number, index = map(int, element.ref.split("/"))
        presses.append(element.name)
        desk.pane(number).controls[index].act()
        return True

    desk._elements, desk.invoke = elements, invoke
    desk.presses_directly = lambda window: desk.pane(window.id).app == "Calculadora"
    return presses


def sum_with(start: Any, *others: Pane, works: bool = True) -> tuple[Any, list[str], Pane]:  # noqa: F811
    desk = start(Planner(), approve_all=False)
    pane = calculator()
    desk.panes[:], desk.active = [pane, *others], pane
    presses = direct(desk, works)
    api._get_runtime().config["auto"] = True
    result, _ = ask("faça 15+25 na calculadora")
    assert result["ok"], result
    assert display(pane) == "40"
    return desk, presses, pane


def test_a_sum_never_touches_the_mouse(start) -> None:  # noqa: F811
    desk, presses, _ = sum_with(start)
    assert presses[-6:] == [*"15+25="]
    assert desk.pointer == (0, 0)
    assert not [event for event in desk.events if event[0] == "left"]


def test_a_press_that_is_refused_goes_through_the_mouse(start) -> None:  # noqa: F811
    desk, presses, _ = sum_with(start, works=False)
    assert not presses
    assert [name for kind, name in desk.events if kind == "left"][-6:] == [*"15+25="]


@pytest.mark.parametrize("covers", [False, True])
def test_the_window_in_use_stays_in_front_unless_it_covers(start, covers: bool) -> None:  # noqa: F811
    desk = start(Planner(), approve_all=False)
    pane = calculator()
    mine = Pane(2, "Carta", app="Notas", box=(60, 60, 200, 300) if covers else (400, 40, 300, 300))
    desk.panes[:], desk.active = [pane, mine], pane
    presses = direct(desk)
    press = desk.invoke

    def and_i_change_the_window(element: Any, **options: Any) -> bool:
        done = press(element, **options)
        if len(presses) == 4:
            desk.raise_(mine)
            desk.events.append(("mine", ""))
        return done

    desk.invoke = and_i_change_the_window
    api._get_runtime().config["auto"] = True
    result, _ = ask("faça 15+25 na calculadora")
    assert result["ok"], result
    assert display(pane) == "40"
    later = desk.events[desk.events.index(("mine", "")) :]
    assert (desk.active is pane) == covers
    assert any(event[0] == "activate" for event in later) == covers


def test_only_the_buttons_of_the_calculator_get_a_handle(monkeypatch) -> None:
    nodes = [
        FakeElement(AXRole="AXButton", AXTitle="7", AXSize=FakeValueRef((40, 40))),
        FakeElement(AXRole="AXButton", AXTitle="x", AXSubrole="AXCloseButton"),
        FakeElement(AXRole="AXTextField", AXTitle="Campo"),
    ]
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow", AXChildren=nodes))
    pressed: list[Any] = []
    answer = [0]
    source._services.AXUIElementSetMessagingTimeout = lambda node, seconds: 0

    def act(node: Any, name: str) -> int:
        pressed.append((node, name))
        return answer[0]

    source._services.AXUIElementPerformAction = act

    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.apple.Notes")
    assert not any(e.ref for e in source.snapshot(window=WINDOW).elements)
    assert not source.direct

    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.apple.calculator")
    seven, close, entry = source.snapshot(window=WINDOW).elements
    assert source.direct
    assert seven.ref and not close.ref and not entry.ref
    assert source.invoke(seven) and pressed == [(nodes[0], "AXPress")]
    assert not source.invoke(close)
    assert not source.invoke(replace(seven, enabled=False))
    answer[0] = -25204  # No answer in time: it may have arrived, so it is not sent again.
    assert source.invoke(seven)
    answer[0] = -25206  # The button does not know this action.
    assert not source.invoke(seven)


def test_moving_the_mouse_pauses_only_while_the_task_needs_it() -> None:
    stop, place, free = KillSwitch(), [(0, 0)], [True]
    watcher = TakeoverWatcher(stop, lambda: place[0], mouse_free=lambda: free[0])
    for x in range(0, 900, 300):
        place[0] = (x, 0)
        assert not watcher.poll_once()
    free[0] = False
    assert not watcher.poll_once()
    place[0] = (0, 0)
    assert watcher.poll_once() and stop.paused
