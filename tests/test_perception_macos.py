"""macOS window reading must not take keyboard focus from the target app."""

import os
import sys

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

import Quartz

import ydev_pilot.perception.macos as macos


def test_window_order_is_used_without_querying_keyboard_focus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def keyboard_focus() -> object:
        raise AssertionError("querying keyboard focus deactivates the target app")

    entries = [
        {
            "kCGWindowNumber": pid,
            "kCGWindowLayer": 0,
            "kCGWindowOwnerPID": pid,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 100, "Height": 100},
            "kCGWindowOwnerName": name,
        }
        for pid, name in ((10, "Front"), (20, "Behind"))
    ]
    monkeypatch.setattr(macos.ax, "AXUIElementCreateSystemWide", keyboard_focus)
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *args: entries)

    found = macos.MacWindows().read()

    assert [window.focused for window, _ in found] == [True, False]


def test_zero_size_windows_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    def entry(number: int, pid: int, width: float, height: float) -> dict[str, object]:
        return {
            "kCGWindowNumber": number,
            "kCGWindowLayer": 0,
            "kCGWindowOwnerPID": pid,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": width, "Height": height},
            "kCGWindowOwnerName": f"App {pid}",
        }

    entries = [
        entry(1, 10, 0, 100),
        entry(2, 10, 100, 0),
        entry(3, 10, -5, 100),
        entry(4, 20, 800, 600),
        entry(5, 20, 0, 0),
        entry(6, 30, 400, 300),
    ]
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *args: entries)

    found = macos.MacWindows().read()

    assert [(window.id, window.focused) for window, _ in found] == [(4, True), (6, False)]
    assert all(window.box[2] > 0 and window.box[3] > 0 for window, _ in found)


@pytest.mark.parametrize(("size", "front"), [((183, 88), 2), ((260, 170), 1)])
def test_a_floating_button_is_not_in_front_but_an_alert_is(
    monkeypatch: pytest.MonkeyPatch, size: tuple[int, int], front: int
) -> None:
    entries = [
        {
            "kCGWindowNumber": number,
            "kCGWindowLayer": 0,
            "kCGWindowOwnerPID": 10,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": wide, "Height": high},
            "kCGWindowOwnerName": "Editor",
        }
        for number, (wide, high) in enumerate((size, (1470, 833)), 1)
    ]
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *args: entries)

    source = macos.MacWindows()

    assert [window.id for window, _ in source.read() if window.focused] == [front]
    assert source.target().id == front


def test_it_never_raises_its_own_window(monkeypatch: pytest.MonkeyPatch) -> None:
    def raised(*args: object) -> None:
        raise AssertionError("macOS ends the program for this")

    monkeypatch.setattr(macos.ax, "AXUIElementCreateApplication", raised)

    assert not macos.MacWindows().activate(macos.Window(1, pid=os.getpid()))


def test_a_tip_is_in_front_with_its_program(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [
        {
            "kCGWindowNumber": number,
            "kCGWindowLayer": layer,
            "kCGWindowOwnerPID": 10,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": wide, "Height": high},
            "kCGWindowOwnerName": "Editor",
        }
        for number, layer, wide, high in ((1, 3, 176, 78), (2, 0, 1470, 833))
    ]
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *args: entries)
    monkeypatch.setattr(macos.ax, "AXUIElementSetAttributeValue", lambda *args: 0)
    monkeypatch.setattr(macos.MacWindows, "_element", lambda self, window: (None, None))
    monkeypatch.setattr(macos, "NSRunningApplication", _NoApp)

    source = macos.MacWindows()

    assert source.activate(source.windows()[0])


def test_only_the_menus_of_the_program_are_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [
        {
            "kCGWindowNumber": number,
            "kCGWindowLayer": layer,
            "kCGWindowOwnerPID": pid,
            "kCGWindowAlpha": alpha,
            "kCGWindowBounds": {"X": 5, "Y": 6, "Width": 70, "Height": 80},
            "kCGWindowOwnerName": "Safari",
        }
        for number, layer, pid, alpha in (
            (1, 101, 10, 1), (2, 101, 10, 1), (3, 101, 20, 1), (4, 101, 10, 0), (5, 0, 10, 1),
        )
    ]  # fmt: skip
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *args: entries)

    source = macos.MacWindows()
    found = source.menus(macos.Window(5, app="Safari", pid=10))

    assert [(menu.id, menu.pid, menu.box) for menu in found] == [
        (1, 10, (5, 6, 70, 80)), (2, 10, (5, 6, 70, 80)),
    ]  # fmt: skip
    # A menu is still no window to work in.
    assert [window.id for window, _ in source.read()] == [5]


