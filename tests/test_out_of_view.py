"""Controls below the edge of a window, and texts of several lines."""

from dataclasses import replace
from typing import Any

import pytest

from fake_desktop import Control, Pane
from test_actions import RecordingBackend
from test_executor import bench, clock  # noqa: F401
from ydev_pilot.a11y import ax
from ydev_pilot.a11y.types import Element
from ydev_pilot.actions.input import PynputActuator
from ydev_pilot.agent.commands import Command
from ydev_pilot.agent.executor import _TO_END, _contains
from ydev_pilot.agent.targets import names_beyond


def long_page(bench: Any, *, scrolls: bool = True, reveals: bool = False) -> tuple[Any, Pane]:  # noqa: F811
    """A page with a button far below, that a browser names although nobody sees it."""
    pane = Pane(1, "Page")
    pane.controls.append(Control("button", "Top", (20, 40, 120, 30)))
    save = Control("button", "Finish", (20, 900, 120, 30), lambda: setattr(pane, "typed", "done"))
    pane.controls.append(save)
    desk = bench(pane)
    desktop, plain = desk.desktop, desk.desktop._elements

    def elements(one: Pane, first: int) -> list[Any]:
        height = one.box[3]
        return [
            replace(e, visible=one.box[1] <= e.center[1] < one.box[1] + height, hidden_ref="x")
            for e in plain(one, first)
        ]

    def move(by: int) -> None:
        for control in pane.controls:
            x, y, width, height = control.box
            control.box = (x, y - by, width, height)

    def scroll(direction: str, amount: int = 5, x: Any = None, y: Any = None) -> None:
        desktop.events.append(("scroll", direction, amount))
        if scrolls:
            move(150 if direction == "down" else -150)

    desktop._elements = elements
    desktop.scroll = scroll
    if reveals:
        desktop.reveal = lambda element: (move(700), desktop.events.append(("reveal",)), True)[2]
    return desk, pane


def test_a_button_below_the_edge_is_scrolled_to(bench: Any) -> None:  # noqa: F811
    desk, pane = long_page(bench)
    result = desk.say("Click Finish")
    assert result.ok, result
    assert pane.typed == "done"
    kinds = [event[0] for event in desk.desktop.input()]
    assert "scroll" in kinds and kinds[-1] == "left"
    assert set(kinds[:-1]) == {"scroll"}


def test_the_program_is_asked_first(bench: Any) -> None:  # noqa: F811
    desk, pane = long_page(bench, reveals=True)
    assert desk.say("Click Finish").ok
    assert pane.typed == "done"
    assert [event[0] for event in desk.desktop.input()] == ["reveal", "left"]


def test_what_cannot_be_reached_is_not_clicked(bench: Any) -> None:  # noqa: F811
    desk, pane = long_page(bench, scrolls=False)
    result = desk.say("Click Finish")
    assert (result.ok, result.code) == (False, "not_found")
    assert result.summary == (
        "Finish is outside the visible part of Page, so I did not touch it."
    )
    assert "left" not in [event[0] for event in desk.desktop.input()] and not pane.typed


def test_a_description_is_answered_with_what_lies_below(bench: Any) -> None:  # noqa: F811
    desk, pane = long_page(bench)
    pane.controls.append(Control("button", "Beside", (5000, 900, 120, 30)))
    result = desk.say("Click the button that is right at the end of the page")
    assert (result.ok, result.code) == (False, "not_found")
    assert result.reason.endswith("Out of sight further down: Finish.")


def test_a_long_page_tells_its_first_and_its_last_names() -> None:
    def button(number: int, visible: bool = False) -> Element:
        box = (10, 100 * number, 50, 20)
        return Element(number, "button", f"B{number}", None, box, visible=visible)

    window = (0, 0, 400, 300)
    page = [button(n, n < 3) for n in range(12, 0, -1)]
    assert names_beyond(page, window) == ["B3", "B4", "B9", "B10", "B11", "B12"]
    assert names_beyond([button(5, True)], window) == []
    assert names_beyond(page[:-1][-4:], window) == ["B3", "B4", "B5"]


def test_entries_of_a_list_are_not_told() -> None:
    chat = Element(1, "listitem", "Ana", None, (10, 900, 50, 20), visible=False)
    assert names_beyond([chat], (0, 0, 400, 300)) == []


def test_the_model_gets_what_was_scrolled_away(bench: Any) -> None:  # noqa: F811
    desk, _ = long_page(bench)
    finder = desk.executor().finder
    shot = finder.capture()
    window = desk.desktop.target()
    assert finder.out_of_sight(window, shot) == "below: Finish"
    desk.desktop.scroll("down")
    desk.desktop.scroll("down")
    desk.desktop.scroll("down")
    desk.desktop.scroll("down")
    finder.invalidate()
    assert finder.out_of_sight(window, shot) == "above: Top"
    assert finder.out_of_sight(None, shot) == ""


