from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from ydev_pilot.a11y import ax
from ydev_pilot.perception.windows import Window


class FakeValueRef:
    def __init__(self, value: tuple[float, float]) -> None:
        self.value = value


class FakeElement:
    def __init__(self, **attributes: Any) -> None:
        self.attributes: dict[str, Any] = {
            "AXRole": "AXCustom",
            "AXEnabled": True,
            "AXFocused": False,
            "AXPosition": FakeValueRef((0, 0)),
            "AXSize": FakeValueRef((100, 100)),
            "AXVisible": True,
            "AXHidden": False,
        }
        self.attributes.update(attributes)


WINDOW = Window(9, " Main\n Window ", "Editor", 123, (0, 0, 800, 600), focused=True)


class FakeWindows:
    def target(self) -> Window | None:
        return WINDOW


def make_source(
    monkeypatch: pytest.MonkeyPatch,
    window: FakeElement,
    *,
    trusted: bool = True,
    clock: Any = None,
) -> ax.AxSource:
    other = FakeElement(AXWindowNumber=8, AXChildren=[FakeElement(AXRole="AXButton")])
    window.attributes["AXWindowNumber"] = 9
    ax_application = FakeElement(AXWindows=[other, window], AXFocusedWindow=other)

    def copy_attribute(element: FakeElement, name: str, output: None) -> tuple[int, Any]:
        assert output is None
        if name not in element.attributes:
            return 1, None
        return 0, element.attributes[name]

    def create_application(pid: int) -> FakeElement:
        assert pid == 123
        return ax_application

    def get_value(value: FakeValueRef, value_type: str, output: None) -> tuple[bool, tuple]:
        assert value_type in {"point", "size"}
        assert output is None
        return True, value.value

    services = SimpleNamespace(
        AXIsProcessTrusted=lambda: trusted,
        AXUIElementCopyAttributeValue=copy_attribute,
        AXUIElementCreateApplication=create_application,
        AXValueGetValue=get_value,
        kAXValueTypeCGPoint="point",
        kAXValueTypeCGSize="size",
    )
    monkeypatch.setattr(ax, "_load_ax", lambda: services)
    monkeypatch.setattr(ax, "_window_id", lambda element: element.attributes["AXWindowNumber"])
    return ax.AxSource(FakeWindows(), clock=clock)


def test_ax_snapshot_maps_filters_and_reads_values(monkeypatch: pytest.MonkeyPatch) -> None:
    button = FakeElement(
        AXRole="AXButton",
        AXTitle="  Run\n now ",
        AXPosition=FakeValueRef((20, 40)),
        AXSize=FakeValueRef((80, 30)),
    )
    field = FakeElement(AXRole="AXTextField", AXTitle="Query", AXValue="hello")
    checkbox = FakeElement(AXRole="AXCheckBox", AXTitle="Enabled", AXValue=1)
    switch = FakeElement(AXRole="AXCheckBox", AXSubrole="AXSwitch", AXValue=0)
    link = FakeElement(AXRole="AXLink", AXTitle="", AXDescription=" Open\n site ")
    focused_custom = FakeElement(AXTitle="Custom", AXEnabled=False, AXFocused=True)
    stateful = [
        FakeElement(AXRole="AXButton", AXTitle="Sync now", AXEnabled=False),
        FakeElement(AXRole="AXButton", AXTitle="Archive 35", AXHidden=True),
        FakeElement(AXRole="AXButton", AXTitle="Old tab", AXVisible=False),
        FakeElement(AXRole="AXButton", AXSize=FakeValueRef((0, 20))),
    ]
    window = FakeElement(
        AXRole="AXWindow",
        AXTitle=" Main\n Window ",
        AXChildren=[button, field, checkbox, switch, link, focused_custom, *stateful],
    )

    snapshot = make_source(monkeypatch, window).snapshot()

    assert snapshot.app == "Editor"
    assert snapshot.window == "Main Window"
    assert snapshot.source == "ax"
    assert snapshot.note == ""
    assert [element.id for element in snapshot.elements] == list(range(9))
    assert [element.role for element in snapshot.elements] == [
        "button",
        "textbox",
        "checkbox",
        "switch",
        "link",
        "other",
        "button",
        "button",
        "button",
    ]
    assert snapshot.elements[0].name == "Run now"
    assert snapshot.elements[0].box == (20, 40, 80, 30)
    assert snapshot.elements[1].value == "hello"
    assert snapshot.elements[2].checked is True
    assert snapshot.elements[3].checked is False
    assert snapshot.elements[4].name == "Open site"
    assert snapshot.elements[5].focused is True
    assert snapshot.elements[6].name == "Sync now"
    assert snapshot.elements[6].enabled is False
    assert snapshot.elements[7].name == "Archive 35"
    assert snapshot.elements[7].visible is False
    assert snapshot.elements[8].name == "Old tab"
    assert snapshot.elements[8].visible is False


