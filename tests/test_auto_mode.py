"""The auto mode asks nothing but the few things that cannot be undone, and starts turned off."""

import json
from pathlib import Path
from typing import Any

import pytest

from fake_desktop import Clock, Pane
from test_bridge import running, use  # noqa: F401
from test_only_window import Remote, ask, calculator, display, start  # noqa: F401
from ydev_pilot import api
from ydev_pilot.actions import installed
from ydev_pilot.agent.executor import Executor
from ydev_pilot.config import profile_config
from ydev_pilot.safety.policy import SafetyPolicy

SUM = "faça 15+45 na calculadora"


def keys() -> Remote:
    steps = [("click", {"target": key}) for key in "15+45="]
    return Remote(*steps, ("done", {"summary": "60"}))


def test_it_is_off_until_the_person_turns_it_on() -> None:
    assert profile_config("balanced")["auto"] is False


@pytest.mark.parametrize("approve_all", [False, True])
def test_a_sum_without_any_card(start, approve_all: bool) -> None:  # noqa: F811
    desk = start(keys(), approve_all=approve_all)
    pane = calculator()
    desk.panes[:] = [pane]
    desk.active = pane
    api._get_runtime().config["auto"] = True
    result, asked = ask(SUM)
    assert result["ok"], result
    assert (display(pane), asked) == ("60", [])


def test_a_password_manager_still_asks(start) -> None:  # noqa: F811
    desk = start(Remote())
    desk.panes[:] = [Pane(1, "Vault", app="1Password")]
    desk.active = desk.panes[0]
    api._get_runtime().config["auto"] = True
    result, asked = ask("arrume isso no 1password", lambda _: False)
    assert len(asked) == 1 and asked[0].startswith("Show 1Password")
    assert result["code"] == "declined"


def test_another_assistant_needs_no_card_and_off_brings_them_back(running: Any) -> None:  # noqa: F811
    running.runtime.config["auto"] = True
    assert use(running, ("look", {"program": "Calculator"}))[0][0]["ok"]
    assert running.asked == []
    running.runtime.config["auto"] = False
    use(running, ("look", {"program": "Calculator"}))
    assert running.asked[0].startswith("Let Claude use this computer")


def test_only_money_and_passwords_ask_and_off_counts_at_once() -> None:
    state = {"auto": True}
    policy = SafetyPolicy(auto=lambda: state["auto"])
    assert policy.judge("press", name="Delete", role="button").risky
    assert not policy.judge("press", name="Delete", role="button").confirmation_required
    assert policy.judge("press", name="Pay now", role="button").confirmation_required
    state["auto"] = False
    assert policy.judge("press", name="Delete", role="button").confirmation_required


@pytest.fixture
def apps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    import plistlib

    for name, translated in (("Calculator", "Calculadora"), ("Notes", "Notas")):
        folder = tmp_path / f"{name}.app/Contents/Resources"
        folder.mkdir(parents=True)
        table = {"pt_BR": {"CFBundleDisplayName": translated}}
        (folder / "InfoPlist.loctable").write_bytes(plistlib.dumps(table))
    (tmp_path / "Google Chrome.app").mkdir()
    monkeypatch.setattr(installed, "_FOLDERS", (str(tmp_path),))
    monkeypatch.setattr(installed.sys, "platform", "darwin")
    installed.programs.cache_clear()
    yield tmp_path
    installed.programs.cache_clear()


@pytest.mark.parametrize(
    ("request_text", "name"),
    [
        (SUM, "Calculadora"),
        ("Abre o Notas", "Notas"),
        ("abre o chrome", "Chrome"),
        ("open the calculator", "Calculator"),
        ("clica em Notas", None),
        ("clica no Notas", None),
        ("o que tem nas minhas notas", None),
        ("arruma isso", None),
    ],
)
def test_the_program_that_a_request_names(apps: Path, request_text: str, name: str | None) -> None:
    assert installed.named_in(request_text) == name


