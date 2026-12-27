"""With approve_all nothing reaches the computer without a yes, whichever way it is asked for."""

import asyncio
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.types import ElicitResult

from fake_desktop import Clock, Control, Desktop, Pane
from test_actions import RecordingBackend
from ydev_pilot import api
from ydev_pilot.actions.input import PynputActuator
from ydev_pilot.agent.commands import Command
from ydev_pilot.agent.executor import Executor
from ydev_pilot.agent.result import CommandFailed
from ydev_pilot.config import _DEFAULTS, load_config
from ydev_pilot.mcp_server import create_server
from ydev_pilot.perception.windows import Window
from ydev_pilot.safety.consent import Consent
from ydev_pilot.safety.policy import SafetyPolicy

_EFFECTS = {
    "move", "click", "drag", "type_text", "press_keys", "scroll", "activate", "close", "minimize",
    "invoke", "set_text", "set_value",
}  # fmt: skip


class Watched(Desktop):
    """A desktop that notes every way it is touched, the pointer included."""

    def __init__(self, *panes: Pane, **options: Any) -> None:
        super().__init__(*panes, **options)
        self.touched: list[str] = []

    def __getattribute__(self, name: str) -> Any:
        found = super().__getattribute__(name)
        if name not in _EFFECTS:
            return found

        def noted(*args: Any, **kwargs: Any) -> Any:
            self.touched.append(name)
            return found(*args, **kwargs)

        return noted

    # Direct accessibility actions, which never touch the mouse.

    def invoke(self, element: Any) -> bool:
        return True

    def set_text(self, element: Any, text: str, *, replace: bool) -> bool:
        return True

    def set_value(self, element: Any, value: float) -> bool:
        return True


class Person:
    """Answers questions, and checks that nothing happens while one is open or after a no."""

    def __init__(self, desk: Watched, answer: Callable[[str], bool]) -> None:
        self.desk, self.answer = desk, answer
        self.asked: list[str] = []
        self.before: list[int] = []

    def __call__(self, prompt: str) -> bool:
        self.asked.append(prompt)
        self.before.append(len(self.desk.touched))
        return self.answer(prompt)


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    launched: list[str] = []
    monkeypatch.setitem(Executor.__init__.__kwdefaults__, "launch", launched.append)
    yield launched


def make(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **config: Any) -> Watched:
    Clock(monkeypatch)
    letter = Pane(1, "Letter", app="Editor")
    for name in ("OK", "Send"):
        letter.button(name, lambda name=name: setattr(letter, "typed", f"{name} pressed"))
    letter.button("Wifi", role="checkbox").checked = False
    letter.controls.append(Control("textbox", "Subject", (20, 100, 200, 30), value=""))
    letter.controls.append(Control("textbox", "Search", (20, 150, 200, 30), value=""))
    letter.controls.append(Control("slider", "Volume", (20, 200, 200, 30), value="10"))
    letter.on_key = lambda keys: setattr(letter, "typed", letter.typed + "+".join(keys))
    notes = Pane(2, "Notes", app="Notes", box=(600, 40, 150, 200))
    desk = Watched(letter, notes)
    settings = {"approve_all": True, "action_log": str(tmp_path / "log.jsonl"), **config}
    api.use_runtime(
        api.Runtime(
            settings, screen=desk, actuator=desk, grounder=desk, elements=desk, windows=desk
        )
    )
    return desk


COMMANDS = [
    Command("click", "OK"),
    Command("click", "Send"),
    Command("double_click", "OK"),
    Command("right_click", "OK"),
    Command("toggle", "Wifi", on=True),
    Command("set", "Subject", text="hello"),
    Command("set", "Volume", text="20"),
    Command("type", "Subject", text="hello"),
    Command("type", text="hello"),
    Command("type", "Notes", text="hello"),
    Command("search", text="cats"),
    Command("press", keys=("enter",)),
    Command("press", keys=("right",), amount=5),
    Command("scroll", direction="down", amount=5),
    Command("scroll", to="bottom"),
    Command("scroll", to="Nowhere"),
    Command("scroll", "Subject", direction="up"),
    Command("drag", "OK", to="Send"),
    Command("open", "Calculator"),
    Command("open", "Notes"),
    Command("goto", "https://example.com"),
    Command("goto", "back"),
    Command("goto", "forward"),
    Command("switch", "Notes"),
    Command("close", "Notes"),
    Command("minimize"),
]


@pytest.mark.parametrize("a11y", ["off", "always", "turbo"])
@pytest.mark.parametrize("command", COMMANDS, ids=str)
def test_a_no_leaves_the_computer_untouched(
    command: Command, a11y: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[str]
) -> None:
    desk = make(tmp_path, monkeypatch, a11y_actions=a11y)
    person = Person(desk, lambda prompt: False)

    with api._with_task_confirmer(person):
        result = api._executor().run(command)

    assert len(person.asked) == 1
    assert (result.ok, result.code) == (False, "declined")
    assert (desk.touched, opened) == ([], [])