def test_ax_snapshot_reports_missing_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = make_source(monkeypatch, FakeElement(), trusted=False).snapshot()

    assert snapshot.source == "none"
    assert snapshot.elements == ()
    assert "System Settings > Privacy & Security > Accessibility" in snapshot.note


def test_ax_names_controls_from_every_readable_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    label = FakeElement(AXValue="From title element")
    controls = [
        FakeElement(AXRole="AXButton", AXTitle="From title"),
        FakeElement(AXRole="AXButton", AXTitleUIElement=label),
        FakeElement(AXRole="AXButton", AXDescription="From description"),
        FakeElement(AXRole="AXButton", AXHelp="From help"),
        FakeElement(AXRole="AXTextField", AXPlaceholderValue="From placeholder"),
        FakeElement(AXRole="AXButton", AXSubrole="AXCloseButton"),
    ]
    window = FakeElement(
        AXRole="AXWindow", AXSize=FakeValueRef((800, 600)), AXChildren=controls
    )

    snapshot = make_source(monkeypatch, window).snapshot()

    assert [element.name for element in snapshot.elements] == [
        "From title",
        "From title element",
        "From description",
        "From help",
        "From placeholder",
        "close button",
    ]


def test_ax_snapshot_enforces_depth_first_node_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = FakeElement(AXRole="AXButton", AXTitle="First")
    second = FakeElement(AXRole="AXButton", AXTitle="Second")
    group = FakeElement(AXRole="AXGroup", AXChildren=[first])
    window = FakeElement(AXRole="AXWindow", AXChildren=[group, second])

    snapshot = make_source(monkeypatch, window).snapshot(max_elements=3)

    assert [element.name for element in snapshot.elements] == ["First"]
    assert "3-node budget" in snapshot.note


def test_ax_keeps_a_control_outside_its_scroll_area_as_hidden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    visible = FakeElement(
        AXRole="AXButton",
        AXTitle="Archive 1",
        AXPosition=FakeValueRef((110, 110)),
        AXSize=FakeValueRef((80, 30)),
    )
    hidden = FakeElement(
        AXRole="AXButton",
        AXTitle="Archive 35",
        AXPosition=FakeValueRef((110, 300)),
        AXSize=FakeValueRef((80, 30)),
    )
    viewport = FakeElement(
        AXPosition=FakeValueRef((100, 100)),
        AXSize=FakeValueRef((200, 100)),
        AXChildren=[visible, hidden],
    )
    window = FakeElement(
        AXRole="AXWindow", AXSize=FakeValueRef((800, 600)), AXChildren=[viewport]
    )

    snapshot = make_source(monkeypatch, window).snapshot()

    assert [(element.name, element.visible) for element in snapshot.elements] == [
        ("Archive 1", True),
        ("Archive 35", False),
    ]


def test_ax_uses_a_sibling_scrollbar_as_the_content_viewport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    visible = FakeElement(
        AXRole="AXButton",
        AXTitle="Archive 1",
        AXPosition=FakeValueRef((50, 110)),
        AXSize=FakeValueRef((80, 30)),
    )
    hidden = FakeElement(
        AXRole="AXButton",
        AXTitle="Archive 35",
        AXPosition=FakeValueRef((50, 300)),
        AXSize=FakeValueRef((80, 30)),
    )
    scrollbar = FakeElement(
        AXRole="AXScrollBar",
        AXPosition=FakeValueRef((200, 100)),
        AXSize=FakeValueRef((15, 100)),
    )
    page = FakeElement(
        AXSize=FakeValueRef((800, 600)), AXChildren=[visible, hidden, scrollbar]
    )
    window = FakeElement(
        AXRole="AXWindow", AXSize=FakeValueRef((800, 600)), AXChildren=[page]
    )

    snapshot = make_source(monkeypatch, window).snapshot()

    assert [(element.name, element.visible) for element in snapshot.elements] == [
        ("Archive 1", True),
        ("Archive 35", False),
    ]


def test_ax_snapshot_stops_at_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    window = FakeElement(AXRole="AXWindow", AXChildren=[FakeElement(AXRole="AXButton")])
    times = iter([0.0, 0.0, 2.0])
    source = make_source(monkeypatch, window, clock=lambda: next(times))

    snapshot = source.snapshot(timeout_s=1.0)

    assert snapshot.elements == ()
    assert snapshot.note == "snapshot timed out"


