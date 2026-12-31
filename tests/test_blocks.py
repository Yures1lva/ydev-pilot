"""What gets in the way of a step: it is named, nothing goes to the wrong place, nothing twice."""

import json
import threading
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

import pytest

from fake_desktop import Control, Desktop, Pane
from test_actions import RecordingBackend, make_actuator
from test_bridge import Running, dialog, running  # noqa: F401
from test_only_window import start  # noqa: F401
from ydev_pilot import outside
from ydev_pilot.actions.input import MissingKey
from ydev_pilot.agent.result import CommandFailed, cause_of, failure
from ydev_pilot.interfaces import Behind
from ydev_pilot.perception.windows import Window, dialog_over
from ydev_pilot.safety.killswitch import KillSwitch, PausedError, StoppedError

Call = Callable[..., dict[str, Any]]


@pytest.fixture
def call(running: Running) -> Call:  # noqa: F811
    """Do one call of ChatGPT, which has seen the Calculator already."""
    way_in = outside.Outside(running.runtime, running.session)

    def do(tool: str, **arguments: Any) -> dict[str, Any]:
        return way_in.call("ChatGPT", tool, arguments)

    assert do("look", program="Calculator")["ok"]
    return do


def cover(running: Running, title: str = "Secret plan", app: str = "Editor") -> Pane:  # noqa: F811
    """A window of another program that always stays on top of the Calculator."""
    desk = running.desk
    pane = Pane(9, title, app=app, box=(40, 30, 400, 300))

    raise_ = desk.raise_

    def below(raised: Pane) -> None:
        raise_(raised)
        if pane in desk.panes:
            desk.panes.remove(pane)
            desk.panes.insert(0, pane)

    desk.raise_ = below
    desk.panes.insert(0, pane)
    return pane


def news(running: Running, name: str) -> list[dict[str, Any]]:  # noqa: F811
    found: list[dict[str, Any]] = []
    running.runtime.bus.on(name, lambda **data: found.append(data))
    return found


def with_handles(running: Running, monkeypatch: pytest.MonkeyPatch) -> list[str]:  # noqa: F811
    """Give every control a handle, and list those that were pressed by it."""
    from dataclasses import replace

    desk, pressed = running.desk, []
    elements = Desktop._elements

    def handled(self: Desktop, pane: Pane, first: int) -> list[Any]:
        return [replace(one, ref=one.name) for one in elements(self, pane, first)]

    def invoke(element: Any) -> bool:
        pressed.append(element.name)
        control = next(c for p in desk.panes for c in p.controls if c.name == element.name)
        if control.act:
            control.act()
        return True

    monkeypatch.setattr(Desktop, "_elements", handled)
    monkeypatch.setattr(desk, "invoke", invoke, raising=False)
    return pressed


# The pause button


def test_only_the_person_ends_a_pause_of_the_button() -> None:
    stop = KillSwitch()
    stop.hold()
    for other in (stop.resume, stop.reset):
        other()
        assert stop.held and stop.paused
    with pytest.raises(PausedError):
        stop.check()
    stop.pause()
    stop.release()
    assert stop.paused and not stop.held  # the mouse still moves
    stop.resume()
    stop.check()


def test_a_stop_ends_the_wait_but_not_the_pause() -> None:
    stop = KillSwitch()
    stop.hold()
    stop.stop()
    with pytest.raises(StoppedError):
        stop.wait()
    stop.reset()
    assert stop.held


def test_a_waiting_step_goes_on_after_release() -> None:
    stop, went_on = KillSwitch(), threading.Event()
    stop.hold()
    threading.Thread(target=lambda: (stop.wait(), went_on.set()), daemon=True).start()
    assert not went_on.wait(0.15)
    stop.release()
    assert went_on.wait(3)


