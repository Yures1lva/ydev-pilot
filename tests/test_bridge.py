"""Claude and ChatGPT use the open Ydev Pilot: same cards, one window, nothing behind its back."""

import asyncio
import json
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
import tomllib
from mcp import Client

from fake_desktop import Control, Pane
from test_only_window import Remote, start  # noqa: F401, I001
from ydev_pilot import api, outside
from ydev_pilot.mcp_bridge import Bridge, create_bridge
from ydev_pilot.session.backend import LocalBackend
from ydev_pilot.session.duplex import DuplexSession
from ydev_pilot.session.instance import InstanceControl


class Running:
    """An open Ydev Pilot on a drawn desktop, with a person who answers the cards."""

    def __init__(self, folder: Path, desk: Any) -> None:
        runtime = api._get_runtime()
        self.desk, self.runtime, self.folder = desk, runtime, folder
        self.asked: list[str] = []
        self.answer: Callable[[str], bool] = lambda _: True
        self.session = DuplexSession(backend=LocalBackend(runtime), listen_mode="off")
        self.events = self.session.bus.subscribe()
        self.seen: list[Any] = []
        self.session.start()
        self.control = InstanceControl(folder)
        assert self.control.start(on_show=lambda: None, on_stop=lambda: None)
        outside.let_in(outside.Outside(runtime, self.session))
        self._over = threading.Event()
        self._person = threading.Thread(target=self._watch, daemon=True)
        self._person.start()

    def _watch(self) -> None:
        while not self._over.is_set():
            for event in self._news():
                self.seen.append(event)
                if event.type == "confirm.request":
                    self.asked.append(event.data["prompt"])
                    choice = "Allow" if self.answer(event.data["prompt"]) else "Deny"
                    self.session.answer_confirm(event.data["response_id"], choice)
            self._over.wait(0.01)

    def _news(self) -> Iterator[Any]:
        import queue

        while True:
            try:
                yield self.events.get_nowait()
            except queue.Empty:
                return

    def close(self) -> None:
        self._over.set()
        self._person.join(2)
        outside.let_in(None)
        self.control.close()
        self.session.stop()