def test_ax_marks_only_ax_close_button_subrole_as_closing_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controls = [
        FakeElement(AXRole="AXButton", AXSubrole="AXCloseButton"),
        FakeElement(AXRole="AXButton", AXTitle="Close", AXSubrole="AXCloseButton"),
        FakeElement(AXRole="AXButton", AXTitle="Minimize", AXSubrole="AXMinimizeButton"),
        FakeElement(AXRole="AXButton", AXTitle="Close"),
    ]
    window = FakeElement(
        AXRole="AXWindow", AXSize=FakeValueRef((800, 600)), AXChildren=controls
    )

    snapshot = make_source(monkeypatch, window).snapshot()

    assert [(e.name, e.closes_window) for e in snapshot.elements] == [
        ("close button", True),
        ("Close", True),
        ("Minimize", False),
        ("Close", False),
    ]


def test_ax_reports_selected_for_tabs_list_rows_and_tree_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controls = [
        FakeElement(AXRole="AXTab", AXTitle="General", AXSelected=True),
        FakeElement(AXRole="AXTab", AXTitle="Network", AXSelected=False),
        FakeElement(AXRole="AXTab", AXTitle="About"),
        FakeElement(AXRole="AXRadioButton", AXSubrole="AXTabButton", AXTitle="View", AXValue=1),
        FakeElement(AXRole="AXRadioButton", AXSubrole="AXTabButton", AXTitle="Search", AXValue=0),
        FakeElement(AXRole="AXTab", AXTitle="Labels", AXValue="Labels"),
        FakeElement(AXRole="AXTab", AXTitle="Privacy", AXSelected=False, AXValue=1),
        FakeElement(AXRole="AXRow", AXTitle="Report.txt", AXSelected=True),
        FakeElement(AXRole="AXListItem", AXTitle="Photo.png", AXSelected=False),
        FakeElement(AXRole="AXRow", AXTitle="Notes.md", AXValue=1),
        FakeElement(AXRole="AXOutlineRow", AXTitle="src", AXSelected=True),
        FakeElement(AXRole="AXOutlineRow", AXTitle="tests", AXSelected=False),
        FakeElement(AXRole="AXOutlineRow", AXTitle="docs", AXValue=1),
        FakeElement(AXRole="AXButton", AXTitle="Apply", AXSelected=True),
    ]
    window = FakeElement(AXRole="AXWindow", AXSize=FakeValueRef((800, 600)), AXChildren=controls)

    snapshot = make_source(monkeypatch, window).snapshot()

    assert [(e.role, e.name, e.selected, e.checked) for e in snapshot.elements] == [
        ("tab", "General", True, None),
        ("tab", "Network", False, None),
        ("tab", "About", None, None),
        ("tab", "View", True, None),
        ("tab", "Search", False, None),
        ("tab", "Labels", None, None),
        ("tab", "Privacy", False, None),
        ("listitem", "Report.txt", True, None),
        ("listitem", "Photo.png", False, None),
        ("listitem", "Notes.md", None, None),
        ("treeitem", "src", True, None),
        ("treeitem", "tests", False, None),
        ("treeitem", "docs", None, None),
        ("button", "Apply", None, None),
    ]


def test_ax_keeps_checked_unchanged_and_selected_none_for_toggle_roles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    controls = [
        FakeElement(AXRole="AXCheckBox", AXTitle="Dark mode", AXValue=1),
        FakeElement(AXRole="AXCheckBox", AXTitle="Compact", AXValue=0),
        FakeElement(AXRole="AXCheckBox", AXTitle="Mixed", AXValue=2),
        FakeElement(AXRole="AXRadioButton", AXTitle="Blue", AXValue=1, AXSelected=True),
        FakeElement(AXRole="AXRadioButton", AXTitle="Green", AXValue=0),
        FakeElement(AXRole="AXCheckBox", AXSubrole="AXSwitch", AXTitle="Alerts", AXValue=1),
        FakeElement(AXRole="AXCheckBox", AXSubrole="AXSwitch", AXTitle="Sound", AXValue=0),
    ]
    window = FakeElement(AXRole="AXWindow", AXSize=FakeValueRef((800, 600)), AXChildren=controls)

    snapshot = make_source(monkeypatch, window).snapshot()

    assert [(e.role, e.name, e.checked, e.selected) for e in snapshot.elements] == [
        ("checkbox", "Dark mode", True, None),
        ("checkbox", "Compact", False, None),
        ("checkbox", "Mixed", None, None),
        ("radio", "Blue", True, None),
        ("radio", "Green", False, None),
        ("switch", "Alerts", True, None),
        ("switch", "Sound", False, None),
    ]


