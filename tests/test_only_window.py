"""A remote model sees the one window the person allowed, and nothing else ever leaves."""

import base64
import importlib
import io
import json
import re
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PIL import Image, ImageDraw

from calculator import calculator, display
from fake_desktop import Clock, Control, Desktop, Pane
from ydev_pilot import api, keychain
from ydev_pilot.config import configured_secrets, hosted_config, load_config, save_config
from ydev_pilot.grounding.grounder import VLMLocator, adapter_for
from ydev_pilot.interfaces import BrainReply, Shot
from ydev_pilot.perception import only_window
from ydev_pilot.perception.windows import Window
from ydev_pilot.providers import ProviderError, make_brain
from ydev_pilot.questions import localized
from ydev_pilot.session.backend import LocalBackend

SECRET = (255, 0, 255)


class Desk(Desktop):
    """The bank window shows a color that no picture for the model may have."""

    def capture(self, monitor: int | None = None) -> Shot:
        shot = super().capture(monitor)
        bank = self.pane(2)
        if bank is not None:
            x, y, width, height = bank.box
            ImageDraw.Draw(shot.image).rectangle((x, y, x + width, y + height), SECRET)
        return shot


class Remote:
    """Answers from a script and keeps everything it was sent."""

    vision = True
    model = "pretend"

    def __init__(self, *calls: tuple[str, dict[str, Any]], eyes: str = "{}") -> None:
        self.calls, self.eyes = list(calls), eyes
        self.sent: list[Any] = []

    def step(self, messages: list[Any], tools: list[Any], **options: Any) -> BrainReply:
        self.sent.append((messages, tools))
        if not tools:
            return BrainReply(content=self.eyes)
        name, arguments = self.calls.pop(0)
        return BrainReply(tool_calls=[{"function": {"name": name, "arguments": arguments}}])

    def pictures(self) -> list[Image.Image]:
        found = []
        for messages, _ in self.sent:
            for message in messages:
                for part in message["content"] if isinstance(message["content"], list) else []:
                    if part["type"] == "image_url":
                        data = part["image_url"]["url"].split(",", 1)[1]
                        found.append(Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB"))
        return found

    def text(self) -> str:
        return json.dumps(
            [
                part["text"] if isinstance(part, dict) and "text" in part else ""
                for messages, _ in self.sent
                for message in messages
                for part in (
                    message["content"]
                    if isinstance(message["content"], list)
                    else [{"text": message["content"]}]
                )
            ]
        )


@pytest.fixture
def start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Desk]:
    def make(
        brain: Any,
        approve_all: bool = True,
        company: str = "gemini",
        eyes: Any = None,
        **options: Any,
    ) -> Desk:
        Clock(monkeypatch)
        calculator = Pane(1, "Calculator", app="Calculator", box=(50, 40, 300, 250))
        calculator.button("Seven", lambda: setattr(calculator, "typed", calculator.typed + "7"))
        # It lies partly behind the bank, and the bank has a button of the same name.
        bank = Pane(2, "Bank balance 9000", app="BankApp", box=(300, 200, 300, 200))
        bank.button("Transfer")
        bank.controls.append(Control("textbox", "Secret field", (20, 100, 200, 30), value="1234"))
        desk = Desk(calculator, bank, **options)
        desk.panes.reverse()

        def alone(window: Window) -> Shot:
            pane = desk.pane(window.id)
            assert pane is not None
            whole = Desktop(pane, monitors=desk.monitors).capture()
            x, y, width, height = pane.box
            return Shot(whole.image.crop((x, y, x + width, y + height)), 1, (x, y), 1.0)

        monkeypatch.setattr(only_window, "photograph", alone)
        config = {
            **hosted_config(company),
            "approve_all": approve_all,
            "takeover": False,
            "action_log": str(tmp_path / "log.jsonl"),
        }
        adapter = adapter_for(str(config["eyes"]["adapter"]))
        locator = VLMLocator(eyes or brain, adapter)
        api.use_runtime(
            api.Runtime(
                config, screen=desk, actuator=desk, grounder=locator, elements=desk, windows=desk,
                brain=brain,
            )
        )  # fmt: skip
        return desk

    return make


