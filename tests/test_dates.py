"""Fields for a date or a time, which a browser shows as one small box for each part."""

from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from fake_desktop import Control, Pane
from test_executor import bench, clock  # noqa: F401
from ydev_pilot.agent.commands import Command
from ydev_pilot.agent.dates import entries

DAY = ["day", "month", "year"]
US = ["month", "day", "year"]
TIME = ["hour", "minute"]
NOW = date(2026, 12, 31)


@pytest.mark.parametrize(
    ("text", "kinds", "wanted"),
    [
        ("25/12/2026", DAY, ["25", "12", "2026"]),
        ("5/3/2026", DAY, ["05", "03", "2026"]),
        ("5/3/2026", US, ["05", "03", "2026"]),
        ("2026-12-25", US, ["12", "25", "2026"]),
        ("25 de dezembro de 2026", DAY, ["25", "12", "2026"]),
        ("1º de março de 2027", DAY, ["01", "03", "2027"]),
        ("December 25, 2026", DAY, ["25", "12", "2026"]),
        ("amanhã", DAY, ["01", "01", "2027"]),
        ("25/12", DAY, None),
        ("25/12/26", DAY, None),
        ("31/02/2026", DAY, None),
        ("25/12/2026 às 14h", DAY, None),
        ("quinta", DAY, None),
        ("14:30", TIME, ["14", "30"]),
        ("às 9h", TIME, ["09", "00"]),
        ("2:05 pm", TIME, ["14", "05"]),
        ("12 am", TIME, ["00", "00"]),
        ("14:30", [*TIME, "half"], ["02", "30", "p"]),
        ("25:10", TIME, None),
        ("13 pm", TIME, None),
        ("14:30 amanhã", TIME, None),
        ("amanhã às 14h", [*DAY, *TIME], ["01", "01", "2027", "14", "00"]),
        ("25/12/2026", [*DAY, *TIME], None),
    ],
)
def test_only_a_whole_date_or_time_is_read(
    text: str, kinds: list[str], wanted: list[str] | None
) -> None:
    assert entries(text, kinds, NOW) == wanted


def date_field(bench: Any, *, takes: bool = True, value: str = "") -> tuple[Any, Any]:  # noqa: F811
    pane = Pane(1, "Page")
    field = Control("textbox", "Date", (20, 40, 120, 30), value=value)
    pane.controls.append(field)
    desk = bench(pane)
    desktop, plain = desk.desktop, desk.desktop._elements
    shown = value.split("/") if value else ["", "", ""]
    at = [0]

    def elements(one: Pane, first: int) -> list[Any]:
        found = []
        for e in plain(one, first):
            x, y, width, height = e.box
            wide = width // 3
            parts = tuple((kind, (x + wide * n, y, wide, height)) for n, kind in enumerate(DAY))
            found.append(replace(e, parts=parts))
        return found

    click = desktop.click

    def on_click(x: int, y: int, *more: Any) -> None:
        at[0] = (x - pane.box[0] - 20) // 40
        click(x, y, *more)

    def on_text(text: str) -> None:
        desktop.events.append(("type", text))
        if takes:
            shown[at[0]] = text
            field.value = "/".join(shown) if all(shown) else ""

    def on_keys(keys: list[str]) -> None:
        desktop.events.append(("keys", *keys))
        shown[at[0]] = ""
        field.value = ""

    desktop._elements, desktop.click = elements, on_click
    desktop.type_text, desktop.press_keys = on_text, on_keys
    return desk, field


@pytest.mark.parametrize(
    "request_", ["Type 25/12/2026 into Date", "Set Date to 25/12/2026"]
)
def test_each_box_gets_its_part(bench: Any, request_: str) -> None:  # noqa: F811
    desk, field = date_field(bench)
    result = desk.say(request_)
    assert result.ok, result
    assert field.value == "25/12/2026"
    assert [e[1] for e in desk.desktop.events if e[0] == "type"] == ["25", "12", "2026"]


def test_a_date_that_is_there_is_not_typed_again(bench: Any) -> None:  # noqa: F811
    desk, _ = date_field(bench, value="25/12/2026")
    assert "already" in desk.say("Set Date to 25/12/2026").summary
    assert not desk.desktop.input()


def test_half_a_date_is_refused_before_any_input(bench: Any) -> None:  # noqa: F811
    desk, _ = date_field(bench)
    result = desk.say("Type 25/12 into Date")
    assert (result.ok, result.code) == (False, "needs_user")
    assert not desk.desktop.input()


def test_a_date_that_did_not_arrive_is_no_success(bench: Any) -> None:  # noqa: F811
    desk, _ = date_field(bench, takes=False)
    result = desk.say("Type 25/12/2026 into Date")
    assert (result.ok, result.code) == (False, "unverified")


def test_the_calendar_is_closed_afterwards(bench: Any) -> None:  # noqa: F811
    desk, field = date_field(bench)
    desktop, page = desk.desktop, desk.desktop.panes[0]
    page.pid = 7
    calendar = Pane(9, "", pid=7, box=(60, 400, 100, 100))
    click, keys = desktop.click, desktop.press_keys

    def opens(*args: Any) -> None:
        click(*args)
        if calendar not in desktop.panes:
            desktop.panes.append(calendar)

    def closes(pressed: list[str]) -> None:
        if pressed != ["tab"]:
            keys(pressed)
            return
        desktop.panes.remove(calendar)

    desktop.click, desktop.press_keys = opens, closes
    assert desk.say("Type 25/12/2026 into Date").ok
    assert field.value == "25/12/2026"
    assert calendar not in desktop.panes


def test_an_empty_text_clears_the_boxes(bench: Any) -> None:  # noqa: F811
    desk, field = date_field(bench, value="25/12/2026")
    result = desk.executor().run(Command("type", "Date", text=""))
    assert result.ok, result
    assert field.value == ""


def test_switching_off_a_field_is_no_click(bench: Any) -> None:  # noqa: F811
    desk, field = date_field(bench, value="25/12/2026")
    result = desk.executor().run(Command("toggle", "Date", on=False))
    assert (result.ok, result.code) == (False, "not_found")
    assert not desk.desktop.input() and field.value == "25/12/2026"