class _NoApp:
    @staticmethod
    def runningApplicationWithProcessIdentifier_(pid: int) -> None:
        return None

    @staticmethod
    def runningApplicationsWithBundleIdentifier_(bundle: str) -> list[object]:
        return []


@pytest.mark.parametrize(
    ("facts", "asks"),
    [
        ({"AXSubrole": "AXDialog"}, True),
        ({"AXIdentifier": "open-panel"}, True),
        ({"AXModal": True}, True),
        ({"AXRole": "AXWindow", "AXSubrole": "AXStandardWindow"}, False),
    ],
)
def test_a_dialog_is_told_from_a_second_window(
    monkeypatch: pytest.MonkeyPatch, facts: dict[str, object], asks: bool
) -> None:
    window = {"number": 3, **facts}
    monkeypatch.setattr(macos.ax, "AXUIElementCreateApplication", lambda pid: {
        "AXFocusedWindow": window
    })  # fmt: skip
    monkeypatch.setattr(macos.ax, "AXUIElementSetMessagingTimeout", lambda *args: 0)
    monkeypatch.setattr(macos, "attribute", lambda element, name: element.get(name))
    monkeypatch.setattr(macos, "window_id", lambda element: element["number"])

    source = macos.MacWindows()
    assert source.is_dialog(macos.Window(3, pid=7)) is asks
    assert not source.is_dialog(macos.Window(4, pid=7)), "another window has the keyboard"


@pytest.mark.parametrize(
    ("facts", "keeps"),
    [
        ({"AXFrontmost": True, "AXFocusedWindow": {"number": 3}}, True),
        ({"AXFrontmost": True, "AXFocusedWindow": {"number": 4}}, False),
        ({"AXFrontmost": False, "AXFocusedWindow": {"number": 3}}, False),
        ({"AXFrontmost": True, "AXFocusedWindow": {"number": 3, "AXSheets": ["one"]}}, False),
        ({}, False),
    ],
)
def test_the_system_tells_which_window_gets_the_keys(
    monkeypatch: pytest.MonkeyPatch, facts: dict[str, object], keeps: bool
) -> None:
    monkeypatch.setattr(macos.ax, "AXUIElementCreateApplication", lambda pid: facts)
    monkeypatch.setattr(macos.ax, "AXUIElementSetMessagingTimeout", lambda *args: 0)
    monkeypatch.setattr(macos, "attribute", lambda element, name: element.get(name))
    monkeypatch.setattr(macos, "window_id", lambda element: element["number"])
    assert macos.MacWindows().has_keyboard(macos.Window(3, pid=7)) is keeps


def test_the_system_is_asked_in_its_own_direction(monkeypatch: pytest.MonkeyPatch) -> None:
    class Window:
        @staticmethod
        def windowNumberAtPoint_belowWindowWithWindowNumber_(point: object, below: int) -> int:
            asked.append((point, below))
            return 42

    asked: list[object] = []
    screen = Quartz.CGRectMake(0, 0, 1470, 956)
    monkeypatch.setattr(macos, "NSWindow", Window)
    monkeypatch.setattr(Quartz, "CGDisplayBounds", lambda display: screen)

    assert macos.MacWindows().hit((100, 50)) == 42
    # From the bottom, in the middle of the pixel. A screen above the first one is higher still.
    assert macos.MacWindows().hit((10, -200)) == 42
    assert asked == [((100.5, 905.5), 0), ((10.5, 1155.5), 0)]


