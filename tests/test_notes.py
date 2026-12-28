"""A text for Notes opens the program when needed and never lands in a note nobody named."""

from dataclasses import replace
from typing import Any

import pytest

from fake_desktop import Control, Pane
from test_only_window import Remote, ask, start  # noqa: F401
from ydev_pilot import api
from ydev_pilot.actions import installed
from ydev_pilot.agent.executor import Executor
from ydev_pilot.agent.notes import Note, for_notes, spoken_note
from ydev_pilot.agent.route import parse

APPS = {
    "notas": ("Notas", "/System/Applications/Notes.app"),
    "notes": ("Notes", "/System/Applications/Notes.app"),
    "calculadora": ("Calculadora", "/System/Applications/Calculator.app"),
}


@pytest.fixture(autouse=True)
def _apps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(installed, "programs", lambda: APPS)


@pytest.mark.parametrize(
    ("said", "note"),
    [
        ("Escreva comprar pão no notas", Note("comprar pão")),
        ("Escreve no Notas comprar pão", Note("comprar pão")),
        ("Escreve comprar pão nas notas", Note("comprar pão")),
        ("Escreve comprar pão em uma nota nova", Note("comprar pão", fresh=True)),
        ("Abre o Notas e escreve comprar pão", Note("comprar pão", fresh=True, open=True)),
        ("Escreve nas notas fiscais falta o nome", None),
        ("Escreve comprar pão", None),
        ("Escreva oi no nome", None),
        ("Abre o Notas", None),
        ("Abre a Calculadora e escreve 12", None),
    ],
)
def test_what_is_meant_for_notes(said: str, note: Note | None) -> None:
    assert for_notes(parse(said)) == note


@pytest.mark.parametrize(
    ("said", "text"),
    [
        ("Bora adicionar anotação de regar as plantas dia 3 no Notas", "regar as plantas dia 3"),
        ("Adiciona uma anotação no Notas: regar as plantas dia 3", "regar as plantas dia 3"),
        ("Cria uma nota nova no Notas e escreve comprar pão", "comprar pão"),
        ("Pode criar uma nova nota para comprar pão?", "comprar pão"),
        ("Cria uma nota dizendo que a reunião mudou", "a reunião mudou"),
        ("Escreve uma nota com o título Compras", "Compras"),
        ("Anota no Notas que preciso regar as plantas", "preciso regar as plantas"),
        ("Anota regar as plantas dia 3 no Notas", "regar as plantas dia 3"),
        ("Anota regar as plantas", None),
        ("Não cria uma nota de comprar pão", None),
        ("Como cria uma nota de texto?", None),
        ("Cria uma nota com uma receita de bolo", None),
        ("Cria uma nota de comprar pão e depois manda pro João", None),
        ("Cria uma nota fiscal de 200 reais", None),
        ("Apaga a nota de comprar pão", None),
    ],
)
def test_notes_the_way_people_ask_for_them(said: str, text: str | None) -> None:
    assert spoken_note(said) == (Note(text, fresh=True) if text else None)


def notes(start: Any, monkeypatch: Any, *, opened: bool, button: bool = True) -> Any:  # noqa: F811
    """A Mac with somebody's note in Notes, which may have no window yet."""
    brain = Remote()
    desk = start(brain, approve_all=False)
    pane = Pane(7, "Notas", app="Notas", box=(20, 40, 340, 300))
    mine = Control("textbox", "nota", (20, 80, 300, 200), value="segredo")
    pane.controls.append(mine)

    def new_note() -> None:
        pane.controls[0] = Control("textbox", "nota", (20, 80, 300, 200), value="")
        pane.focused = pane.controls[0]

    if button:
        pane.controls.append(Control("button", "Nova Nota", (20, 20, 100, 30), new_note))
    letter = Pane(8, "Carta", app="Pages", box=(400, 40, 300, 300))
    field = Control("textbox", "carta", (20, 40, 200, 100), value="")
    letter.controls.append(field)
    letter.focused = field
    desk.panes[:], desk.active = [letter, pane] if opened else [letter], letter
    read = desk._elements
    desk._elements = lambda p, first: [
        replace(e, ref=str(e.id)) if p is pane else e for e in read(p, first)
    ]

    def set_text(element: Any, text: str, *, replace: bool = True, timeout_s: float = 1.0) -> bool:
        pane.controls[0].value = f"{pane.controls[0].value}{text}"
        return True

    def invoke(element: Any, *, timeout_s: float = 1.0) -> bool:
        pane.controls[int(element.ref)].act()
        return True

    desk.set_text, desk.invoke = set_text, invoke
    desk.presses_directly = desk.types_directly = lambda window: window.id == 7
    opens: list[str] = []

    def launch(what: str) -> None:
        opens.append(what)
        desk.add(pane) if pane not in desk.panes else desk.raise_(pane)

    monkeypatch.setitem(Executor.__init__.__kwdefaults__, "launch", launch)
    api._get_runtime().config["auto"] = True
    return desk, pane, mine, field, brain, opens


