"""What went wrong in the real WhatsApp, drawn again: lines, names, previews, files and menus."""

import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from fake_desktop import Clock, Control, Pane
from test_a11y_ax import FakeElement, make_source
from test_blocks import messenger  # noqa: F401
from test_bridge import Running, running  # noqa: F401
from test_only_window import start  # noqa: F401
from ydev_pilot.perception import only_window
from ydev_pilot.perception.windows import Window

# Text


def test_a_new_line_never_sends(running: Running, messenger: Any) -> None:  # noqa: F811
    pane, field, sent, call = messenger

    def key(keys: tuple[str, ...]) -> None:
        if keys == ("shift", "enter"):
            field.value += "\n"
        elif keys == ("enter",) and field.value:
            sent.append(field.value)
            field.value = ""

    pane.on_key = key
    told = call("type_text", text="One:\ntwo\r\nthree", target="Message", expect="Ana")
    assert told["ok"], told
    assert sent == [] and field.value == "One:\ntwo\nthree"
    # Nothing is sent, so there is nothing to ask either.
    assert not any("send" in prompt.lower() for prompt in running.asked)
    field.value = ""
    assert call("type_text", text="One:\ntwo", target="Message", enter=True, expect="Ana")["ok"]
    assert sent == ["One:\ntwo"]


def test_other_programs_get_a_plain_enter(running: Running) -> None:  # noqa: F811
    from ydev_pilot.safety.policy import SafetyPolicy

    policy = SafetyPolicy()
    assert policy.enter_sends(Window(1, "Ana", "WhatsApp"))
    assert not policy.enter_sends(Window(1, "Letter", "TextEdit"))
    assert not policy.enter_sends(None)


# Names


@pytest.mark.parametrize("name", ["Voice message", "Message of voice", "Mensagem de voz"])
def test_a_control_that_is_gone_is_not_replaced_by_another(messenger: Any, name: str) -> None:  # noqa: F811
    pane, _, _, call = messenger
    pane.controls.append(Control("button", "Mensagem", (110, 60, 80, 30)))
    told = call("click", target=name)
    assert not told["ok"] and told["code"] == "not_found", told
    assert "Message" in told["reason"]


@pytest.mark.parametrize("name", ["Message", "Mesage", "message field", "Message at the bottom"])
def test_the_same_control_said_a_little_differently_is_found(messenger: Any, name: str) -> None:  # noqa: F811
    assert messenger[3]("click", target=name)["ok"]


def test_a_reaction_is_found_by_its_emoji(messenger: Any) -> None:  # noqa: F811
    pane, _, _, call = messenger
    pressed: list[str] = []
    pane.controls += [
        Control("button", name, (110 + 40 * i, 60, 30, 30), lambda name=name: pressed.append(name))
        for i, name in enumerate(("\U0001f44d", "\u2764\ufe0f", "\U0001f602"))
    ]
    call("click", target="\u2764")
    assert pressed == ["\u2764\ufe0f"]
    told = call("click", target="\U0001f64f")
    assert told["code"] == "not_found" and len(pressed) == 1, told


@pytest.mark.parametrize("name", ["\u2764\ufe0f", "???"])
def test_a_conversation_called_only_signs_is_checked_too(messenger: Any, name: str) -> None:  # noqa: F811
    pane, field, sent, call = messenger
    told = call("type_text", text="Hello", target="Message", enter=True, expect=name)
    assert told["cause"] == "target_changed" and sent == [] and field.value == "", told
    pane.controls[2].name = name
    assert call("type_text", text="Hello", target="Message", enter=True, expect=name)["ok"]
    assert sent == ["Hello"]


# Forwarding: the list of people tells no names, so only the person can say who is marked


def forward(running: Running, messenger: Any, *more: Control) -> tuple[Any, list[str]]:  # noqa: F811
    """The list "Send to" as WhatsApp gives it: buttons and fields, and no people."""
    pane, _, _, call = messenger
    sent: list[str] = []
    pane.box, pane.title = (50, 40, 500, 400), "Sem Título"
    search = Control("textbox", "Pesquisar", (10, 50, 460, 30), value="Ana")
    pane.controls = [
        Control("button", "Cancelar", (10, 10, 30, 28)),
        search,
        Control("textbox", "", (10, 300, 460, 30), value=""),
        Control("button", "\u200eEncaminhar", (370, 345, 95, 40), lambda: sent.append("click")),
        *more,
    ]
    pane.focused = search
    pane.on_key = lambda keys: sent.append("key")
    # In the auto mode nothing else asks.
    running.runtime.config["auto"] = True
    running.asked.clear()
    return call, sent


