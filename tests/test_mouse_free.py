"""The buttons of the Calculator are pressed without the mouse, and the person keeps theirs."""

from dataclasses import replace
from typing import Any

import pytest

from calculator import calculator, display
from fake_desktop import Control, Pane
from test_a11y_ax import WINDOW, FakeElement, FakeValueRef, make_source
from test_one_answer import Planner
from test_only_window import Remote, ask, start  # noqa: F401
from ydev_pilot import api
from ydev_pilot.a11y import ax
from ydev_pilot.interfaces import BrainReply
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


def test_only_the_calculator_is_worked_in_place_and_close_gets_no_handle(monkeypatch) -> None:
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

    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.apple.TextEdit")
    # A button elsewhere has a handle for when it is covered, but the mouse comes first there.
    assert [bool(e.ref) for e in source.snapshot(window=WINDOW).elements] == [True, False, False]
    assert not source.direct and not source.presses_directly(WINDOW)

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


#: What the brain below types.
TYPING: dict[str, Any] = {"text": "comprar pão"}


class Writer(Remote):
    """Writes one text into the note and says that it is done."""

    def step(self, messages: list[Any], tools: list[Any], **options: Any) -> BrainReply:
        self.sent.append((messages, tools))
        call = {"name": "done", "arguments": {"summary": "Escrevi."}}
        if len(self.sent) == 1:
            call = {"name": "type_text", "arguments": TYPING}
        return BrainReply(tool_calls=[{"function": call}])


def notes(start: Any, *, takes: bool = True, covers: bool = False) -> tuple[Any, Pane, Pane]:  # noqa: F811
    """Notes with an open note behind the window that the person works in.

    That window always lies on the edge of Notes. With covers it hides the place of the text.
    """
    desk = start(Writer(), approve_all=False)
    note = Pane(1, "Notas", app="Notas", box=(20, 40, 320, 300))
    field = Control("textbox", "nota", (20, 40, 280, 200), value="antes ")
    note.controls.append(field)
    note.focused = field
    mine = Pane(2, "Carta", app="Pages", box=(60, 60, 300, 300) if covers else (300, 40, 400, 300))
    letter = Control("textbox", "carta", (20, 40, 200, 100), value="")
    mine.controls.append(letter)
    mine.focused = letter
    desk.panes[:], desk.active = [mine, note], mine
    read = desk._elements

    def elements(pane: Any, first: int) -> list[Any]:
        found = read(pane, first)
        return [replace(e, ref=str(e.id)) for e in found] if pane is note else found

    def set_text(element: Any, text: str, *, replace: bool = True, timeout_s: float = 1.0) -> bool:
        assert not replace
        if takes:
            field.value = f"{field.value}{text}"
        return takes

    desk._elements, desk.set_text = elements, set_text
    desk.presses_directly = desk.types_directly = lambda window: window.id == note.id
    api._get_runtime().config["auto"] = True
    return desk, note, mine


@pytest.mark.parametrize("covers", [False, True])
def test_a_text_goes_into_the_note_and_not_into_my_letter(start, covers: bool) -> None:  # noqa: F811
    desk, note, mine = notes(start, covers=covers)
    result, _ = ask("escreve comprar pão no Notas")
    assert result["ok"], result
    assert note.controls[0].value == "antes comprar pão"
    assert mine.controls[0].value == ""
    assert not [event for event in desk.events if event[0] in {"type", "left"}]
    assert (desk.active is mine) != covers


def test_a_note_that_refuses_gets_the_text_by_keyboard_once(start) -> None:  # noqa: F811
    desk, note, mine = notes(start, takes=False)
    result, _ = ask("escreve comprar pão no Notas")
    assert result["ok"], result
    assert note.controls[0].value == "antes comprar pão"
    assert mine.controls[0].value == ""
    assert [event for event in desk.events if event[0] == "type"] == [("type", "comprar pão")]


@pytest.mark.parametrize("at_end", [False, True])
def test_the_end_of_a_note_is_not_where_its_caret_stands(
    start, monkeypatch: pytest.MonkeyPatch, at_end: bool  # noqa: F811
) -> None:
    monkeypatch.setitem(TYPING, "at_end", at_end)
    desk, note, _ = notes(start)
    write, read, caret = desk.set_text, desk._elements, []
    desk._elements = lambda pane, first: [replace(e, focused=True) for e in read(pane, first)]

    def set_text(element: Any, text: str, **options: Any) -> bool:
        caret.append(element.focused)
        return write(element, text, **options)

    desk.set_text = set_text
    result, _ = ask("acrescenta comprar pão no Notas")
    assert result["ok"], result
    assert note.controls[0].value == "antes comprar pão"
    assert caret == [not at_end]