@pytest.mark.parametrize("a11y", ["off", "always", "turbo"])
@pytest.mark.parametrize("command", COMMANDS, ids=str)
def test_a_yes_comes_before_the_first_touch_and_the_questions_end(
    command: Command, a11y: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[str]
) -> None:
    desk = make(tmp_path, monkeypatch, a11y_actions=a11y)
    person = Person(desk, lambda prompt: True)

    with api._with_task_confirmer(person):
        result = api._executor().run(command)

    assert 1 <= len(person.asked) <= 3, person.asked
    assert person.before[0] == 0
    assert desk.touched or opened, result
    assert "Blocked" not in result.error


@pytest.mark.parametrize("command", COMMANDS, ids=str)
def test_the_lock_holds_when_nobody_asks(
    command: Command, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[str]
) -> None:
    """What if a later change forgets the question? Then the action is refused, not sent."""
    desk = make(tmp_path, monkeypatch)
    monkeypatch.setattr(Executor, "_permit", lambda *args, **kwargs: None)

    with api._with_task_confirmer(lambda prompt: False):
        result = api._executor().run(command)

    assert not result.ok
    assert (desk.touched, opened) == ([], [])


def test_nobody_to_ask_means_no(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[str]
) -> None:
    desk = make(tmp_path, monkeypatch)

    for result in (
        api.click(target="OK"),
        api.click(x=30, y=60),
        api.type_text("hi", enter=True),
        api.press_keys(["a"]),
        api.scroll("down"),
        api.open("Calculator"),
        api.run_task("Click OK"),
    ):
        assert (result["ok"], result["code"]) == (False, "needs_user")
        assert "ydev-pilot up" in result["fix"]
    assert (desk.touched, opened) == ([], [])