@pytest.mark.parametrize("told", [True, False])
def test_the_window_for_a_file_is_known_in_every_program(
    monkeypatch: pytest.MonkeyPatch, told: bool
) -> None:
    """WhatsApp gives no list of its dialogs. They only are among its children there."""
    from ydev_pilot.perception import file_panel

    def hang(window: dict[str, object], sheet: dict[str, object]) -> None:
        window["AXChildren"] = [{"number": 0, "AXRole": "AXGroup"}, sheet]
        if told:
            window["AXSheets"] = [sheet]

    pressed: list[object] = []
    button = {"number": 0, "AXIdentifier": "OKButton", "AXEnabled": True}
    field = {"number": 0, "AXIdentifier": "PathTextField", "AXValue": "/a"}
    group = {"number": 0, "AXRole": "AXSplitGroup", "AXChildren": [button]}
    panel: dict[str, object] = {"number": 3, "AXRole": "AXSheet", "AXIdentifier": "open-panel"}
    main: dict[str, object] = {"number": 2, "AXRole": "AXWindow"}
    path: dict[str, object] = {"number": 4, "AXRole": "AXSheet", "AXIdentifier": "GoToWindow"}
    path["AXChildren"] = [field]
    hang(main, panel)
    panel["AXChildren"] = [group]
    program = {"AXWindows": [main], "AXFocusedWindow": panel, "AXFrontmost": True}
    monkeypatch.setattr(macos.ax, "AXUIElementCreateApplication", lambda pid: program)
    monkeypatch.setattr(macos.ax, "AXUIElementSetMessagingTimeout", lambda *args: 0)
    monkeypatch.setattr(macos.ax, "AXUIElementPerformAction", lambda one, _: pressed.append(one))
    for module in (macos, file_panel):
        monkeypatch.setattr(module, "attribute", lambda element, name: element.get(name))
    monkeypatch.setattr(macos, "window_id", lambda element: element["number"])

    source = macos.MacWindows()
    found = source.file_panel(macos.Window(3, pid=7))
    assert found is not None and found.shown() and found.ready() and not found.path_box()
    assert source.file_panel(macos.Window(2, pid=7)) is None
    assert not source.is_popover(macos.Window(3, pid=7))
    assert source.is_popover(macos.Window(9, pid=7))
    found.confirm()
    assert pressed == [button]

    panel["AXChildren"] = [group, path]
    program |= {"AXFocusedWindow": path, "AXFocusedUIElement": field}
    monkeypatch.setattr(macos.ax, "AXUIElementCreateApplication", lambda pid: program)
    inner = source.file_panel(macos.Window(4, pid=7))
    assert not source.is_popover(macos.Window(4, pid=7))
    assert inner is not None and inner.path_box() and inner.path() == "/a"
    program["AXFrontmost"] = False
    assert inner.path() is None

    program |= {"AXFocusedWindow": main}
    main["AXChildren"], main["AXSheets"] = [], []
    assert source.file_panel(macos.Window(3, pid=7)) is None


@pytest.mark.parametrize(
    ("active", "policy", "awake"),
    [(True, 0, True), (False, 0, False), (None, 0, True), (False, 1, True)],
)
def test_the_first_window_can_belong_to_a_program_that_sleeps(
    monkeypatch: pytest.MonkeyPatch, active: bool | None, policy: int, awake: bool
) -> None:
    class Running:
        @staticmethod
        def runningApplicationWithProcessIdentifier_(pid: int) -> object:
            return type("App", (), {"activationPolicy": lambda self: policy})()

    monkeypatch.setattr(macos, "NSRunningApplication", Running)
    monkeypatch.setattr(macos.ax, "AXUIElementCreateApplication", lambda pid: pid)
    monkeypatch.setattr(macos.ax, "AXUIElementSetMessagingTimeout", lambda *args: 0)
    monkeypatch.setattr(macos, "attribute", lambda element, name: active)
    assert macos.MacWindows().awake(macos.Window(3, pid=7)) is awake
    assert macos.MacWindows().awake(macos.Window(3, pid=os.getpid()))


@pytest.mark.parametrize(
    ("title", "size", "main"),
    [("", (139, 148), 2), ("Timer", (139, 148), 1), ("", (260, 160), 1)],
)
def test_the_calendar_of_a_date_field_is_not_the_window_in_use(
    monkeypatch: pytest.MonkeyPatch, title: str, size: tuple[int, int], main: int
) -> None:
    entries = [
        {
            "kCGWindowNumber": number,
            "kCGWindowLayer": 0,
            "kCGWindowOwnerPID": 10,
            "kCGWindowBounds": {"X": 0, "Y": 0, "Width": wide, "Height": high},
            "kCGWindowOwnerName": "Safari",
            "kCGWindowName": name,
        }
        for number, name, (wide, high) in ((1, title, size), (2, "Page", (736, 833)))
    ]
    monkeypatch.setattr(Quartz, "CGWindowListCopyWindowInfo", lambda *args: entries)
    assert next(w.id for w, _ in macos.MacWindows().read() if w.focused) == main