def test_a_translated_name_leads_to_the_program(apps: Path) -> None:
    assert installed.path_of("calculadora") == str(apps / "Calculator.app")
    assert installed.path_of("nada") is None


def test_a_chat_about_the_calculator_is_not_the_calculator(apps: Path) -> None:
    from ydev_pilot.agent.targets import window_named
    from ydev_pilot.perception.windows import Window

    chat = Window(1, "Calcular 48 + 27 na Calculadora", app="Chrome")
    same = Window(2, "Calculadora", app="Chrome")
    program = Window(3, "Calculadora", app="Calculadora")
    unknown = Window(4, "Conta - Calculadora", app="Outro")
    assert window_named("Calculadora", [chat, same]) is None
    assert window_named("Calculadora", [chat, same, program]) == program
    assert window_named("Calculadora", [chat, unknown]) == unknown


@pytest.mark.parametrize("others", [False, True])
def test_a_closed_program_is_opened_before_anybody_looks(
    start,  # noqa: F811
    apps: Path,
    monkeypatch: pytest.MonkeyPatch,
    others: bool,
) -> None:
    brain = keys()
    desk = start(brain, approve_all=False)
    pane, bank = calculator(), Pane(9, "Bank balance 9000", app="BankApp")
    desk.panes[:] = [bank] if others else []
    desk.active = bank if others else None
    opened: list[str] = []

    def open_target(what: str) -> None:
        opened.append(what)
        desk.panes.insert(0, pane)
        desk.active = pane

    defaults = Executor.__init__.__kwdefaults__
    assert defaults and "launch" in defaults
    monkeypatch.setitem(defaults, "launch", open_target)
    result, asked = ask(SUM)
    assert result["ok"], result
    assert display(pane) == "60"
    assert opened == ["Calculadora"]
    assert asked == ["Show Calculadora to Google until Ydev Pilot closes?"]
    assert "Bank" not in brain.text()


@pytest.mark.parametrize("delay", [0.3, 1.5, 6.0, None])
def test_it_waits_for_the_window_of_a_program_that_starts_slowly(
    start,  # noqa: F811
    apps: Path,
    monkeypatch: pytest.MonkeyPatch,
    delay: float | None,
) -> None:
    """macOS draws something at once, and the window itself comes later."""
    brain = keys()
    desk = start(brain, approve_all=False)
    clock, pane = Clock(monkeypatch), calculator()
    api._get_runtime().config["auto"] = True
    desk.panes[:], desk.active = [], None

    def arrive() -> None:
        desk.panes.insert(0, pane)
        desk.active = pane

    def open_target(what: str) -> None:
        desk.panes.append(Pane(7, "", app="Dock", launcher=True))
        if delay is not None:
            clock.after(delay, arrive)

    monkeypatch.setitem(Executor.__init__.__kwdefaults__, "launch", open_target)
    result, asked = ask(SUM)
    assert asked == []
    if delay is None:
        assert result["code"] == "not_found" and "no window of it came up" in result["error"]
        assert brain.sent == []
    else:
        assert result["ok"], result
        assert display(pane) == "60"


def test_an_old_result_on_the_screen_is_not_taken_for_the_answer(start) -> None:  # noqa: F811
    """The model believes that the sum is there already. It hears that nothing was done so far."""
    steps = [("click", {"target": key}) for key in "15+45="]
    brain = Remote(("done", {"summary": "60"}), *steps, ("done", {"summary": "60"}))
    desk = start(brain, approve_all=False)
    pane = calculator()
    desk.panes[:], desk.active = [pane], pane
    api._get_runtime().config["auto"] = True
    result, _ = ask(SUM)
    assert result["ok"], result
    assert display(pane) == "60"
    told = json.dumps(brain.sent[1][0])
    assert "You have done nothing yet" in told
    assert "All of these are done" not in told
    assert "All of these are done" in json.dumps(brain.sent[2][0])