def test_a_pause_refuses_steps_and_allows_looks(running: Running, call: Call) -> None:  # noqa: F811
    running.session.pause()
    for tool, arguments in (
        ("click", {"target": "Seven"}),
        ("type_text", {"text": "x"}),
        ("do_steps", {"steps": [{"do": "click", "target": "Seven"}]}),
    ):
        told = call(tool, **arguments)
        assert (told["code"], told["cause"]) == ("paused", "paused_by_person"), told
    assert call("look")["ok"]
    status = call("status")
    assert (status["waiting_for"], status["can_act"]) == ("paused_by_person", False)
    assert running.desk.input() == []
    running.session.resume()
    assert call("status")["waiting_for"] == ""
    assert call("click", target="Seven")["ok"]


def test_a_pause_while_it_waits_for_a_window_wins(running: Running, call: Call) -> None:  # noqa: F811
    cover(running)
    # The pause comes in the middle of the wait, and the person goes on two hundred ms later.
    held: list[bool] = []

    def pause(active: bool, **_: Any) -> None:
        if active:
            running.runtime.stop.hold()
            held.append(True)
            threading.Timer(0.2, running.runtime.stop.release).start()

    running.runtime.bus.on("recovery", pause)
    told = call("click", target="Seven")
    assert held and not told["ok"]
    assert running.desk.presses("Seven") == 0


# The cause


def test_only_what_was_seen_gets_a_name() -> None:
    assert cause_of(RuntimeError("x")) == "unknown"
    assert cause_of(MissingKey("x")) == "keyboard_layout"
    assert cause_of(PermissionError("x")) == "system_permission"
    assert cause_of(CommandFailed("x", "unverified")) == "effect_unconfirmed"
    assert cause_of(CommandFailed("x", "not_found")) == ""
    assert failure(MissingKey("x")).fix


def test_status_tells_about_the_window_without_a_title(running: Running, call: Call) -> None:  # noqa: F811
    status = call("status")
    assert status["window"] == {
        "program": "Calculator", "open": True, "in_front": True, "dialog_open": False
    }  # fmt: skip
    assert status["waiting_for"] == "" and status["can_act"] is True
    assert "Bank" not in json.dumps(status)
    dialog(running)
    assert call("status")["window"]["dialog_open"] is True


# Keys


def test_a_key_the_layout_lacks_presses_nothing() -> None:
    backend = RecordingBackend()
    backend.lacks = lambda names: "`" if "`" in names else None
    with pytest.raises(MissingKey, match="`"):
        make_actuator(backend).press_keys(["ctrl", "`"])
    assert backend.events == []
    make_actuator(backend).press_keys(["ctrl", "p"])
    assert backend.events


def test_no_character_goes_into_the_window_that_took_the_keyboard() -> None:
    backend = RecordingBackend()
    actuator = make_actuator(backend)
    asked: list[int] = []

    def guard() -> None:
        asked.append(1)
        if len(asked) > 3:
            raise CommandFailed("lost", "needs_user", cause="focus_changed")

    with actuator.guarding(guard), pytest.raises(CommandFailed):
        actuator.type_text("npm run deploy\n")
    whole = RecordingBackend()
    make_actuator(whole).type_text("npm")
    assert backend.events == whole.events  # three letters, and no line that runs
    sent = len(backend.events)
    actuator.type_text("a")  # the guard ends with its block
    assert len(backend.events) > sent


def guarded(running: Running) -> None:  # noqa: F811
    """Give the drawn desktop the guard of the real hands: one check before each character."""
    desk, checks, write = running.desk, [], running.desk.type_text

    @contextmanager
    def guarding(check: Callable[[], None]) -> Any:
        checks.append(check)
        try:
            yield
        finally:
            checks.pop()

    def type_text(text: str) -> None:
        for sign in text:
            for check in checks:
                check()
            running.runtime.stop.check()
            write(sign)
            on_letter = getattr(desk, "on_letter", None)
            if on_letter:
                on_letter()

    desk.guarding, desk.type_text = guarding, type_text