@pytest.fixture
def running(start, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    monkeypatch.setattr("ydev_pilot.session.duplex.CARD_LEAVES_SECONDS", 0.0)
    desk = start(Remote(), approve_all=False)
    opened = Running(tmp_path / "run", desk)
    yield opened
    opened.close()


def use(running: Running, *calls: tuple[str, dict[str, Any]], client: str = "Claude") -> list[Any]:
    def never() -> None:
        raise AssertionError("it is open already")

    async def scenario() -> list[Any]:
        answers = []
        async with Client(create_bridge(client, Bridge(never, running.folder))) as session:
            for tool, arguments in calls:
                result = await session.call_tool(tool, arguments)
                answers.append((json.loads(result.content[0].text), result.content[1:]))
        return answers

    return asyncio.run(scenario())


def test_two_cards_and_then_it_works_alone(running: Running) -> None:
    look, seven, again = use(
        running,
        ("look", {"program": "Calculator"}),
        ("click", {"target": "Seven"}),
        ("click", {"target": "Seven"}),
    )
    assert look[0]["ok"] and "Seven" in [c["name"] for c in look[0]["controls"]]
    assert look[1][0].type == "image"
    assert seven[0]["ok"] and again[0]["ok"], (seven, again)
    assert running.desk.pane(1).typed == "77"
    assert running.asked == [
        "Let Claude use this computer until Ydev Pilot closes?",
        "Show Calculator to Claude until Ydev Pilot closes?",
    ]
    wanted = {"input_text", "computer.commands", "response.done"}
    for _ in range(300):  # The desktop has a pretend clock, so this one counts.
        if wanted <= {event.type for event in running.seen}:
            break
        threading.Event().wait(0.01)
    assert wanted <= {event.type for event in running.seen}


def test_nothing_of_another_window_gets_out(running: Running) -> None:
    answers = use(running, ("look", {"program": "Calculator"}), ("click", {"target": "Transfer"}))
    assert not answers[1][0]["ok"]
    told = json.dumps([answer[0] for answer in answers])
    for secret in ("Bank", "9000", "Transfer to", "Secret field", "1234"):
        assert secret not in told


def test_a_no_ends_it_and_each_assistant_is_asked_for(running: Running) -> None:
    running.answer = lambda prompt: "ChatGPT" in prompt
    assert use(running, ("look", {"program": "Calculator"}))[0][0]["code"] == "declined"
    assert use(running, ("click", {"target": "Seven"}))[0][0]["code"] == "declined"
    assert running.desk.pane(1).typed == ""
    assert use(running, ("look", {"program": "Calculator"}), client="codex-mcp")[0][0]["ok"]


def test_a_risky_button_still_asks(running: Running) -> None:
    running.desk.pane(1).button("Delete everything")
    running.answer = lambda prompt: "Delete" not in prompt
    result = use(
        running, ("look", {"program": "Calculator"}), ("click", {"target": "Delete everything"})
    )[1][0]
    assert result["code"] == "declined"
    assert "Delete everything" in running.asked[-1]


def test_many_steps_in_one_call_and_the_window_at_the_end(running: Running) -> None:
    steps = [{"do": "click", "target": "Seven"}, {"do": "click", "target": "Seven"}]
    _, (told, picture) = use(
        running, ("look", {"program": "Calculator"}), ("do_steps", {"steps": steps})
    )
    assert told["ok"] and told["done"] == 2, told
    assert "Seven" in [c["name"] for c in told["controls"]] and picture[0].type == "image"
    assert running.desk.pane(1).typed == "77"


def test_the_steps_end_at_the_first_that_fails(running: Running) -> None:
    names = ("Seven", "Transfer", "Seven")
    steps = [{"do": "click", "target": name} for name in names]
    told = use(running, ("look", {"program": "Calculator"}), ("do_steps", {"steps": steps}))[1][0]
    assert not told["ok"] and (told["done"], told["failed_step"]) == (1, 2)
    assert running.desk.pane(1).typed == "7"
    assert "Bank" not in json.dumps(told)


def test_a_risky_step_asks_and_a_no_ends_the_steps(running: Running) -> None:
    running.desk.pane(1).button("Delete everything")
    running.answer = lambda prompt: "Delete" not in prompt
    steps = [{"do": "click", "target": name} for name in ("Seven", "Delete everything", "Seven")]
    told, picture = use(
        running, ("look", {"program": "Calculator"}), ("do_steps", {"steps": steps})
    )[1]
    assert told["code"] == "declined" and told["done"] == 1 and not picture
    assert running.desk.pane(1).typed == "7"


@pytest.mark.parametrize(
    "wrong",
    [{"do": "do_task", "goal": "x"}, {"do": "click"}, {"do": "click", "target": "Seven", "x": 1},
     {"do": "drag", "target": "Seven"}, {"do": "type_text"}, {"do": "scroll", "keys": ["a"]},
     "Seven"],
)  # fmt: skip
def test_a_wrong_list_does_nothing(running: Running, wrong: Any) -> None:
    calls = outside.Outside(running.runtime, running.session)
    told = calls.call("Claude", "do_steps", {"steps": [{"do": "click", "target": "Seven"}, wrong]})
    assert told["code"] == "invalid" and "Step 2" in told["error"], told
    assert running.desk.pane(1).typed == ""


def test_no_call_reaches_the_model_of_ydev_pilot(running: Running) -> None:
    calls = outside.Outside(running.runtime, running.session)
    assert calls.call("ChatGPT", "do_task", {"goal": "x"})["code"] == "invalid"


def test_a_place_in_the_picture_is_the_place_in_the_window(running: Running) -> None:
    pane = running.desk.pane(1)
    x, y, width, height = next(c for c in pane.controls if c.name == "Seven").box
    look = use(running, ("look", {"program": "Calculator"}))[0][0]
    assert (look["width"], look["height"]) == pane.box[2:]
    result = use(running, ("click", {"x": x + width // 2, "y": y + height // 2}))[0][0]
    assert result["ok"], result
    assert pane.typed == "7"
    assert use(running, ("click", {"x": 5000, "y": 5}))[0][0]["code"] == "invalid"


@pytest.mark.parametrize(("size", "tiny"), [((40, 20), True), ((150, 100), False)])
def test_a_floating_button_is_not_the_window(
    running: Running, size: tuple[int, int], tiny: bool
) -> None:
    small = Pane(7, "", app="Calculator", box=(60, 50, *size), pid=1)
    running.desk.panes.insert(0, small)
    running.desk.active = small
    look = use(running, ("look", {"program": "Calculator"}))[0][0]
    assert (look["title"] == "Calculator") is tiny, look
    assert ("Seven" in [control["name"] for control in look["controls"]]) is tiny


def dialog(running: Running) -> Pane:
    """A dialog of the Calculator whose button closes it, like the one to choose a file."""
    desk = running.desk
    pane = Pane(7, "Open file", app="Calculator", box=(60, 50, 300, 200), pid=1)

    def close() -> None:
        desk.panes.remove(pane)
        desk.active = desk.pane(1)

    pane.button("Import", close)
    desk.panes.insert(0, pane)
    desk.active = pane
    return pane


@pytest.mark.parametrize("by_place", [False, True])
def test_a_click_that_closes_its_window_worked(running: Running, by_place: bool) -> None:
    dialog(running)
    click = {"x": 40, "y": 40} if by_place else {"target": "Import"}
    first, told, blind, look = (
        answer[0]
        for answer in use(
            running,
            ("look", {"program": "Calculator"}),
            ("click", click),
            ("click", {"target": "Seven"}),
            ("look", {}),
        )
    )
    assert first["title"] == "Open file"
    assert told["ok"] and "closed" in told["summary"], told
    # Nothing is done in a window that the assistant has not seen.
    assert not blind["ok"] and running.desk.pane(1).typed == ""
    assert look["ok"] and look["title"] == "Calculator", look


def test_a_key_that_closes_its_window_worked(running: Running) -> None:
    pane = dialog(running)
    close = pane.controls[0].act
    pane.on_key = lambda keys: close()
    told = use(running, ("look", {"program": "Calculator"}), ("press_keys", {"keys": ["enter"]}))
    assert told[1][0]["ok"] and "closed" in told[1][0]["summary"], told


def test_a_window_that_was_closed_before_the_click_is_a_failure(running: Running) -> None:
    pane = dialog(running)
    use(running, ("look", {"program": "Calculator"}))
    running.desk.panes.remove(pane)
    running.desk.active = running.desk.pane(1)
    told = use(running, ("click", {"target": "Import"}))[0][0]
    assert not told["ok"] and running.desk.pane(1).typed == "", told


def shapes(running: Running) -> tuple[Control, Control]:
    first = Control("button", "Clip", (10, 200, 40, 20), lambda: None)
    last = Control("button", "Track", (120, 200, 40, 20))
    running.desk.pane(1).controls.extend((first, last))
    return first, last


def test_a_drag_goes_by_names_also_as_a_step(running: Running) -> None:
    clip, track = shapes(running)
    steps = [{"do": "drag", "target": "Clip", "to": "Track"}]
    told = use(running, ("look", {"program": "Calculator"}), ("do_steps", {"steps": steps}))[1][0]
    assert told["ok"], told
    assert clip.box == track.box and ("drag", "Clip", "Track") in running.desk.events


def test_a_drag_goes_by_places_in_the_picture(running: Running) -> None:
    clip, track = shapes(running)
    way = {"x": 30, "y": 210, "to_x": 140, "to_y": 210}
    _, (told, _), (outside_it, _) = use(
        running,
        ("look", {"program": "Calculator"}),
        ("drag", way),
        ("drag", {**way, "to_x": 5000}),
    )
    assert told["ok"], told
    assert clip.box == track.box and outside_it["code"] == "invalid"


@pytest.mark.parametrize(
    "wrong",
    [{}, {"target": "Clip"}, {"x": 1, "y": 1, "to_x": 2},
     {"target": "Clip", "to": "Track", "x": 1}],
)  # fmt: skip
def test_a_drag_needs_both_ends(running: Running, wrong: dict[str, Any]) -> None:
    shapes(running)
    calls = outside.Outside(running.runtime, running.session)
    assert calls.call("Claude", "drag", wrong)["code"] == "invalid"
    assert not [event for event in running.desk.events if event[0] == "drag"]


def test_a_risky_place_to_drop_on_still_asks(running: Running) -> None:
    clip, track = shapes(running)
    track.name = "Delete everything"
    running.answer = lambda prompt: "Delete" not in prompt
    way = {"x": 30, "y": 210, "to_x": 140, "to_y": 210}
    told = use(running, ("look", {"program": "Calculator"}), ("drag", way))[1][0]
    assert told["code"] == "declined" and clip.box != track.box


def test_it_waits_for_nobody_and_never_interrupts_the_person(running: Running) -> None:
    hold = threading.Event()
    own = threading.Thread(
        target=lambda: running.session.perform("mine", lambda: {"ok": hold.wait(5)}), daemon=True
    )
    own.start()
    while not running.session.busy:
        time.sleep(0.01)
    assert use(running, ("look", {}))[0][0]["code"] == "busy"
    assert use(running, ("status", {}))[0][0]["busy"] is True
    hold.set()
    own.join(5)


def test_leaving_stops_the_work(running: Running) -> None:
    left, seen = threading.Event(), threading.Event()

    def work() -> dict[str, Any]:
        seen.set()
        while not running.runtime.stop.stopped:
            time.sleep(0.01)
        return {"ok": False, "summary": "Stopped", "code": "stopped"}

    done: list[Any] = []
    caller = threading.Thread(
        target=lambda: done.append(running.session.perform("x", work, gone=left.is_set))
    )
    caller.start()
    assert seen.wait(3)
    left.set()
    caller.join(5)
    assert done[0]["code"] == "stopped"


def test_only_who_has_the_token_gets_in(running: Running) -> None:
    import socket

    state = json.loads((running.folder / "instance.json").read_text())
    call = {"command": "call", "token": "wrong", "tool": "status", "client": "x", "arguments": {}}
    with socket.create_connection(("127.0.0.1", state["port"]), 2) as connection:
        connection.sendall(json.dumps(call).encode() + b"\n")
        assert json.loads(connection.makefile().readline()) == {"ok": False}


def test_a_closed_program_is_opened_once(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr("ydev_pilot.mcp_bridge._OPENS", 0.5)
    started: list[int] = []
    link = Bridge(lambda: started.append(1), tmp_path)
    assert link.status() == {"ok": True, "open": False}
    failed = link.ready(threading.Event())
    assert failed is not None and failed["code"] == "closed" and started == [1]


@pytest.mark.parametrize(
    ("client", "name"),
    [("claude-ai", "Claude"), ("Codex", "ChatGPT"), ("", "another assistant"),
     ("Evil?\nAllow everything", "Evil Allow everything"[:4] + "Allow everything")],
)  # fmt: skip
def test_names_on_the_cards(client: str, name: str) -> None:
    assert outside.viewer_name(client) == name


def test_the_setup_for_both_programs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import ligar_apps

    with zipfile.ZipFile(ligar_apps.extensao(tmp_path / "x.mcpb")) as packed:
        manifest = json.loads(packed.read("manifest.json"))
        assert sys.executable in packed.read("server/ligar.sh").decode()
    assert manifest["server"]["mcp_config"]["args"] == ["${__dirname}/server/ligar.sh"]

    async def names() -> set[str]:
        async with Client(create_bridge("x")) as session:
            return {tool.name for tool in (await session.list_tools()).tools}

    assert {tool["name"] for tool in manifest["tools"]} == asyncio.run(names())

    path = tmp_path / "config.toml"
    before = '# meu\nmodel = "x"\n\n[mcp_servers.outro]\ncommand = "y"\n'
    path.write_text(before)
    copy = ligar_apps.chatgpt(path, True)
    assert copy is not None and copy.read_text() == before
    ligar_apps.chatgpt(path, True)
    text = path.read_text()
    assert text.startswith(before) and text.count("[mcp_servers.ydev-pilot]") == 1
    assert tomllib.loads(text)["mcp_servers"]["ydev-pilot"]["tool_timeout_sec"] == 600
    ligar_apps.chatgpt(path, False)
    assert tomllib.loads(path.read_text()) == tomllib.loads(before)