@pytest.mark.parametrize("override", [{"allow_risky": True}, {"yolo": True}])
def test_no_override_skips_the_question(
    override: dict[str, bool], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = make(tmp_path, monkeypatch, **override)
    person = Person(desk, lambda prompt: False)

    with api._with_task_confirmer(person), api._approved_risk():
        assert api.click(target="OK")["code"] == "declined"
    assert person.asked == ['Click "OK" in Letter?']
    assert desk.touched == []


def test_a_yes_ends_with_its_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desk = make(tmp_path, monkeypatch)
    answers = iter([True, False])
    person = Person(desk, lambda prompt: next(answers))

    with api._with_task_confirmer(person):
        assert api.click(target="OK")["ok"]
        done = len(desk.touched)
        assert api.click(target="OK")["code"] == "declined"
    assert len(desk.touched) == done
    with pytest.raises(CommandFailed, match="without your yes"):
        api._get_runtime().get_actuator().click(1, 1)


def test_text_and_enter_are_two_questions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = make(tmp_path, monkeypatch)
    person = Person(desk, lambda prompt: "Type" in prompt)

    with api._with_task_confirmer(person):
        result = api.type_text("hello", target="Subject", enter=True)

    assert result["code"] == "declined"
    assert ("type", "hello") in desk.events and ("keys", "enter") not in desk.events


def test_the_question_shows_everything_that_will_be_sent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = make(tmp_path, monkeypatch)
    long = "word " * 40 + "the end"
    person = Person(desk, lambda prompt: False)

    with api._with_task_confirmer(person):
        api._executor().run(Command("type", "Subject", text=long))
        api._executor().run(Command("set", "Subject", text=long))
        api._executor().run(Command("press", keys=("right",), amount=5))
        api._executor().run(Command("search", text="cats"))

    assert long in person.asked[0] and long in person.asked[1]
    assert "5 times" in person.asked[2]
    assert "cats" in person.asked[3] and "press Enter" in person.asked[3]


def test_a_task_asks_for_each_command_and_ends_at_the_first_no(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = make(tmp_path, monkeypatch)
    person = Person(desk, lambda prompt: "OK" in prompt)

    with api._with_task_confirmer(person):
        result = api.run_task("Click OK, then click Send")

    assert result["code"] == "declined"
    assert len(person.asked) == 2
    assert desk.input() == [("left", "OK")]


def test_a_task_for_one_app_asks_before_it_raises_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = make(tmp_path, monkeypatch)
    person = Person(desk, lambda prompt: False)

    with api._with_task_confirmer(person):
        result = api.run_task("Press enter", app="Notes")

    assert result["code"] == "declined"
    assert person.asked == ["Bring Notes to the front?"]
    assert desk.touched == []


def test_dry_run_neither_asks_nor_acts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[str]
) -> None:
    desk = make(tmp_path, monkeypatch, dry_run=True)
    person = Person(desk, lambda prompt: True)

    with api._with_task_confirmer(person):
        assert api.click(target="OK")["ok"]
        assert api.scroll("down")["ok"]
        assert api.open("Calculator")["ok"]
    assert (person.asked, desk.touched, opened) == ([], [], [])


def test_the_real_actuator_refuses_a_press_that_goes_around_the_lock() -> None:
    backend = RecordingBackend()
    runtime = api.Runtime({"approve_all": True}, windows=Desktop())
    actuator = PynputActuator(backend, sleep=lambda s: None, allowed=runtime._press_allowed)

    for press in (
        lambda: actuator.click(0, 0),
        lambda: actuator.type_text("a"),
        lambda: actuator.press_keys(["enter"]),
        lambda: actuator.scroll("down"),
        lambda: actuator.drag((0, 0), (9, 9)),
    ):
        with pytest.raises(CommandFailed, match="without your yes"):
            press()
    assert {event[0] for event in backend.events} <= {"move"}

    with runtime.consent.command():
        runtime.consent.grant()
        actuator.press_keys(["enter"])
    assert ("key_down", "enter") in backend.events


def test_a_yes_does_not_reach_another_thread() -> None:
    consent = Consent(lambda: True)
    seen: list[bool] = []
    with consent.command():
        consent.grant()
        worker = threading.Thread(target=lambda: seen.append(consent.missing))
        worker.start()
        worker.join()
        assert not consent.missing
    assert seen == [True] and consent.missing


def test_the_policy_asks_about_every_tool_that_acts_also_an_unknown_one() -> None:
    policy = SafetyPolicy(approve_all=True, yolo=True)
    for name in ("click", "type_text", "press_keys", "open", "scroll", "drag", "brand_new_tool"):
        assert policy.evaluate(name, {}).confirmation_required, name
    for name in ("point", "wait", "say", "ask_user"):
        assert not policy.evaluate(name, {}).confirmation_required, name
    system = Window(1, app="SecurityAgent")
    assert policy.judge("press", window=system).forbidden


def test_it_is_off_unless_the_configuration_turns_it_on(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    assert _DEFAULTS["approve_all"] is False
    assert load_config(path)["approve_all"] is False
    path.write_text("approve_all = true\n")
    assert load_config(path)["approve_all"] is True


def test_a_single_tool_over_mcp_asks_with_the_full_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk = make(tmp_path, monkeypatch)
    asked: list[str] = []
    answers = iter([False, True])

    async def respond(context: Any, params: Any) -> ElicitResult:
        asked.append(params.message)
        assert ("type", "hello") not in desk.events
        return ElicitResult(action="accept", content={"approved": next(answers)})

    async def scenario() -> list[dict[str, Any]]:
        async with Client(create_server(), elicitation_callback=respond) as session:
            arguments = {"text": "hello", "target": "Subject"}
            return [
                (await session.call_tool("type_text", arguments)).structured_content or {}
                for _ in range(2)
            ]

    declined, typed = asyncio.run(scenario())
    assert declined["code"] == "declined" and typed["ok"], typed
    assert len(asked) == 2 and all('Type "hello" into "Subject"' in q for q in asked)
    assert desk.events.count(("type", "hello")) == 1


def test_one_yes_over_mcp_never_covers_a_whole_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: list[str]
) -> None:
    desk = make(tmp_path, monkeypatch)
    calls = [
        ("run_task", {"goal": "Click OK"}),
        ("click", {"target": "OK"}),
        ("scroll", {"direction": "down"}),
        ("press_keys", {"keys": ["a"]}),
        ("open", {"what": "Calculator"}),
        ("type_text", {"text": "hi"}),
    ]

    async def scenario() -> list[dict[str, Any]]:
        async with Client(create_server(allow_risky=True)) as session:
            return [
                (await session.call_tool(name, arguments)).structured_content or {}
                for name, arguments in calls
            ]

    for result in asyncio.run(scenario()):
        assert (result["ok"], result["code"]) == (False, "needs_user")
        assert "ydev-pilot up" in result["fix"] and "--allow-risky" not in result["fix"]
    assert (desk.touched, opened) == ([], [])


@pytest.mark.parametrize("answer", [True, False])
@pytest.mark.parametrize(
    ("command", "target"),
    [
        (Command("click", "OK"), "OK"),
        (Command("type", "Subject", text="hi"), "Subject"),
        (Command("set", "Subject", text="hello"), "Subject"),
    ],
)
def test_the_target_is_marked_while_the_question_is_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: Command, target: str, answer: bool
) -> None:
    desk = make(tmp_path, monkeypatch)
    marks: list[str] = []
    seen: list[list[str]] = []

    class Marks:
        def show_point(self, point: Any, label: str = "") -> None:
            marks.append(f"{point.x},{point.y}")

        def glide_to(self, point: Any) -> None: ...

        def clear(self) -> None:
            marks.clear()

    api._get_runtime().overlay = Marks()
    named: list[str] = []
    api._get_runtime().bus.on("point", lambda target, **_: named.append(target))

    def look(prompt: str) -> bool:
        seen.append(list(marks))
        assert named == [target]  # nothing was marked for acting yet
        return answer

    person = Person(desk, look)
    with api._with_task_confirmer(person):
        result = api._executor().run(command)

    assert result.ok is answer
    assert len(seen) == 1 and len(seen[0]) == 1
    assert marks == []