def test_losing_the_keyboard_ends_the_typing_and_nothing_is_typed_twice(
    running: Running, call: Call  # noqa: F811
) -> None:
    import time

    desk = running.desk
    guarded(running)
    calculator, bank = desk.pane(1), desk.pane(2)

    def steal() -> None:
        if len(calculator.typed) == 3:
            desk.raise_(bank)
            time.sleep(1)

    desk.on_letter = steal
    told = call("type_text", text="1234567", enter=True)
    assert (told["cause"], told["state"]) == ("focus_changed", "uncertain"), told
    assert calculator.typed == "123" and bank.typed == "" and bank.keys == []
    assert ("keys", "enter") not in desk.events
    assert "Bank" not in json.dumps(told)

    again = call("type_text", text="1234567", enter=True)
    assert again["cause"] == "effect_unconfirmed" and calculator.typed == "123", again


# A covered control


def test_it_waits_for_the_window_on_top_to_go(running: Running, call: Call) -> None:  # noqa: F811
    desk, pane, seen = running.desk, cover(running), news(running, "recovery")
    running.runtime.bus.on(
        "recovery", lambda active, **_: active and desk.panes.remove(pane)
    )
    told = call("click", target="Seven")
    assert told["ok"], told
    assert desk.pane(1).typed == "7"
    assert [one["active"] for one in seen] == [True, False]
    assert "Secret" not in json.dumps(seen)


def test_a_window_that_stays_on_top_never_gets_the_click(running: Running, call: Call) -> None:  # noqa: F811
    desk, pane = running.desk, cover(running)
    pane.button("Seven")  # the same name, at almost the same place
    told = call("click", target="Seven")
    assert (told["cause"], told["state"]) == ("window_covered", "not_done"), told
    assert desk.input() == [] and desk.ring is None
    assert "Secret" not in json.dumps(told)