def test_forwarding_asks_who_is_marked_also_in_the_auto_mode(
    running: Running, messenger: Any  # noqa: F811
) -> None:
    call, sent = forward(running, messenger)
    running.answer = lambda prompt: False
    told = call("click", target="Encaminhar", expect="Ana")
    assert told["code"] == "declined" and sent == [], told
    assert len(running.asked) == 1
    assert running.asked[0].startswith('Forward to "Ana" in WhatsApp? This goes to everyone')
    running.answer = lambda prompt: True
    call("click", target="Encaminhar", expect="Ana")
    assert sent == ["click"] and len(running.asked) == 2


def test_forwarding_without_a_name_does_nothing(running: Running, messenger: Any) -> None:  # noqa: F811
    call, sent = forward(running, messenger)
    assert call("look")["ok"]
    for tool, step in (
        ("click", {"target": "Encaminhar"}),
        ("click", {"x": 417, "y": 365}),
        ("press_keys", {"keys": ["enter"]}),
        ("press_keys", {"keys": ["return"]}),
    ):
        told = call(tool, **step)
        assert (told.get("cause"), told.get("state")) == ("target_changed", "not_done"), told
    assert sent == [] and running.asked == []


def test_enter_in_the_list_asks_too(running: Running, messenger: Any) -> None:  # noqa: F811
    call, sent = forward(running, messenger)
    running.answer = lambda prompt: False
    assert call("press_keys", keys=["enter"], expect="Ana")["code"] == "declined"
    assert sent == [] and running.asked[0].startswith('Forward to "Ana" in ')


@pytest.mark.parametrize("role", ["checkbox", "listitem", "switch"])
def test_somebody_else_who_is_marked_stops_it(running: Running, messenger: Any, role: str) -> None:  # noqa: F811
    people = [
        Control(role, name, (10, 100 + 40 * row, 460, 36), checked=True)
        for row, name in enumerate(("Ana", "Bob"))
    ]
    call, sent = forward(running, messenger, *people)
    told = call("click", target="Encaminhar", expect="Ana")
    assert told["cause"] == "target_changed" and sent == [] and running.asked == [], told
    people[1].checked = False
    call("click", target="Encaminhar", expect="Ana")
    # A name that can be read is no proof: another one may be scrolled out of sight.
    assert sent == ["click"] and len(running.asked) == 1


@pytest.mark.parametrize("where", ["menu", "message", "selection"])
def test_what_only_opens_the_list_does_not_ask(
    running: Running, messenger: Any, where: str  # noqa: F811
) -> None:
    pane, _, _, call = messenger
    running.runtime.config["auto"] = True
    pressed: list[str] = []
    if where == "selection":
        # The search field above the conversations stands in another column.
        pane.controls[-1] = Control("textbox", "Pesquisar", (10, 5, 80, 24), value="")
    role, top = {"menu": ("menuitem", 210), "message": ("button", 60)}.get(where, ("button", 200))
    if where == "menu":
        # Even below a field an entry of a menu only opens the list.
        pane.controls[-1].box = (110, 40, 150, 30)
    pane.controls.append(
        Control(role, "Encaminhar", (110, top, 90, 24), lambda: pressed.append(where))
    )
    running.asked.clear()
    call("click", target="Encaminhar")
    assert pressed == [where] and running.asked == []


def test_forward_is_known_in_the_languages_of_the_program() -> None:
    from ydev_pilot.safety.policy import SafetyPolicy, forwards

    for name in ("Forward", "Weiterleiten", "Transférer", "İlet", "Inoltra", "転送", "转发"):
        assert forwards(name), name
    assert not forwards("Forward", "menuitem") and not forwards("Forwarded")
    policy = SafetyPolicy()
    assert policy.chats(Window(1, "Ana", "WhatsApp"))
    assert not policy.chats(Window(1, "Inbox", "Mail"))


# The preview of a file: its recipient stands beside Send, not above the field


def preview(messenger: Any, *, listed: bool = False) -> tuple[Any, list[str]]:  # noqa: F811
    pane, _, _, call = messenger
    sent: list[str] = []
    pane.box = (50, 40, 500, 400)
    pane.controls = [
        Control("button", "Cancel", (10, 10, 60, 24)),
        Control("textbox", "Caption", (160, 240, 200, 24), value=""),
        Control("button", "Ana", (10, 300, 86, 32)),
        Control("button", "Send", (400, 298, 36, 36), lambda: sent.append("file")),
    ]
    if listed:
        pane.controls += [
            Control("button", name, (10, 300 - 40 * row, 86, 32))
            for row, name in enumerate(("Bob", "Eve"), 1)
        ]
    return call, sent


