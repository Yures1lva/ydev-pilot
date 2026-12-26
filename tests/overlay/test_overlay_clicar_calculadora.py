"""The first real clicks: one yes is one click, and every surprise ends the run."""

import sys
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image
from PySide6.QtCore import QObject, QTimer, Signal

from ydev_pilot.agent.result import CommandFailed
from ydev_pilot.interfaces import Point, Shot
from ydev_pilot.perception.windows import Window

SCRIPTS = Path(__file__).parents[2] / "scripts"
CALC = Window(7, app="Calculadora", box=(100, 100, 230, 408))
PLAN = [("7", Point(134, 311)), ("+", Point(296, 419)), ("8", Point(188, 311))]


@pytest.fixture
def clicks(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import clicar_calculadora

    monkeypatch.setattr(clicar_calculadora, "esperar", lambda _ms: None)
    yield clicar_calculadora
    for name in ("clicar_calculadora", "ensaio_tela_real", "teste_gemini"):
        sys.modules.pop(name, None)


class Desk:
    """A calculator that changes with each click, and nothing real."""

    def __init__(self) -> None:
        self.order, self.done, self.raised = [CALC], [], 0
        self.dead = False
        self.repainted = None

    def windows(self):
        return self.order

    def activate(self, _window) -> bool:
        self.raised += 1
        return True

    def click(self, x: int, y: int) -> None:
        self.done.append((x, y))

    def photo(self, _window) -> Shot:
        image = Image.new("RGB", (460, 816), "black")
        shown = 0 if self.dead else len(self.done)
        image.paste("white", (300, 100, 300 + 20 * shown, 130))
        if self.repainted:
            image.paste("white", self.repainted)
        return Shot(image, 1, (200, 200), 2.0)


def run(clicks, desk: Desk, answers, plan=PLAN, meanwhile=lambda n: None):
    asked: list[str] = []
    given = iter(answers)

    class Card(QObject):
        answered, finished = Signal(str, str), Signal(bool)

        def __init__(self, prompt: str, **_kwargs) -> None:
            super().__init__()
            asked.append(prompt)

        def show_card(self) -> None:
            choice = next(given)

            def answer() -> None:
                meanwhile(len(asked))
                if choice:
                    self.answered.emit("r1", choice)
                self.finished.emit(choice == "Allow")

            QTimer.singleShot(0, answer)

    work = clicks.Cliques(CALC, desk, desk, foto=desk.photo, cartao=Card)
    done = work.fazer("Some 7 mais 8", plan)
    work.painel.hide()
    return done, asked, work


def test_each_click_has_its_own_question_and_yes(clicks, qapp) -> None:
    desk = Desk()
    done, asked, work = run(clicks, desk, ["Allow"] * 4)
    assert done and desk.done == [(point.x, point.y) for _, point in PLAN]
    assert asked == ["Bring Calculadora to the front?", 'Click "7" in Calculadora?',
                     'Click "+" in Calculadora?', 'Click "8" in Calculadora?']  # fmt: skip
    entries = work.linha.entries
    assert [entry.state for entry in entries] == ["", "ok", "ok", "ok", "ok", "ok"]
    assert entries[2].text == 'Clicar em "7" em Calculadora'
    with pytest.raises(CommandFailed, match="without your yes"):
        work.maos.click(1, 1)  # the yes ended with its click


@pytest.mark.parametrize(("answer", "state"), [("Deny", "denied"), ("", "denied")])
def test_a_no_or_silence_ends_everything(clicks, qapp, answer: str, state: str) -> None:
    desk = Desk()
    done, asked, work = run(clicks, desk, ["Allow", "Allow", answer])
    assert not done and len(desk.done) == 1 and len(asked) == 3
    assert work.linha.entries[-2].state == state

    desk = Desk()
    done, asked, _ = run(clicks, desk, [answer])
    assert not done and not desk.done and not desk.raised and len(asked) == 1


def test_surprises_after_the_yes_stop_the_click(clicks, qapp) -> None:
    def covered(desk: Desk) -> None:
        desk.order = [Window(9, app="Mail", box=(0, 0, 900, 900)), CALC]

    def moved(desk: Desk) -> None:
        desk.order = [replace(CALC, box=(300, 100, 230, 408))]

    def closed(desk: Desk) -> None:
        desk.order = []

    def changed(desk: Desk) -> None:
        desk.repainted = (30, 380, 110, 460)  # around the 7

    for surprise in (covered, moved, closed, changed):
        desk = Desk()
        done, _, _ = run(clicks, desk, ["Allow", "Allow"], meanwhile=lambda n, s=surprise, d=desk:
                         s(d) if n == 2 else None)  # fmt: skip
        assert not done and not desk.done, surprise.__name__


def test_points_outside_the_buttons_are_never_asked_for(clicks, qapp) -> None:
    for point in (Point(114, 125), Point(900, 311)):  # the close button and beside the window
        desk = Desk()
        done, asked, _ = run(clicks, desk, ["Allow"], plan=[("x", point)])
        assert not done and not desk.done and len(asked) == 1


def test_a_click_without_an_effect_ends_the_run(clicks, qapp) -> None:
    desk = Desk()
    desk.dead = True
    done, _, work = run(clicks, desk, ["Allow", "Allow"])
    assert not done and len(desk.done) == 1
    assert work.linha.entries[-2].state == "failed"