@pytest.mark.parametrize(
    "said",
    [
        "Escreva comprar pão no notas",
        "Escreve no Notas comprar pão",
        "Bora adicionar anotação de comprar pão no Notas",
    ],
)
def test_closed_notes_are_opened_with_a_new_note(start, monkeypatch, said: str) -> None:  # noqa: F811
    _, pane, mine, field, brain, _ = notes(start, monkeypatch, opened=False)
    result, _ = ask(said)
    assert result["ok"], result
    assert pane.controls[0].value == "comprar pão"
    assert (mine.value, field.value) == ("segredo", "")
    assert not brain.sent  # Nothing of the notes left this computer.


def test_opening_notes_to_write_never_adds_to_the_note_that_is_there(start, monkeypatch) -> None:  # noqa: F811
    _, pane, mine, field, _, _ = notes(start, monkeypatch, opened=True)
    result, _ = ask("Abre o Notas e escreve comprar pão")
    assert result["ok"], result
    assert pane.controls[0].value == "comprar pão"
    assert (mine.value, field.value) == ("segredo", "")


def test_the_open_note_gets_the_text_and_my_window_stays(start, monkeypatch) -> None:  # noqa: F811
    desk, _, mine, field, _, opens = notes(start, monkeypatch, opened=True)
    result, _ = ask("Escreve comprar pão no Notas")
    assert result["ok"], result
    assert (mine.value, field.value) == ("segredocomprar pão", "")
    assert desk.active.app == "Pages" and not opens


def test_without_a_new_note_nothing_is_written(start, monkeypatch) -> None:  # noqa: F811
    _, _, mine, field, brain, _ = notes(start, monkeypatch, opened=False, button=False)
    result, _ = ask("Escreve comprar pão no Notas")
    assert not result["ok"] and "wrote nothing" in result["summary"]
    assert (mine.value, field.value) == ("segredo", "") and not brain.sent


def test_a_big_blinking_caret_costs_no_time(start, monkeypatch) -> None:  # noqa: F811
    _, pane, _, _, _, _ = notes(start, monkeypatch, opened=True)

    def never_still(*args: Any, **options: Any) -> None:
        raise AssertionError("no picture has to stand still for a text that can be read")

    monkeypatch.setattr("ydev_pilot.agent.executor.wait_until_still", never_still)
    monkeypatch.setattr("ydev_pilot.agent.finder.wait_until_still", never_still)
    result, _ = ask("Bora adicionar anotação de comprar pão no Notas")
    assert result["ok"], result
    assert pane.controls[0].value == "comprar pão"


def test_a_text_that_does_not_arrive_is_never_called_done(start, monkeypatch) -> None:  # noqa: F811
    desk, _, mine, _, _, _ = notes(start, monkeypatch, opened=True)
    desk.set_text = lambda *args, **options: True
    result, _ = ask("Escreve comprar pão no Notas")
    assert mine.value == "segredo" and "Typed" not in result["summary"]


@pytest.mark.parametrize(
    ("target", "clicks"),
    [('{"type": "button", "path": [0]}', False), ("the round thing", False), ("fechar", True)],
)
def test_a_window_is_never_closed_by_mistake(start, target: str, clicks: bool) -> None:  # noqa: F811
    desk = start(Remote(), approve_all=False)
    pane = Pane(7, "Notas", app="Notas", box=(20, 40, 340, 300))
    pane.button("close button", closes_window=True)
    desk.panes[:], desk.active = [pane], pane
    desk.sees[target] = (100, 90)
    api._get_runtime().config["auto"] = True
    executor = api._executor(None)
    executor.finder.eyes = desk
    result = executor.click_on(target)
    assert any(event[0] == "left" for event in desk.events) == clicks
    assert clicks or (result.code == "not_found" and "did not click" in result.error)