def ask(goal: str, answer: Callable[[str], bool] = lambda _: True, **options: Any):
    asked: list[str] = []

    def person(prompt: str) -> bool:
        asked.append(prompt)
        return answer(prompt)

    with api._with_task_confirmer(person):
        return api.run_task(goal, **options), asked


def nothing_leaked(brain: Any) -> None:
    for picture in brain.pictures():
        colors = picture.getcolors(picture.width * picture.height) or []
        near = [c for _, c in colors if c[0] > 200 and c[1] < 90 and c[2] > 200]
        assert not near
    for name in ("Bank", "9000", "Transfer", "Secret", "1234"):
        assert name not in brain.text()


GOAL = "please work out how to enter the first digit of my number"


def test_the_window_is_asked_for_once_and_only_it_is_sent(start) -> None:
    brain = Remote(("click", {"target": "Seven"}), ("done", {"summary": "Entered."}))
    desk = start(brain)

    result, asked = ask(GOAL)

    assert result["ok"], result
    assert asked[0] == "Show Calculator to Google?"
    assert [q for q in asked if q.startswith("Show ")] == asked[:1]
    assert any(q.startswith('Click "Seven"') for q in asked[1:])
    assert desk.pane(1).typed == "7"
    assert len(brain.pictures()) == 2
    nothing_leaked(brain)


def test_the_eyes_get_the_window_too(start) -> None:
    # The middle of "Seven" inside the window, on the grid of 1000.
    spot = json.dumps({"x": 300, "y": 192, "found": True})
    brain = Remote(
        ("click", {"target": "the seven"}), ("done", {"summary": "Entered."}), eyes=spot
    )
    desk = start(brain, tree=False)

    result, _ = ask(GOAL)

    assert result["ok"], result
    assert desk.pane(1).typed == "7"
    assert len(brain.pictures()) >= 3
    nothing_leaked(brain)


class Company:
    """The server of OpenAI or Anthropic. The clients that talk to it are the real ones."""

    def __init__(self, name: str, *calls: tuple[str, dict[str, Any]]) -> None:
        self.name, self.calls = name, list(calls)
        self.bodies: list[dict[str, Any]] = []

    def transport(self) -> Any:
        http: Any = importlib.import_module("httpx2" if self.name == "claude" else "httpx")
        return http.MockTransport(lambda request: http.Response(200, json=self.answer(request)))

    def answer(self, request: Any) -> dict[str, Any]:
        if request.method == "GET":
            return {"type": "model", "id": "m", "display_name": "M", "created_at": "2026-01-01"}
        body = json.loads(request.content)
        self.bodies.append(body)
        call = self.calls.pop(0) if body.get("tools") else None
        if self.name == "openai":
            message: dict[str, Any] = {
                "role": "assistant",
                "content": None if call else self.spot(),
            }
            if call:
                function = {"name": call[0], "arguments": json.dumps(call[1])}
                message["tool_calls"] = [{"id": "1", "type": "function", "function": function}]
            return {"choices": [{"message": message}]}
        block = {"type": "text", "text": "" if call else self.spot()}
        if call:
            block = {"type": "tool_use", "id": "1", "name": call[0], "input": call[1]}
        return {
            "id": "1", "type": "message", "role": "assistant", "model": body["model"],
            "content": [block], "stop_reason": "tool_use" if call else "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1},
        }  # fmt: skip

    def spot(self) -> str:
        """The middle of "Seven", for Claude in pixels of the picture and else on the grid."""
        width, height = self.pictures()[-1].size if self.name == "claude" else (1000, 1000)
        return json.dumps({"x": round(0.3 * width), "y": round(0.192 * height)})

    def pictures(self) -> list[Image.Image]:
        data = re.findall(r'(?:base64,|"data": ")([A-Za-z0-9+/=]{40,})', self.text())
        return [Image.open(io.BytesIO(base64.b64decode(part))).convert("RGB") for part in data]

    def text(self) -> str:
        return json.dumps(self.bodies)


