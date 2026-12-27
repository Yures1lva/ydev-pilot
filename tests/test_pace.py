"""How long a planned click takes, and that a program which reacts late still gets the right one."""

from typing import Any

import pytest

from calculator import calculator, display
from fake_desktop import Clock, Control, Desktop, Pane
from ydev_pilot.agent.executor import Executor

GLIDE, CURSOR, CAPTURE = 0.33, 0.185, 0.03


class Timed(Desktop):
    """Takes as long as a Mac did: the arrow, the pointer and a picture of the window."""

    def __init__(self, clock: Clock, *panes: Pane) -> None:
        super().__init__(*panes)
        self.clock = clock

    def capture(self, monitor: int | None = None) -> Any:
        self.clock.sleep(CAPTURE)
        return super().capture(monitor)

    def glide_to(self, point: Any) -> None:
        super().glide_to(point)
        self.clock.sleep(GLIDE)

    def move(self, x: int, y: int, glide: float | None = None) -> None:
        super().move(x, y, glide)
        self.clock.sleep(CURSOR)


def executor(desk: Desktop) -> Executor:
    return Executor(desk, desk, desk, desk, lambda: desk, ask=lambda _: True, overlay=desk)


def follow(does: Executor, planned: bool) -> None:
    does.more_follows = planned


def test_a_planned_click_waits_less_and_shows_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock(monkeypatch)
    pane = calculator()
    desk = Timed(clock, pane)
    does = executor(desk)
    took = []
    for index, key in enumerate("15+25="):
        follow(does, index < 5)
        begun = clock.now
        assert does.click_on(key).ok
        took.append(clock.now - begun)
    assert display(pane) == "40"
    assert len(desk.glides) == 6
    waits = [seconds - GLIDE - CURSOR for seconds in took]
    assert max(waits[:5]) < 0.45
    assert waits[5] > waits[4] + 0.1  # the model looks next, so the last one is waited for


@pytest.mark.parametrize("planned", [True, False])
@pytest.mark.parametrize("late", [step * 0.05 for step in range(1, 17)])
def test_a_late_change_never_gets_the_click_meant_for_the_old_place(
    monkeypatch: pytest.MonkeyPatch, late: float, planned: bool
) -> None:
    clock = Clock(monkeypatch)
    pane = Pane(1, "Editor", app="Editor")
    pane.controls = [
        Control("button", "Abrir", (20, 30, 140, 36)),
        Control("button", "Salvar", (20, 100, 140, 36)),
        Control("button", "Apagar tudo", (20, 200, 140, 36)),
    ]
    opens, saves, wipes = pane.controls

    def swap() -> None:
        saves.box, wipes.box = wipes.box, saves.box

    def press() -> None:
        opens.selected = True  # it lights up at once, the rest comes later
        clock.after(late, swap)

    opens.act = press
    desk = Timed(clock, pane)
    does = executor(desk)
    follow(does, planned)
    assert does.click_on("Abrir").ok
    follow(does, False)
    does.click_on("Salvar")
    assert desk.presses("Apagar tudo") == 0
    assert desk.presses("Salvar") >= 1