def test_the_recipient_of_a_preview_is_known(messenger: Any) -> None:  # noqa: F811
    call, sent = preview(messenger)
    wrong = call("click", target="Send", expect="Bob")
    assert wrong["cause"] == "target_changed" and sent == []
    told = call("type_text", text="Look", target="Caption", expect="Ana")
    assert told["ok"], told
    told = call("click", target="Send", expect="Ana")
    assert told["ok"] or told["code"] == "unverified", told
    assert sent == ["file"]


def test_the_last_entry_of_a_list_is_no_recipient(messenger: Any) -> None:  # noqa: F811
    call, sent = preview(messenger, listed=True)
    assert call("click", target="Send", expect="Ana")["cause"] == "target_changed"
    assert sent == []


def test_a_voice_message_goes_to_who_is_open_and_not_to_a_name_in_the_list(messenger: Any) -> None:  # noqa: F811
    call, sent = preview(messenger, listed=True)
    pane = messenger[0]
    pane.controls = [one for one in pane.controls if one.role != "textbox"]
    pane.controls.append(Control("button", "Zoe", (200, 10, 120, 30)))
    for listed in ("Bob", "Ana"):
        told = call("click", target="Send", expect=listed)
        assert told["cause"] == "target_changed" and sent == [], told
    call("click", target="Send", expect="Zoe")
    assert sent == ["file"]


# A file


class Panel:
    """The window of macOS for a file, with a field for a path that opens late."""

    def __init__(self, desk: Any, pane: Pane, done: Any) -> None:
        self.desk, self.pane, self.done = desk, pane, done
        self.text: str | None = None
        self.chosen = ""
        self.takes = True
        self.loses = False
        self.opened = 0
        pane.on_key = self.key
        self.type = desk.type_text
        desk.type_text = self.write

    def key(self, keys: tuple[str, ...]) -> None:
        if keys == ("cmd", "shift", "g"):
            self.opened += 1
            self.text = "~"
        elif keys == ("enter",) and self.text is not None:
            self.chosen, self.text = self.text, None

    def write(self, text: str) -> None:
        if self.text is None:
            self.type(text)
        else:
            self.text += text[5:] if self.loses else text

    def shown(self) -> bool:
        return self.pane in self.desk.panes

    def path_box(self) -> bool:
        return self.text is not None

    def path(self) -> str | None:
        return self.text

    def clear_path(self) -> None:
        self.text = ""

    def ready(self) -> bool:
        return bool(self.chosen) and self.takes

    def confirm(self) -> None:
        self.desk.panes.remove(self.pane)
        self.desk.active = self.desk.pane(1)
        self.done(self.chosen)


@pytest.fixture
def attach(running: Running, messenger: Any, tmp_path: Path) -> Any:  # noqa: F811
    """A button that brings up the window for a file. After it, the preview is there."""
    pane, _, _, call = messenger
    desk, made, got = running.desk, [], []
    file = tmp_path / "plano são.pdf"
    file.write_text("x")

    def done(path: str) -> None:
        got.append(path)
        preview(messenger)

    def ask() -> None:
        window = Pane(7, "Open", app="WhatsApp", box=(60, 50, 300, 200), pid=1)
        window.controls = [Control("button", "Cancel", (10, 10, 60, 24))]
        desk.panes.insert(0, window)
        desk.active = window
        made.append(Panel(desk, window, done))

    pane.controls.append(Control("button", "Attach", (110, 60, 80, 30), ask))
    desk.file_panel = lambda window: (
        made[-1] if made and window.id == 7 and made[-1].shown() else None
    )
    return SimpleNamespace(call=call, file=file, got=got, made=made, ask=ask, desk=desk)


def test_a_file_goes_out_in_one_list(attach: Any) -> None:
    told = attach.call(
        "do_steps",
        steps=[
            {"do": "click", "target": "Attach"},
            {"do": "choose_file", "path": str(attach.file)},
            {"do": "type_text", "target": "Caption", "text": "The plan", "expect": "Ana"},
        ],
    )
    assert told["ok"], told
    assert attach.got == [str(attach.file)] and attach.made[0].opened == 1
    assert "Ana" in [control["name"] for control in told["controls"]]


def test_a_path_that_loses_letters_opens_nothing(attach: Any, monkeypatch: Any) -> None:
    attach.ask()
    attach.made[0].loses = True
    monkeypatch.setattr("ydev_pilot.agent.executor._PANEL_S", 0.2)
    told = attach.call("choose_file", path=str(attach.file))
    assert not told["ok"] and told["state"] == "uncertain", told
    assert attach.got == [] and attach.made[0].chosen == ""
    # The field is open already: the shortcut would open it once more afterwards.
    attach.made[0].loses = False
    assert attach.call("look")["ok"]
    assert attach.call("choose_file", path=str(attach.file))["ok"]
    assert attach.made[0].opened == 1 and attach.got == [str(attach.file)]