def test_a_text_for_the_end_goes_into_the_note_and_not_into_its_search(
    start, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    monkeypatch.setitem(TYPING, "at_end", True)
    desk, note, _ = notes(start)
    search = Control("textbox", "Buscar", (20, 10, 280, 22), value="leite")
    note.controls.append(search)
    note.focused = search
    result, _ = ask("acrescenta comprar pão no Notas")
    assert result["ok"], result
    assert (note.controls[0].value, search.value) == ("antes comprar pão", "leite")


@pytest.mark.parametrize(
    ("value", "after"),
    [
        ("pão, leite e café", "pão, suco e café"),
        ("pão e café", None),
        ("leite e mais leite", None),
    ],
)
def test_words_of_a_note_are_exchanged_only_when_they_are_there_once(
    start, monkeypatch: pytest.MonkeyPatch, value: str, after: str | None  # noqa: F811
) -> None:
    monkeypatch.setitem(TYPING, "text", "suco")
    monkeypatch.setitem(TYPING, "instead_of", "leite")
    desk, note, mine = notes(start)
    field = note.controls[0]
    field.value = value

    def exchange(element: Any, old: str, new: str) -> bool:
        field.value = field.value.replace(old, new)
        return True

    desk.exchange = exchange
    events: list[dict[str, Any]] = []
    api._get_runtime().bus.on("action", lambda **data: events.append(data))
    ask("troca leite por suco no Notas")
    assert field.value == (after or value)
    steps = [event for event in events if event["action"] == "type_text"]
    assert {step["status"] for step in steps} == {"planned", "done" if after else "failed"}
    assert "leite" not in str(steps) and "suco" not in str(steps)
    assert not [event for event in desk.events if event[0] in {"type", "left"}]


@pytest.mark.parametrize(
    ("value", "marked", "written"),
    [
        ("😀 pão e leite", "leite", [("range", (9, 5)), ("text", "suco")]),
        ("pão e leite", "outra", [("range", (6, 5))]),
        ("leite, leite", "leite", []),
        ("pão", "leite", []),
    ],
)
def test_only_the_old_words_get_replaced(monkeypatch, value: str, marked: str, written) -> None:
    note = FakeElement(AXRole="AXTextArea", AXTitle="nota", AXValue=value, AXSelectedText=marked)
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow", AXChildren=[note]))
    calls: list[Any] = []
    services = source._services
    services.kAXValueTypeCFRange = "range"
    services.AXUIElementSetMessagingTimeout = lambda node, seconds: 0
    services.AXValueCreate = lambda kind, place: place
    services.AXUIElementSetAttributeValue = lambda node, name, new: calls.append(
        ({"AXSelectedTextRange": "range", "AXSelectedText": "text"}[name], new)
    ) or 0
    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.apple.Notes")
    field = source.snapshot(window=WINDOW).elements[0]
    assert source.exchange(field, "leite", "suco") is (len(written) == 2)
    assert calls == written


def test_a_text_never_replaces_what_is_selected(monkeypatch) -> None:
    note = FakeElement(AXRole="AXTextArea", AXTitle="nota", AXValue="abc", AXFocused=True)
    note.attributes |= {"AXSelectedTextRange": FakeValueRef((1, 2)), "AXNumberOfCharacters": 9}
    secret = FakeElement(AXRole="AXTextField", AXSubrole="AXSecureTextField", AXTitle="senha")
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow", AXChildren=[note, secret]))
    calls: list[Any] = []
    answers = {"AXSelectedTextRange": 0, "AXSelectedText": 0}
    services = source._services
    services.kAXValueTypeCFRange = "range"
    services.AXUIElementSetMessagingTimeout = lambda node, seconds: 0
    services.AXValueCreate = lambda kind, value: value
    services.AXValueGetValue = lambda value, kind, output: (True, value.value)

    def write(node: Any, name: str, value: Any) -> int:
        calls.append((name, value))
        return answers[name]

    services.AXUIElementSetAttributeValue = write

    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.apple.calculator")
    assert not any(e.ref for e in source.snapshot(window=WINDOW).elements)
    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.apple.Notes")
    field, password = source.snapshot(window=WINDOW).elements
    assert field.ref and not password.ref

    # The body of a real note does not say whether it is enabled.
    del note.attributes["AXEnabled"]
    for writable in (False, True):
        services.AXUIElementIsAttributeSettable = lambda node, name, out, w=writable: (0, w)
        field = source.snapshot(window=WINDOW).elements[0]
        assert field.enabled == writable
    # An empty one has no value, and one that cannot be read must not look empty.
    del note.attributes["AXValue"]
    for count, value in ((0, ""), (9, None)):
        note.attributes["AXNumberOfCharacters"] = count
        assert source.snapshot(window=WINDOW).elements[0].value == value

    assert source.set_text(field, "x", replace=False)
    assert calls == [("AXSelectedTextRange", (3, 0)), ("AXSelectedText", "x")]
    calls.clear()
    assert source.set_text(replace(field, focused=False), "x", replace=False)
    assert calls[0] == ("AXSelectedTextRange", (9, 0))
    calls.clear()
    assert not source.set_text(field, "x")  # Replacing a whole note is never done this way.
    assert not source.invoke(field) and not calls
    answers["AXSelectedTextRange"] = -25200
    assert not source.set_text(field, "x", replace=False)
    assert [name for name, _ in calls] == ["AXSelectedTextRange"]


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


def test_more_programs_can_be_worked_in_place(monkeypatch) -> None:
    monkeypatch.setattr(ax, "_bundle_id", lambda pid: "com.example.editor")
    assert not ax.AxSource().presses_directly(WINDOW)
    assert ax.AxSource(mouse_free_apps=["com.example.editor"]).presses_directly(WINDOW)


def test_only_a_named_electron_program_is_asked_for_its_controls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[tuple[str, bool]] = []
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow"))
    monkeypatch.setattr("ydev_pilot.a11y.ax._bundle_id", lambda pid: "com.microsoft.VSCode")
    source._services.AXUIElementSetAttributeValue = lambda node, name, value: (
        asked.append((name, value)) or 0
    )
    source.snapshot()
    source._electron_apps = {"com.example.Other"}
    source.snapshot()
    assert asked == []  # not named, so the program stays as it is
    source._opened_up.clear()
    source._electron_apps = {"com.microsoft.VSCode"}
    source.snapshot()
    source.snapshot()
    assert asked == [("AXManualAccessibility", True)]