@pytest.mark.parametrize("tree", [True, False], ids=["names", "eyes"])
@pytest.mark.parametrize(("name", "shown"), [("openai", "OpenAI"), ("claude", "Anthropic")])
def test_a_whole_task_with_the_other_companies(
    start, monkeypatch: pytest.MonkeyPatch, name: str, shown: str, tree: bool
) -> None:
    if name == "claude":
        pytest.importorskip("anthropic")
    settings = hosted_config(name)
    monkeypatch.setenv(settings["brain"]["api_key_env"], "sk-test-only-0123456789")
    server = Company(name, ("click", {"target": "Seven"}), ("done", {"summary": "Entered."}))
    brain, eyes = (
        make_brain(settings[role], role=role, transport=server.transport())
        for role in ("brain", "eyes")
    )
    desk = start(brain, company=name, eyes=eyes, tree=tree)

    result, asked = ask(GOAL)

    assert result["ok"], result
    assert asked[0] == f"Show Calculator to {shown}?"
    assert desk.pane(1).typed == "7"
    assert not server.calls
    # OpenAI is also greeted with a "Hi" to see that the key works, which shows nothing.
    assert len(server.pictures()) == (2 if tree else 3)
    nothing_leaked(server)


def test_a_no_sends_and_does_nothing(start) -> None:
    brain = Remote()
    desk = start(brain)
    result, asked = ask(GOAL, lambda _: False)
    assert result["code"] == "declined" and len(asked) == 1
    assert not brain.sent and not desk.input()


def test_a_no_to_the_click_ends_it(start) -> None:
    brain = Remote(("click", {"target": "Seven"}))
    desk = start(brain)
    result, _ = ask(GOAL, lambda prompt: prompt.startswith(("Show ", "Bring ")))
    assert result["code"] == "declined" and not desk.input()


def test_a_plain_command_needs_no_model(start) -> None:
    brain = Remote()
    desk = start(brain)
    result, asked = ask("click Seven")
    assert result["ok"], result
    assert desk.pane(1).typed == "7" and not brain.sent
    assert not any(q.startswith("Show ") for q in asked)


def test_a_plain_command_that_misses_hands_over_without_names(start) -> None:
    brain = Remote(("fail", {"reason": "It is not there."}))
    start(brain)
    result, asked = ask("click Transfer")
    assert not result["ok"]
    assert "Show Calculator to Google?" in asked and brain.sent
    # What the person wrote is theirs to send. The picture still holds only the one window.
    assert all(p.getpixel((p.width - 5, p.height - 5)) != SECRET for p in brain.pictures())


def test_the_model_cannot_reach_another_window_or_open_one(start) -> None:
    brain = Remote(
        ("click", {"target": "Transfer"}),
        ("open", {"what": "BankApp"}),
        ("fail", {"reason": "It is not there."}),
    )
    desk = start(brain)
    result, _ = ask(GOAL)
    assert not result["ok"]
    assert not desk.input()
    offered = {t["function"]["name"] for _, tools in brain.sent for t in tools}
    assert "click" in offered and "open" not in offered
    for name in ("Bank", "9000", "Secret", "1234"):
        assert name not in brain.text()


def test_other_windows_keep_their_place_but_not_their_name() -> None:
    mine = Pane(1, "Mine", app="Same")
    bank = Pane(2, "Balance 9000", app="Same", box=(9, 9, 50, 50))
    desk = Desktop(mine, bank)
    chosen = only_window.ChosenWindow(desk, desk.windows()[0])
    first, second = chosen.windows()
    assert (first.title, first.app) == ("Mine", "Same")
    assert (second.title, second.app, second.box) == ("", "", (9, 9, 50, 50))
    # A second window of the same program was not allowed either.
    desk.raise_(bank)
    target = chosen.target()
    assert target is not None and target.id == 1
    source = only_window.WindowElements(desk, chosen)
    assert source.snapshot().window == "Mine"
    assert source.snapshot(window=desk.windows()[0]).elements == ()