def test_a_kind_of_file_that_is_refused_is_told(attach: Any, monkeypatch: Any) -> None:
    attach.ask()
    attach.made[0].takes = False
    monkeypatch.setattr("ydev_pilot.agent.executor._PANEL_S", 0.2)
    told = attach.call("choose_file", path=str(attach.file))
    assert not told["ok"] and "does not offer" in told["error"] and attach.got == []


def test_without_a_window_for_a_file_nothing_is_typed(attach: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr("ydev_pilot.outside._PANEL_S", 0.2)
    before = list(attach.desk.events)
    assert attach.call("choose_file", path=str(attach.file))["code"] == "not_found"
    attach.ask()
    for wrong in ("plan.pdf", "/no/such/file.pdf", str(attach.file.parent)):
        assert attach.call("choose_file", path=wrong)["code"] == "not_found"
    typed = [event for event in attach.desk.events[len(before) :] if event[0] in {"type", "keys"}]
    assert typed == [] and attach.got == [] and attach.made[0].opened == 0


def test_both_names_of_enter_are_one_key(messenger: Any) -> None:  # noqa: F811
    pane, field, _, call = messenger
    field.value, pane.on_key = "Hello", None
    first = call("press_keys", keys=["enter"])
    if first["ok"]:
        pytest.skip("the drawn desktop shows every key")
    assert call("press_keys", keys=["return"])["code"] == "uncertain"


def test_the_bar_is_told_that_it_is_the_work_of_another(running: Running, messenger: Any) -> None:  # noqa: F811
    assert messenger[3]("look")["ok"]
    end = time.monotonic() + 3
    while time.monotonic() < end and not any(one.type == "input_text" for one in running.seen):
        time.sleep(0.01)
    asked = [event.data for event in running.seen if event.type == "input_text"]
    assert asked and all(data["quiet"] for data in asked)


# What the picture and the list of names hold


def test_the_picture_has_the_menu_of_the_program_and_no_other_window() -> None:
    from PIL import Image

    from ydev_pilot.interfaces import Shot

    colors = {1: "white", 2: "red", 3: "blue", 4: "green"}
    main = Window(1, "Chat", "WhatsApp", 50, (100, 100, 200, 100), True)
    menu = Window(2, "", "WhatsApp", 50, (150, 120, 20, 20))
    other = Window(3, "Secret", "Editor", 60, (200, 120, 20, 20))
    second = Window(4, "Second chat", "WhatsApp", 50, (250, 120, 20, 20))
    source = SimpleNamespace(
        windows=lambda: [other, menu, second, main], is_popover=lambda one: one.id != 4
    )

    def take(window: Window) -> Shot:
        size = (window.box[2] * 2, window.box[3] * 2)
        origin = (window.box[0] * 2, window.box[1] * 2)
        return Shot(Image.new("RGB", size, colors[window.id]), 1, origin, 2.0)

    chosen = only_window.ChosenWindow(source, main)  # type: ignore[arg-type]
    shot = only_window.WindowScreen(chosen, take).capture()
    seen = {shot.image.getpixel((x, 60)) for x in range(400)}
    assert seen == {(255, 255, 255), (255, 0, 0)}
    assert shot.image.getpixel((110, 60)) == (255, 0, 0)


def test_the_buttons_of_the_window_for_a_file_come_before_its_rows(monkeypatch: Any) -> None:
    rows = [FakeElement(AXRole="AXTextField") for _ in range(300)]
    window = FakeElement(
        AXIdentifier="open-panel",
        AXChildren=[
            FakeElement(AXRole="AXBrowser", AXChildren=rows),
            FakeElement(AXRole="AXButton", AXTitle="Open"),
        ],
    )
    source = make_source(monkeypatch, window)
    assert "Open" in [element.name for element in source.snapshot().elements]
    window.attributes["AXIdentifier"] = "main"
    assert "Open" not in [element.name for element in source.snapshot().elements]


def test_look_waits_for_what_follows_a_window_that_closed(
    running: Running, messenger: Any, monkeypatch: Any  # noqa: F811
) -> None:
    pane, _, _, call = messenger
    desk = running.desk
    menu = Pane(7, "Menu", app="WhatsApp", box=(60, 50, 300, 200), pid=1)

    def close() -> None:
        desk.panes.remove(menu)
        desk.active = pane
        late = Pane(8, "Open a file", app="WhatsApp", box=(60, 50, 300, 200), pid=1)
        clock.after(0.7, lambda: desk.add(late))

    clock = Clock(monkeypatch)
    menu.button("File", close)
    desk.add(menu)
    assert call("look")["title"] == "Menu"
    told = call("click", target="File")
    assert told["ok"], told
    assert call("look")["title"] == "Open a file"
    assert "Open a file" not in json.dumps(told)