def test_an_open_menu_is_read_before_a_long_page(monkeypatch: pytest.MonkeyPatch) -> None:
    """Safari hangs the list of a choice behind the page, and lets it reach out of the window."""
    links = [FakeElement(AXRole="AXLink", AXTitle=f"Link {number}") for number in range(300)]
    entries = [
        FakeElement(
            AXRole="AXMenuItem", AXTitle=f"Land {number}",
            AXPosition=FakeValueRef((20, 500 + 20 * number)), AXSize=FakeValueRef((80, 20)),
        )
        for number in range(250)
    ]  # fmt: skip
    menu = FakeElement(
        AXRole="AXMenu", AXChildren=entries,
        AXPosition=FakeValueRef((20, 500)), AXSize=FakeValueRef((80, 5000)),
    )  # fmt: skip
    window = FakeElement(
        AXSize=FakeValueRef((800, 600)), AXChildren=[FakeElement(AXChildren=links), menu]
    )
    source = make_source(monkeypatch, window)
    assert not any(e.role == "menuitem" for e in source.snapshot().elements)

    source._windows.menus = lambda _: [Window(5, "", "Editor", 123, (20, 500, 80, 200))]
    found = source.snapshot().elements
    lands = [e for e in found if e.role == "menuitem"]
    assert len(lands) == 250 and any(e.role == "link" for e in found)
    # Down to 700 the menu is on the screen, although the window ends at 600.
    assert [e.name for e in lands if e.visible] == [f"Land {number}" for number in range(10)]


@pytest.mark.parametrize(
    "native",
    [
        {"AXRole": "AXRadioButton", "AXSubrole": "AXTabButton"},
        {"AXRole": "AXRow", "AXSubrole": "AXOutlineRow"},
    ],
)
def test_a_tab_or_a_row_that_does_not_say_whether_it_is_enabled_can_be_chosen(
    monkeypatch: pytest.MonkeyPatch, native: dict[str, str]
) -> None:
    tabs = [
        FakeElement(AXTitle="One", **native),
        FakeElement(AXTitle="Two", **native),
    ]
    tabs[0].attributes["AXEnabled"] = None
    tabs[1].attributes["AXEnabled"] = False
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow", AXChildren=tabs))
    found = {element.name: element.enabled for element in source.snapshot().elements}
    assert found == {"One": True, "Two": False}


@pytest.mark.parametrize(
    ("numbers", "signs", "titles", "when", "value"),
    [
        ((7.0, 5.0, 1990.0), "//", ("dia", "mês", "ano"), "1990-05-07 03:00:00", "07/05/1990"),
        ((0.0, 0.0, 0.0), "//", ("dia", "mês", "ano"), "2026-12-31 03:00:00", ""),
        ((9.0, 5.0), ":", ("hora", "minutos"), "1970-01-01 09:05:00", "09:05"),
        ((0.0, 0.0), ":", ("hora", "minutos"), "1970-01-01 15:30:00", ""),
        ((0.0, 0.0), ":", ("hora", "minutos"), "1970-01-01 00:00:00", "00:00"),
        ((1.0, 2.0), ":", ("semana", "ano"), "2026-01-01 00:00:00", None),
    ],
)
def test_a_date_field_is_one_field_with_parts(
    monkeypatch: pytest.MonkeyPatch,
    numbers: tuple[float, ...],
    signs: str,
    titles: tuple[str, ...],
    when: str,
    value: str | None,
) -> None:
    boxes = []
    for number, title in enumerate(titles):
        boxes.append(FakeElement(AXRole="AXIncrementor", AXTitle=title, AXValue=numbers[number]))
        if number < len(signs):
            boxes.append(FakeElement(AXRole="AXStaticText", AXValue=signs[number]))
    group = FakeElement(AXRole="AXGroup", AXChildren=boxes)
    field = FakeElement(
        AXRole="AXDateTimeArea", AXTitle="Date", AXValue=when, AXChildren=[group]
    )
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow", AXChildren=[field]))
    (found,) = [e for e in source.snapshot().elements if e.name == "Date"]
    assert (found.role, found.value) == ("textbox", value)
    assert len(found.parts) == (0 if value is None else len(titles))


def test_a_file_among_icons_is_an_entry_and_a_picture_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    icons = [
        FakeElement(AXRole="AXImage", AXTitle="List.txt", AXFilename="List.txt", AXSelected=True),
        FakeElement(AXRole="AXImage", AXTitle="Logo"),
    ]
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow", AXChildren=icons))
    found = [(e.role, e.name, e.selected) for e in source.snapshot().elements]
    assert found == [("listitem", "List.txt", True)]


@pytest.mark.parametrize(
    ("edited", "expected"), [(False, ("listitem", "List.txt")), (True, ("textbox", ""))]
)
def test_a_file_name_is_a_field_only_while_it_changes(
    monkeypatch: pytest.MonkeyPatch, edited: bool, expected: tuple[str, str]
) -> None:
    name = FakeElement(
        AXRole="AXTextField", AXValue="List.txt", AXFilename="List.txt", AXFocused=edited
    )
    source = make_source(monkeypatch, FakeElement(AXRole="AXWindow", AXChildren=[name]))
    (found,) = [e for e in source.snapshot().elements if e.role != "other"]
    assert (found.role, found.name) == expected