def test_a_covered_button_is_pressed_by_its_handle(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    pressed = with_handles(running, monkeypatch)
    cover(running)
    told = call("click", target="Seven")
    assert told["ok"], told
    assert pressed == ["Seven"] and running.desk.pane(1).typed == "7"
    assert running.desk.input() == [], "the mouse stayed away"


@pytest.mark.parametrize(
    ("name", "app"), [("Send", "Editor"), ("Seven", "SecurityAgent")], ids=["risky", "system"]
)
def test_a_handle_never_does_what_a_person_has_to_see(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch, name: str, app: str  # noqa: F811
) -> None:
    pressed = with_handles(running, monkeypatch)
    if name != "Seven":
        running.desk.pane(1).button(name)
    cover(running, app=app)
    told = call("click", target=name)
    assert not told["ok"] and pressed == [] and running.desk.input() == [], told


class Watcher:
    """The overlay of the person. It keeps what the miniature was given."""

    miniature = True

    def __init__(self) -> None:
        self.shown: list[Behind | None] = []

    def show_behind(self, behind: Behind | None) -> None:
        self.shown.append(behind)

    def __getattr__(self, name: str) -> Any:
        if name in {"bar", "step_aside", "press"}:
            raise AttributeError(name)
        return lambda *_, **__: None


def watch(running: Running) -> Watcher:  # noqa: F811
    running.runtime.overlay = Watcher()
    return running.runtime.overlay


def test_a_miniature_shows_a_covered_button_until_it_is_pressed(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    with_handles(running, monkeypatch)
    watcher = watch(running)
    assert call("click", target="Seven")["ok"] and watcher.shown == [], "nothing covers it"

    cover(running)
    assert call("click", target="Seven")["ok"]
    waits, done = watcher.shown
    assert (waits.pressed, done.pressed) == (False, True)
    assert done.app == "Calculator" and "Secret" not in repr(done)
    x, y, width, height = running.desk.pane(1).box
    left, top, wide, high = done.spot
    box = (x + left * width, y + top * height, wide * width, high * height)
    assert box == pytest.approx(done.box)
    # One dot for 8 points: too few to read normal text.
    assert done.image.size == (round(width / 8), round(height / 8))


def test_a_miniature_goes_away_when_the_wait_ends(running: Running, call: Call) -> None:  # noqa: F811
    watcher = watch(running)
    cover(running)
    assert call("click", target="Seven")["cause"] == "window_covered"
    assert [one is None for one in watcher.shown] == [False, True]
    assert not watcher.shown[0].pressed


def test_a_press_without_an_effect_is_not_shown_as_done(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    with_handles(running, monkeypatch)
    monkeypatch.setattr(running.desk, "invoke", lambda element: True, raising=False)
    watcher = watch(running)
    cover(running)
    assert not call("click", target="Seven")["ok"]
    assert watcher.shown[-1] is None
    assert not any(one.pressed for one in watcher.shown if one is not None)


def test_a_miniature_can_be_off_and_never_ends_a_step(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    with_handles(running, monkeypatch)
    watcher = watch(running)
    cover(running)
    watcher.miniature = False
    assert call("click", target="Seven")["ok"] and watcher.shown == []

    def broken(behind: Behind | None) -> None:
        raise RuntimeError("no screen")

    watcher.miniature, watcher.show_behind = True, broken
    assert call("click", target="Seven")["ok"]
    assert running.desk.pane(1).typed == "77"


def test_a_layer_that_lets_clicks_through_covers_nothing(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    desk, pane, seen = running.desk, cover(running), news(running, "recovery")
    asked: list[tuple[int, int]] = []

    def hit(place: tuple[int, int]) -> int:
        asked.append(place)
        return 1  # the Calculator, below the layer

    monkeypatch.setattr(desk, "hit", hit, raising=False)
    # The drawn desktop gives a click to the window on top, so the layer takes itself away there.
    click = desk.click
    monkeypatch.setattr(desk, "click", lambda *a, **k: (desk.panes.remove(pane), click(*a, **k)))
    told = call("click", target="Seven")
    assert told["ok"] and desk.pane(1).typed == "7", told
    assert asked and seen == []


@pytest.mark.parametrize("answer", [9, 0, 4711, None], ids=["cover", "nothing", "menu", "broken"])
def test_the_system_can_never_make_a_covered_click_go_out(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch, answer: int | None  # noqa: F811
) -> None:
    def hit(place: tuple[int, int]) -> int:
        if answer is None:
            raise OSError("no window server")
        return answer

    cover(running)
    monkeypatch.setattr(running.desk, "hit", hit, raising=False)
    assert call("click", target="Seven")["cause"] == "window_covered"
    assert running.desk.input() == []


@pytest.mark.parametrize("own", [False, True], ids=["other", "bar"])
def test_a_place_waits_for_what_lies_on_it(running: Running, call: Call, own: bool) -> None:  # noqa: F811
    desk, pane, seen = running.desk, cover(running), news(running, "recovery")
    pane.own = own
    running.runtime.bus.on("recovery", lambda active, **_: active and desk.panes.remove(pane))
    look = call("look")
    seven = next(one for one in desk.pane(1).controls if one.name == "Seven").box
    width, height = desk.pane(1).box[2:]
    x = round((seven[0] + seven[2] / 2) * look["width"] / width)
    y = round((seven[1] + seven[3] / 2) * look["height"] / height)
    told = call("click", x=x, y=y)
    assert told["ok"] and desk.pane(1).typed == "7", told
    assert [one["active"] for one in seen] == [True, False]


def test_a_place_under_another_window_is_not_clicked(running: Running, call: Call) -> None:  # noqa: F811
    cover(running)
    told = call("click", x=40, y=50)
    assert told["cause"] == "window_covered" and running.desk.input() == [], told


# A message


def chat(running: Running, value: str = "") -> tuple[Pane, Control, list[str]]:  # noqa: F811
    """The window becomes a messenger with Ana open, Bob in the list, and a field."""
    pane, sent = running.desk.pane(1), []
    pane.app, pane.title, pane.controls = "WhatsApp", "WhatsApp", []
    pane.controls += [
        Control("listitem", "Ana", (10, 40, 80, 30)),
        Control("listitem", "Bob", (10, 80, 80, 30)),
        Control("text", "Ana", (110, 10, 150, 20)),
    ]
    field = Control("textbox", "Message", (110, 200, 150, 30), value=value)
    pane.controls.append(field)
    pane.focused = field

    def key(keys: tuple[str, ...]) -> None:
        if keys == ("enter",) and field.value:
            sent.append(field.value)
            field.value = ""

    pane.on_key = key
    return pane, field, sent


@pytest.fixture
def messenger(running: Running) -> tuple[Pane, Control, list[str], Call]:  # noqa: F811
    way_in = outside.Outside(running.runtime, running.session)

    def do(tool: str, **arguments: Any) -> dict[str, Any]:
        return way_in.call("ChatGPT", tool, arguments)

    pane, field, sent = chat(running)
    assert do("look", program="WhatsApp")["ok"]
    return pane, field, sent, do


def test_a_message_goes_to_the_person_who_is_open(messenger: Any) -> None:
    _, _, sent, call = messenger  # noqa: F811
    told = call("type_text", text="Hello", target="Message", enter=True, expect="Ana")
    assert told["ok"], told
    assert sent == ["Hello"]


def test_a_name_in_the_list_is_not_the_open_conversation(messenger: Any) -> None:
    _, field, sent, call = messenger  # noqa: F811
    told = call("type_text", text="Hello", target="Message", enter=True, expect="Bob")
    assert (told["cause"], told["state"]) == ("target_changed", "not_done"), told
    assert sent == [] and field.value == ""


def test_a_draft_of_the_person_stays_alone(messenger: Any) -> None:
    _, field, sent, call = messenger  # noqa: F811
    field.value = "I am not done wri"
    told = call("type_text", text="Hello", target="Message", enter=True)
    assert (told["cause"], told["state"]) == ("draft_present", "not_done"), told
    assert sent == [] and field.value == "I am not done wri"
    assert "not done wri" not in json.dumps(told)


def test_a_conversation_that_changes_before_enter_gets_nothing(
    running: Running, messenger: Any  # noqa: F811
) -> None:
    pane, field, sent, call = messenger  # noqa: F811
    write = running.desk.type_text

    def then_switch(text: str) -> None:
        write(text)

        def switch() -> None:
            pane.controls[2].name = "Bob"
            field.value = "a draft for Bob"

        # The text is seen in the field first, then the person opens another conversation.
        switches.append(switch)

    switches: list[Callable[[], None]] = []
    running.desk.type_text = then_switch
    running.runtime.bus.on(
        "action",
        lambda action="", status="", **_: action == "press_keys" and status == "planned"
        and switches and switches.pop()(),
    )
    told = call("type_text", text="Hello", target="Message", enter=True, expect="Ana")
    assert not told["ok"] and told["state"] == "partial", told
    assert not switches, "the conversation did change"
    assert sent == [] and field.value == "a draft for Bob"


def test_a_message_in_doubt_is_looked_for_and_then_asked_about(
    running: Running, messenger: Any  # noqa: F811
) -> None:
    pane, field, sent, call = messenger  # noqa: F811
    pane.on_key = None  # Enter shows no effect, so nobody can tell whether it was sent
    real = running.desk.press_keys

    def broken(keys: list[str]) -> None:
        real(keys)
        raise OSError("the event got lost")

    running.desk.press_keys = broken
    message = {"text": "Hello", "target": "Message", "enter": True}
    assert call("type_text", **message)["state"] == "uncertain"
    typed = running.desk.events.count(("type", "Hello"))

    first = call("type_text", **message)
    assert first["code"] == "uncertain" and "Look" in first["fix"], first
    assert call("look")["ok"]
    cards = len(running.asked)
    running.answer = lambda prompt: "again" not in prompt
    second = call("type_text", **message)
    assert second["code"] == "declined" and len(running.asked) == cards + 1
    assert "Hello" not in running.asked[-1]
    assert running.desk.events.count(("type", "Hello")) == typed

    # A yes of the person lets it go once more. Another message was never in doubt.
    running.desk.press_keys, field.value = real, ""
    running.answer = lambda prompt: True
    pane.on_key = lambda keys: (sent.append(field.value), setattr(field, "value", ""))
    assert call("type_text", **message)["ok"]
    assert sent == ["Hello"]


def test_the_second_file_does_not_send_the_first_again(running: Running, call: Call) -> None:  # noqa: F811
    pane, attached = running.desk.pane(1), []
    chip = Control("text", "No file", (20, 100, 100, 30))

    def attach(number: int) -> Callable[[], None]:
        return lambda: (attached.append(number), setattr(chip, "name", f"{number} attached"))

    pane.button("Attach one", attach(1))
    pane.controls.append(chip)
    steps = [{"do": "click", "target": "Attach one"}, {"do": "click", "target": "Attach two"}]
    told = call("do_steps", steps=steps)
    assert not told["ok"] and (told["done"], told["failed_step"]) == (1, 2), told
    assert told["state"] == "not_done" and attached == [1]
    # The answer tells where to go on, so the first one is not in the next list.
    pane.controls.append(Control("button", "Attach two", (20, 150, 120, 36), attach(2)))
    assert call("do_steps", steps=steps[told["done"] :])["ok"]
    assert attached == [1, 2]


# Dialogs


def test_an_unseen_dialog_gets_no_key(running: Running, call: Call) -> None:  # noqa: F811
    pane = dialog(running)
    told = call("press_keys", keys=["enter"])
    assert (told["cause"], told["state"]) == ("dialog_open", "not_done"), told
    assert pane.keys == [] and running.desk.pane(1).keys == []


def test_a_dialog_is_followed_and_left_again(running: Running, call: Call) -> None:  # noqa: F811
    dialog(running)
    seen = call("look")
    assert (seen["title"], seen["dialog_of"]) == ("Open file", "Calculator")
    assert call("click", target="Import")["ok"]
    back = call("look")
    assert back["title"] == "Calculator" and "dialog_of" not in back
    assert call("click", target="Seven")["ok"] and running.desk.pane(1).typed == "7"


def test_a_cancelled_dialog_leaves_nothing_behind(running: Running, call: Call) -> None:  # noqa: F811
    pane = dialog(running)
    call("look")
    running.desk.panes.remove(pane)  # the person closed it
    running.desk.active = running.desk.pane(1)
    told = call("click", target="Import")
    assert not told["ok"] and running.desk.input() == [], told
    assert call("look")["title"] == "Calculator"


class Listed:
    def __init__(self, *windows: Window) -> None:
        self.listed = list(windows)

    def windows(self) -> list[Window]:
        return self.listed


def test_what_is_a_dialog() -> None:
    main = Window(1, "Doc", "Editor", 5, (0, 0, 800, 600))
    small = Window(2, "Open", "Editor", 5, (200, 100, 400, 300))
    beside = Window(3, "Other", "Editor", 5, (900, 100, 400, 300))
    foreign = Window(4, "Note", "Notes", 6, (200, 100, 400, 300))
    assert dialog_over(main, Listed(small, main)) == small
    for others in ((beside, main), (foreign, main), (main, small)):
        assert dialog_over(main, Listed(*others)) is None
    told = Listed(small, main)
    told.is_dialog = lambda window: False
    assert dialog_over(main, told) is None, "the system knows better than the place"


# Reading


def test_reading_does_not_mind_a_moving_mouse(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    from ydev_pilot import api

    modes: list[str] = []
    watch = api._watch_takeover

    def noted(runtime: Any, mode: str) -> Any:
        modes.append(mode)
        return watch(runtime, mode)

    monkeypatch.setattr(api, "_watch_takeover", noted)
    call("look")
    call("click", target="Seven")
    assert modes == ["show", "do"]


# Each of these holds alone, also when another check would have caught the same mistake


def test_a_covered_risky_button_waits_for_the_person_also_in_auto_mode(
    running: Running, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    running.runtime.config["auto"] = True
    way_in = outside.Outside(running.runtime, running.session)
    assert way_in.call("ChatGPT", "look", {"program": "Calculator"})["ok"]
    pressed = with_handles(running, monkeypatch)
    running.desk.pane(1).button("Send")
    cover(running)
    told = way_in.call("ChatGPT", "click", {"target": "Send"})
    assert told["cause"] == "window_covered" and pressed == [], told


@pytest.mark.parametrize("name", ["Seven", "Send"])
def test_no_ring_points_at_the_window_on_top(running: Running, call: Call, name: str) -> None:  # noqa: F811
    desk, rings = running.desk, []
    show = desk.show_point
    desk.show_point = lambda point, label="": (rings.append(label), show(point, label))
    running.runtime.overlay = desk
    if name == "Send":
        desk.pane(1).button(name)
    assert call("click", target=name)["code"] in {"done", "unverified"}
    assert rings, "it does show the place of a control that can be seen"
    rings.clear()
    cover(running)
    call("look")
    assert call("click", target=name)["cause"] == "window_covered"
    assert rings == []


def test_a_name_in_a_list_above_the_field_does_not_count(messenger: Any) -> None:
    pane, field, sent, call = messenger
    pane.controls[1].box = (110, 80, 150, 30)  # a narrow window has it all in one column
    told = call("type_text", text="Hello", target="Message", enter=True, expect="Bob")
    assert told["cause"] == "target_changed" and sent == [] and field.value == "", told


def test_enter_is_kept_back_when_the_text_is_gone_also_without_a_name(
    running: Running, messenger: Any  # noqa: F811
) -> None:
    _, field, sent, call = messenger

    def switch(action: str = "", status: str = "", **_: Any) -> None:
        if (action, status) == ("press_keys", "planned"):
            field.value = "a draft for Bob"

    running.runtime.bus.on("action", switch)
    told = call("type_text", text="Hello", target="Message", enter=True)
    assert (told["cause"], told["state"]) == ("target_changed", "partial"), told
    assert sent == [] and field.value == "a draft for Bob"


@pytest.mark.parametrize("went_out", [True, False])
def test_a_click_that_went_out_is_not_done_again_by_handle(
    running: Running, call: Call, monkeypatch: pytest.MonkeyPatch, went_out: bool  # noqa: F811
) -> None:
    from ydev_pilot.agent.executor import Executor

    pressed, effect = with_handles(running, monkeypatch), Executor._effect
    failed: list[int] = []

    def broken(self: Executor, scene: Any, act: Any, *args: Any, **options: Any) -> Any:
        if failed:
            return effect(self, scene, act, *args, **options)
        failed.append(1)
        if went_out:
            effect(self, scene, act, *args, **options)
        raise OSError("the picture could not be taken")

    monkeypatch.setattr(Executor, "_effect", broken)
    told = call("click", target="Seven")
    assert running.desk.pane(1).typed == "7", "once, whichever way"
    assert pressed == ([] if went_out else ["Seven"])
    assert told["ok"] is not went_out and (told["ok"] or told["state"] == "uncertain"), told


@pytest.mark.parametrize("widget", [False, True])
def test_the_own_bar_changes_neither_focus_nor_mouse_nor_result(
    running: Running,  # noqa: F811
    call: Call,
    widget: bool,
) -> None:
    desk = running.desk
    if widget:
        bar = Pane(9, "ydev-pilot", app="ydev-pilot", box=(900, 700, 60, 40), own=True)
        desk.panes.insert(0, bar)
    front = desk.active
    for _ in range(10):
        assert call("click", target="Seven")["ok"]
    assert desk.pane(1).typed == "7" * 10
    assert desk.active is front
    from ydev_pilot import diagnostics

    clicks = [one for one in diagnostics.read() if one["tool"] == "click"]
    assert len(clicks) == 10
    assert not any(one["front_changed"] or one["cause"] for one in clicks)