def test_it_stops_when_the_window_is_gone(start) -> None:
    brain = Remote(("click", {"target": "Seven"}))
    desk = start(brain)

    def close_it(prompt: str) -> bool:
        if prompt.startswith("Show "):
            desk.remove(desk.pane(1))
        return True

    result, _ = ask(GOAL, close_it)
    assert not result["ok"] and not brain.sent and not desk.input()


def test_single_calls_never_reach_the_remote_model(start) -> None:
    brain = Remote()
    start(brain, tree=False)
    assert not api.locate("Seven")["ok"]
    assert not brain.sent


def test_an_answer_takes_nothing_from_the_screen(start) -> None:
    brain = Remote(eyes="Hello.")
    start(brain)
    turns = [
        {"request": "click it", "response": "Clicked in Bank balance 9000.", "route": "act"},
        {"request": "hi", "response": "Hi there.", "route": "answer"},
    ]
    backend = LocalBackend(api._get_runtime())
    assert list(backend.answer("and now?", "answer", turns, threading.Event())) == ["Hello."]
    assert not brain.pictures()
    assert "Hi there." in brain.text()
    nothing_leaked(brain)
    assert "Bank" not in backend._context(turns)


def test_the_question_is_in_portuguese() -> None:
    assert (
        localized("Show Notes (My list) to Google?", "pt-BR")
        == "Mostrar Notes (My list) para Google?"
    )


def test_a_sum_that_needs_a_key_twice(start) -> None:
    keys = [("click", {"target": key}) for key in "15+45="]
    brain = Remote(*keys, ("done", {"summary": "60"}))
    desk = start(brain)
    pane = calculator()
    desk.panes[:] = [pane]
    desk.active = pane
    result, asked = ask("please work out 15+45 there")
    assert result["ok"], result
    assert display(pane) == "60"
    assert sum(q.startswith("Click ") for q in asked) == 6


def test_a_key_that_changes_its_name_is_no_menu(start) -> None:
    brain = Remote(
        ("click", {"target": "1"}), ("click", {"target": "Limpar"}), ("done", {"summary": "0"})
    )
    desk = start(brain)
    pane = calculator()
    desk.panes[:] = [pane]
    desk.active = pane
    result, asked = ask("please press one and clear it again")
    assert result["ok"], result
    assert display(pane) == "0"
    assert asked[1:] == ['Click "1" in Calculadora?', 'Click "Limpar" in Calculadora?']


@pytest.mark.parametrize(
    ("request_text", "app"),
    [
        ("faça a conta na calculadora por favor", "Calculadora"),
        ("mexa nas anotações para mim", "Anotações"),
        ("use o Google Chrome para isso", "Google Chrome"),
        ("resolva isso para mim", "ChatGPT"),
        ("arrume as calculadoras todas", "ChatGPT"),
    ],
)
def test_the_program_that_is_named_comes_before_the_one_in_front(
    start, request_text: str, app: str
) -> None:
    desk = start(Remote())
    names = ("ChatGPT", "Chrome", "Google Chrome", "Calculadora", "Anotações")
    desk.panes[:] = [Pane(number, name, app=name) for number, name in enumerate(names, 1)]
    desk.active = desk.panes[0]
    _, asked = ask(request_text, lambda _: False)
    assert asked == [f"Show {app} to Google?"]


def test_a_named_window_behind_another_does_the_sum(start) -> None:
    brain = Remote(
        *[("click", {"target": key}) for key in "15+45="], ("done", {"summary": "60"})
    )
    desk = start(brain)
    pane = calculator()
    desk.panes[:] = [Pane(9, "ChatGPT", app="ChatGPT", box=(40, 30, 400, 400)), pane]
    desk.active = desk.panes[0]
    result, asked = ask("faça 15+45 na calculadora")
    assert result["ok"], result
    assert display(pane) == "60"
    assert asked[:2] == ["Show Calculadora to Google?", "Bring Calculadora to the front?"]
    assert "ChatGPT" not in brain.text()


