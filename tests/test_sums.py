"""A plain sum is done on the Calculator and read from its display, without any model."""

from typing import Any

import pytest

from calculator import calculator, display
from fake_desktop import Pane
from test_mouse_free import direct
from test_one_answer import Planner
from test_only_window import ask, start  # noqa: F401
from ydev_pilot import api
from ydev_pilot.a11y import ax
from ydev_pilot.actions import installed
from ydev_pilot.agent.executor import Executor
from ydev_pilot.agent.sums import same_sum, spoken_sum, written


@pytest.fixture(autouse=True)
def _apps(monkeypatch: pytest.MonkeyPatch) -> None:
    app = ("Calculadora", "/System/Applications/Calculator.app")
    monkeypatch.setattr(installed, "programs", lambda: {"calculadora": app})


@pytest.mark.parametrize(
    ("said", "keys"),
    [
        ("Calcule 30 + 12 na Calculadora", "30+12"),
        ("Quanto é 5 vezes 3 na calculadora?", "5×3"),
        ("Bora fazer 1.500,50 dividido por 2 na calculadora", "1500,50÷2"),
        ("Abre a calculadora e soma 15 + 15 + 30", "15+15+30"),
        ("Na calculadora, 7 menos 2", "7-2"),
        ("Calcule 1.5 + 2 na calculadora", None),  # One and a half, or a slip for 15?
        ("Calcule 10% de 50 na calculadora", None),
        ("Calcule 30 + 12", None),
        ("Não calcule 3 + 4 na calculadora", None),
        ("Calcule 3 + 4 na calculadora e anota no Notas", None),
        ("Calcule 0 + 4 na calculadora", None),
    ],
)
def test_what_is_a_plain_sum(said: str, keys: str | None) -> None:
    assert spoken_sum(said) == (None if keys is None else [*keys])


def test_the_display_has_to_show_this_very_sum() -> None:
    assert same_sum([*"1500,5×2-1"], "1.500,5×2−1")
    assert not same_sum([*"15+25"], "15+255")
    assert written([*"15+25"]) == "15 + 25"


def mac(start: Any, *, before: str = "", opened: bool = True) -> tuple[Any, Pane, Any, list[str]]:  # noqa: F811
    """The pretend calculator with a display that can be read, as on a Mac."""
    brain = Planner()
    desk = start(brain, approve_all=False)
    pane = calculator()
    last = [""]
    for control in pane.controls[1:]:
        def act(key: Any = control.act, name: str = control.name) -> None:
            shown = display(pane)
            key()
            last[0] = shown if name == "=" else ""

        control.act = act
    for key in before:
        next(c for c in pane.controls if c.name == key).act()
    letter = Pane(2, "Carta", app="Pages", box=(400, 40, 300, 300))
    desk.panes[:], desk.active = [letter, pane] if opened else [letter], letter
    presses = direct(desk)
    desk.display = lambda window: (last[0], display(pane))
    api._get_runtime().config["auto"] = True
    return desk, pane, brain, presses


@pytest.mark.parametrize("before", ["", "7", "15+20", "15+20="])
def test_a_sum_needs_no_model_and_no_picture(start, before: str) -> None:  # noqa: F811
    desk, pane, brain, presses = mac(start, before=before)
    result, _ = ask("faça 15+25 na calculadora")
    assert result["ok"], result
    assert result["summary"] == "15 + 25 = 40" and display(pane) == "40"
    assert presses[-6:] == [*"15+25="]
    assert not brain.sent  # Nothing left this computer.
    assert desk.pointer == (0, 0) and desk.active.app == "Pages"


@pytest.mark.parametrize("works", [True, False])
def test_clearing_an_empty_calculator_is_no_failure(start, works: bool) -> None:  # noqa: F811
    desk, pane, _, presses = mac(start)
    desk.active = pane
    if not works:  # Refused, so the mouse does it.
        desk.invoke = lambda element, **options: False
    does = Executor(desk, desk, desk, desk, lambda: desk, ask=lambda _: True)
    result = does.click_on("AC")
    assert result.ok and display(pane) == "0", result
    assert presses == (["Limpar tudo"] if works else [])


def test_a_clear_key_that_does_nothing_still_fails(start) -> None:  # noqa: F811
    desk, pane, _, _ = mac(start, before="15")
    desk.active = pane
    desk.invoke = lambda element, **options: True
    does = Executor(desk, desk, desk, desk, lambda: desk, ask=lambda _: True)
    result = does.click_on("Limpar")
    assert not result.ok and result.code == "unverified" and display(pane) == "15"


def test_a_closed_calculator_is_opened(start, monkeypatch) -> None:  # noqa: F811
    desk, pane, brain, _ = mac(start, opened=False)
    monkeypatch.setitem(
        Executor.__init__.__kwdefaults__, "launch", lambda what: desk.add(pane)
    )
    result, _ = ask("faça 15+25 na calculadora")
    assert result["ok"] and display(pane) == "40" and not brain.sent


def test_a_key_of_mine_in_between_never_gives_a_wrong_answer(start) -> None:  # noqa: F811
    desk, pane, brain, presses = mac(start)
    press = desk.invoke

    def and_i_press_too(element: Any, **options: Any) -> bool:
        done = press(element, **options)
        if presses == [*"15+"]:
            next(c for c in pane.controls if c.name == "9").act()
        return done

    desk.invoke = and_i_press_too
    result, _ = ask("faça 15+25 na calculadora")
    # The model takes over, clears the display and does it again.
    assert brain.sent and result["ok"] and display(pane) == "40"


def test_a_stop_ends_the_sum(start) -> None:  # noqa: F811
    desk, _, brain, presses = mac(start)
    press = desk.invoke

    def then_stop(element: Any, **options: Any) -> bool:
        done = press(element, **options)
        if len(presses) == 2:
            api._get_runtime().stop.stop()
        return done

    desk.invoke = then_stop
    result, _ = ask("faça 15+25 na calculadora")
    assert not result["ok"] and presses == [*"15"] and not brain.sent


def test_only_the_calculator_has_a_display(monkeypatch) -> None:
    from test_a11y_ax import WINDOW, FakeElement, make_source

    def view(place: str, text: str) -> FakeElement:
        said = FakeElement(AXRole="AXStaticText", AXValue=text)
        return FakeElement(AXRole="AXScrollArea", AXIdentifier=place, AXChildren=[said])

    views = [
        view("StandardResultView", "\u200e30\u200e+\u200e12"),
        view("StandardInputView", "\u200e42"),
    ]
    window = FakeElement(AXRole="AXWindow", AXChildren=[FakeElement(AXChildren=views)])
    source = make_source(monkeypatch, window)
    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.apple.calculator")
    assert source.display(WINDOW) == ("30+12", "42")
    views.pop()
    assert source.display(WINDOW) is None
    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.apple.Notes")
    assert source.display(WINDOW) is None