def test_scroll_to_goes_on_until_it_shows(bench: Any) -> None:  # noqa: F811
    desk, pane = long_page(bench)
    assert desk.say("Scroll to Finish").ok
    assert 0 <= pane.controls[1].box[1] < pane.box[3]


def test_a_visible_button_needs_no_scrolling(bench: Any) -> None:  # noqa: F811
    desk, _ = long_page(bench)
    desk.say("Click Top")
    assert [event[0] for event in desk.desktop.input()][:1] == ["left"]


@pytest.mark.parametrize(
    ("value", "arrived"),
    [
        ("linha 1\nlinha 2", True),
        ("before linha 1\n\n  linha 2 after\nmore", True),
        ("linha 1 linha 2", True),  # a field that does not tell its lines
        ("linha 1li\nnha 2", False),
        ("linha 1\nlinha", False),
        ("x\nlinha 1li\nnha 2", False),
        ("lin\nha 1\nlinha 2", False),
    ],
)
def test_lines_that_end_at_another_place_did_not_arrive(value: str, arrived: bool) -> None:
    assert _contains(value, "linha 1\nlinha 2") is arrived


def test_three_lines_keep_the_middle_one() -> None:
    assert _contains("a one\ntwo\nthree b", "one\ntwo\nthree")
    assert not _contains("one\ntw\nothree", "one\ntwo\nthree")
    assert not _contains("one\nother\nthree\none two three", "one\ntwo\nthree")


def test_the_program_gets_time_after_enter_and_tab() -> None:
    backend, slept = RecordingBackend(), []

    def sleep(seconds: float) -> None:
        slept.append(len(backend.events))

    PynputActuator(backend, sleep=sleep).type_text("a\nb\tc")
    enter = backend.events.index(("key_up", "enter")) + 1
    tab = backend.events.index(("key_up", "tab")) + 1
    assert {enter, tab} <= set(slept)


@pytest.mark.parametrize("at_end", [False, True])
def test_a_text_can_be_asked_for_at_the_end(bench: Any, at_end: bool) -> None:  # noqa: F811
    note = Control("textbox", "Note", (20, 40, 200, 30), value="Milk")
    desk = bench(Pane(1, "Page", controls=[note], focused=note))
    assert desk.executor().run(Command("type", text="\nTea", at_end=at_end)).ok
    assert (("keys", *_TO_END) in desk.desktop.input()) is at_end


def test_only_a_hidden_control_can_be_revealed(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_a11y_ax import FakeElement, FakeValueRef, make_source

    shown = FakeElement(AXRole="AXButton", AXTitle="Top")
    below = FakeElement(AXRole="AXLink", AXTitle="Low", AXPosition=FakeValueRef((0, 5000)))
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow", AXChildren=[shown, below]))
    asked: list[tuple] = []
    source._services.AXUIElementSetMessagingTimeout = lambda *_: 0
    source._services.AXUIElementPerformAction = lambda *call: asked.append(call) or 0
    top, low = source.snapshot().elements
    assert not source.reveal(top) and source.reveal(low)
    assert asked == [(below, "AXScrollToVisible")]
    assert low.ref == ""  # it cannot be pressed without the mouse
    source.snapshot()
    assert not source.reveal(low)  # only what was read last
    assert ax._CANNOT_COMPLETE


@pytest.mark.parametrize(
    ("value", "focused"), [("Main street", False), ("Main", True), ("", False)]
)
def test_a_text_goes_to_the_end_of_what_is_there(
    bench: Any, value: str, focused: bool  # noqa: F811
) -> None:
    field = Control("textbox", "Address", (20, 40, 200, 30), value=value)
    pane = Pane(1, "Page", controls=[field], focused=field if focused else None)
    desk = bench(pane)
    assert desk.say("Type more into Address").ok
    # With the caret there already, the person or an earlier step put it where it belongs.
    assert (("keys", *_TO_END) in desk.desktop.input()) is (bool(value) and not focused)
    assert field.value == value + "more"


@pytest.mark.parametrize(
    ("selection", "text", "whole"),
    [
        (("old.txt", "old"), "new.txt", True),
        (("old.txt", "old"), "new", False),
        (("old.txt.txt", "old"), "old.txt", True),
        (("old.tar.gz", "old"), "new.zip", False),
        (("old.txt", "old.txt"), "new.txt", False),
        (("old.txt", ""), "new.txt", False),
        (("Dear Ana", "Dear"), "Hello Ana", False),
        (("See a.txt", "See"), "Read a.txt", False),
        (None, "new.txt", False),
    ],
)
def test_a_file_name_is_replaced_with_its_ending(
    bench: Any,  # noqa: F811
    selection: tuple[str, str] | None,
    text: str,
    whole: bool,
) -> None:
    pane = Pane(1, "Folder")
    desk = bench(pane)
    desk.desktop.selection = lambda window: selection
    desk.executor().run(Command("type", text=text))
    assert (("keys", "mod", "a") in desk.desktop.events) is whole