def test_a_window_that_pales_while_the_card_is_open_is_not_asked_about_twice(start) -> None:
    """A click on the card takes the keyboard, and macOS draws the window differently."""
    brain = Remote(*[("click", {"target": key}) for key in "15"], ("done", {"summary": "15"}))
    desk = start(brain)
    pane = calculator()
    desk.panes[:] = [pane]
    desk.active = pane
    pale = Control("text", "pale", (20, 0, 200, 20), visible=False)
    pane.controls.append(pale)
    activate = desk.activate

    def back(window) -> bool:
        pale.visible = False
        return activate(window)

    desk.activate = back

    def answer(_question: str) -> bool:
        pale.visible = True
        return True

    result, asked = ask("click it on the calculadora", answer)
    assert result["ok"], result
    assert [q for q in asked if q.startswith("Click ")] == [
        'Click "1" in Calculadora?',
        'Click "5" in Calculadora?',
    ]


def test_going_in_circles_ends_soon(start) -> None:
    back_and_forth = [("click", {"target": "1"}), ("click", {"target": "Limpar"})] * 12
    brain = Remote(*back_and_forth)
    desk = start(brain)
    pane = calculator()
    desk.panes[:] = [pane]
    desk.active = pane
    result, asked = ask("please work out 1+1 there")
    assert "circles" in result["summary"]
    assert sum(q.startswith("Click ") for q in asked) <= 6


# The key


@pytest.fixture
def chain(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A pretend `security`. The real keychain is never touched."""
    state: dict[str, Any] = {"stored": {}, "runs": []}

    def run(command: list[str], **options: Any) -> subprocess.CompletedProcess[str]:
        state["runs"].append(command)
        if command[1:] == ["-i"]:
            parts = options["input"].split('"')
            state["stored"][parts[3]] = parts[5]
            return subprocess.CompletedProcess(command, 0, "", "")
        key = state["stored"].get(command[command.index("-s") + 1])
        return subprocess.CompletedProcess(command, 0 if key else 44, f"{key}\n" if key else "", "")

    monkeypatch.setattr(keychain, "_known", {})
    monkeypatch.setattr(keychain, "available", lambda: True)
    monkeypatch.setattr(keychain.subprocess, "run", run)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    return state


def test_the_key_comes_from_the_keychain_and_stays_out_of_sight(chain) -> None:
    key = "AIza-pretend_key.123"
    settings = hosted_config("gemini")
    with pytest.raises(ProviderError, match="GEMINI_API_KEY"):
        make_brain(settings["brain"])

    keychain.save("Ydev Pilot Gemini", key)

    assert make_brain(settings["brain"]) is not None
    assert configured_secrets(settings) == [key]
    assert all(key not in part for command in chain["runs"] for part in command)
    assert key not in str(settings)


def test_looking_for_a_key_never_reads_it(chain, monkeypatch: pytest.MonkeyPatch) -> None:
    assert not keychain.has("Ydev Pilot Claude")
    chain["stored"]["Ydev Pilot Claude"] = "sk-ant-pretend-123"
    assert keychain.has("Ydev Pilot Claude")
    # With -w the program would print the key, and macOS could ask for a password.
    assert len(chain["runs"]) == 2 and not any("-w" in command for command in chain["runs"])
    assert not keychain._known

    def hang(command: list[str], **options: Any) -> None:
        raise subprocess.TimeoutExpired(command, options["timeout"])

    monkeypatch.setattr(keychain.subprocess, "run", hang)
    assert not keychain.has("Ydev Pilot Claude")
    monkeypatch.setattr(keychain, "available", lambda: False)
    monkeypatch.setattr(keychain.subprocess, "run", None)
    assert not keychain.has("Ydev Pilot Claude")


@pytest.mark.parametrize(
    "key", ["", "short", 'x" ; delete "yyyy', "with space 12345", "line\nbreak12"]
)
def test_only_a_key_is_stored(chain, key: str) -> None:
    with pytest.raises(ValueError):
        keychain.save("Ydev Pilot Gemini", key)
    assert not chain["runs"]


def test_a_failed_store_is_told(chain, monkeypatch: pytest.MonkeyPatch) -> None:
    failed = subprocess.CompletedProcess([], 1, "", "")
    monkeypatch.setattr(keychain.subprocess, "run", lambda *a, **k: failed)
    with pytest.raises(OSError, match="did not store"):
        keychain.save("Ydev Pilot Gemini", "AIza-pretend_key.123")


def test_the_setup_script_saves_no_key(
    chain, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    import ligar_gemini

    key, path = "AIza-pretend_key.123", tmp_path / "config.toml"
    monkeypatch.setattr("sys.argv", ["ligar_gemini.py"])
    monkeypatch.setattr(ligar_gemini, "config_path", lambda: path)
    monkeypatch.setattr(ligar_gemini, "save_config", lambda c: save_config(c, path))
    monkeypatch.setattr(ligar_gemini.getpass, "getpass", lambda _: key)
    monkeypatch.setattr(ligar_gemini, "testar", lambda config, given: None)
    ligar_gemini.main()

    assert chain["stored"] == {"Ydev Pilot Gemini": key}
    assert key not in path.read_text(encoding="utf-8") + capsys.readouterr().out
    saved = load_config(path)
    assert saved["planner"] == "llm" and saved["approve_all"] is False
    assert saved["listen"]["mode"] == "off" and saved["reply"]["voice"] is False
    assert saved["brain"]["api_key_keychain"] == "Ydev Pilot Gemini"

    # A key that Google refuses is not kept.
    def refuse(config: object, given: str) -> None:
        raise ProviderError("The server rejected the API key.", "invalid", "")

    chain["stored"].clear()
    keychain._known.clear()
    monkeypatch.setattr(ligar_gemini, "testar", refuse)
    with pytest.raises(SystemExit):
        ligar_gemini.main()
    assert not chain["stored"]


def test_a_window_that_fades_away_is_gone_and_not_a_missing_permission() -> None:
    from ydev_pilot.agent.result import CommandFailed, WindowGone

    listed = [Window(1, "Open", "Editor")]

    class Source:
        def windows(self) -> list[Window]:
            return list(listed)

    def no_picture(window: Window) -> Shot:
        listed.clear()
        raise CommandFailed("no picture", "unavailable")

    chosen = only_window.ChosenWindow(Source(), listed[0])  # type: ignore[arg-type]
    with pytest.raises(WindowGone):
        only_window.WindowScreen(chosen, no_picture).capture()


@pytest.mark.parametrize("list_only", [True, False], ids=["suggestions", "dialog"])
def test_a_list_under_the_address_field_does_not_stop_the_typing(start, list_only: bool) -> None:
    """Safari shows its suggestions in a window of its own as soon as the field is clicked."""
    brain = Remote(
        ("type_text", {"text": "gatos", "target": "Address"}),
        ("done", {"summary": "Done"}),
    )
    desk = start(brain)
    pane = desk.pane(1)
    panel = Pane(8, "", app="Calculator", box=(60, 130, 260, 150), pid=1)
    field = Control("textbox", "Address", (20, 40, 200, 30), value="")
    pane.controls = [field]
    pane.focused = field

    raise_ = desk.raise_

    def stays_on_top(raised: Pane) -> None:
        raise_(raised)
        if raised is pane:
            if panel in desk.panes:
                desk.panes.remove(panel)
            desk.panes.insert(0, panel)
            desk.active = panel

    desk.raise_ = stays_on_top
    desk.has_keyboard = lambda window: list_only and window.id == 1
    write = desk.type_text

    def type_text(text: str) -> None:
        if list_only:
            desk.active = pane  # the keys go where the system says
        write(text)

    desk.type_text = type_text
    result, _ = ask("write gatos in the Calculator")
    assert result["ok"] is list_only, result
    assert panel.typed == ""
    if list_only:
        assert field.value == "gatos"
