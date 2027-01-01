"""Notices in Portuguese: everything a step can tell is known, and no name in it changes."""

import ast
import re
import threading
from pathlib import Path
from typing import Any

import pytest

from test_blocks import Call, call, cover  # noqa: F401
from test_bridge import Running, running  # noqa: F401
from test_only_window import start  # noqa: F401
from ydev_pilot.notices import _PATTERNS_PT, localized

SOURCE = Path(__file__).parents[1] / "src" / "ydev_pilot"
#: Where the things that a person is told about a step come from.
FILES = ("agent/executor.py", "agent/finder.py", "agent/result.py", "agent/scope.py",
         "perception/only_window.py", "safety/killswitch.py")  # fmt: skip
CALLS = {"CommandFailed", "WindowGone", "StepResult", "AgentResult", "_unproven",
         "StoppedError", "PausedError"}  # fmt: skip
#: Texts that wait in one of these until they are told.
KEPT = {"done", "error", "summary"}
#: What a name in braces stands for, where the program and not the screen gives the word.
WORDS = {
    "_covering(top)": "Mail", "verb": "click", "verb.lower()": "click", "action": "close",
    "_on(state)": "on", "_on(not state)": "off", "direction": "down", "_quoted(text)": '"abc"',
    "_quoted(old)": '"abc"', "_quoted(new)": '"abc"',
    "where": "Zzz", "times": " 3 times", "len(found)": "3", "len(rows)": "3",
    "action.capitalize().rstrip('e')": "Clos",
    "reading.ordinal": "4", "self.limit": "5", "end": "to the top", "what": "The key",
}  # fmt: skip
#: These are for whoever starts the program from a terminal, or only on Windows.
SKIPPED = ("runs with administrator rights", "PowerShell", "It is not a screen command",
           "Only the Mac can photograph", "Use a local model on this computer",
           "An app name is required", "max_actions must not")  # fmt: skip
_ENGLISH = re.compile(
    r"\b(?:the|into|was|were|is|not|nothing|window|with|this|did|could|would|and|your)\b", re.I
)


def spelled(node: ast.AST) -> list[str]:
    """The texts an argument can be, with a word in every pair of braces."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.IfExp):
        return spelled(node.body) + spelled(node.orelse)
    if isinstance(node, ast.BoolOp):
        return [text for value in node.values for text in spelled(value)]
    if isinstance(node, ast.JoinedStr):
        text = ""
        for part in node.values:
            if isinstance(part, ast.Constant):
                text += str(part.value)
            elif isinstance(part, ast.FormattedValue):
                inner = ast.unparse(part.value)
                text += "7" if part.format_spec else WORDS.get(inner, "Zzz")
        return [text]
    return []


def told() -> list[str]:
    found: set[str] = set()
    for file in FILES:
        for node in ast.walk(ast.parse((SOURCE / file).read_text(encoding="utf-8"))):
            if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") in KEPT:
                found.update(spelled(node.value))
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in CALLS:
                values = [*node.args, *(k.value for k in node.keywords if k.arg != "code")]
                found.update(text for value in values for text in spelled(value))
    return sorted(t for t in found if " " in t and not any(s in t for s in SKIPPED))


@pytest.mark.parametrize("text", told())
def test_every_notice_of_a_step_is_translated(text: str) -> None:
    if text.startswith(("Went", "Would go", "I could not go", "I see no Zzz")):
        text = text.replace("Zzz", "back", 1)
    # A place comes with its own "in", and a verb with a capital letter.
    text = text.replace("downZzz", "down in Zzz").replace("topZzz", "top in Zzz")
    text = re.sub(r"^clicked ", "Clicked ", text)
    text = re.sub(r"pened The key", "pened Zzz", text)
    shown = localized(text, "pt-BR")
    assert shown != text and not _ENGLISH.search(shown), shown


@pytest.mark.parametrize(
    "text",
    ["Looked at Mail.", "Mail is open.", "Did all 3 steps.", "Did 1 of 3 steps, then stopped.",
     "The person said no, so nothing was done.", "The person said no, so it was not sent again.",
     "The person paused Ydev Pilot, so nothing was done.", "There is no window to work in.",
     "There is no such file, so nothing was done.", "That program has no open window.",
     "The window has closed.", "Mail has opened a dialog, so nothing was done.",
     "The program has opened a dialog, so nothing was done.",
     "The last try of this same step may have worked, so it was not repeated.",
     "Nobody answered the card in time, so nothing more was done."],
)  # fmt: skip
def test_what_stops_an_assistant_is_translated(text: str) -> None:
    shown = localized(text, "pt-BR")
    assert shown != text and not _ENGLISH.search(shown), shown


def test_the_source_is_really_read() -> None:
    assert len(told()) > 100


@pytest.mark.parametrize("pattern, form", _PATTERNS_PT, ids=lambda v: None)
def test_no_part_gets_lost(pattern: re.Pattern[str], form: str) -> None:
    assert pattern.groups == len(re.findall(r"\{\}|<>", form)), pattern.pattern


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("A menu is open, so I did not click Mostrar escolha. The click would only close the "
         "menu, or choose something else in it.",
         "Há um menu aberto, então não cliquei em Mostrar escolha. O clique só fecharia o menu "
         "ou escolheria outra opção."),
        ("Clicked Send.", "Cliquei em Send."),
        ("Send is greyed out, so it cannot be used right now.",
         "Send está desativado e não pode ser usado agora."),
        ("I clicked Mute, but I cannot see that it is on now.",
         "Cliquei em Mute, mas não vejo que está ligado agora."),
        ("Mute is on now.", "Mute agora está ligado."),
        # Full stops in names, and several sentences
        ('Clicked Dr. Ana. Typed "Oi. Clicked it." into Msg. Ana.',
         'Cliquei em Dr. Ana. Digitei "Oi. Clicked it." em Msg. Ana.'),
        ('Typed "The person said no" into Chat.', 'Digitei "The person said no" em Chat.'),
        ("I could not find Zâmbia in the window.", "Não achei Zâmbia na janela."),
        ("Nothing on the screen looks like it. Done before that: Clicked A. Pressed Enter.",
         "Nada na tela se parece com isso. Antes disso: Cliquei em A. Apertei Enter."),
        ("I can see these there: OK. Out of sight further down: Send, End.",
         "Lá eu vejo: OK. Mais abaixo, fora da vista: Send, End."),
        ("Stopped before repeating click; the screen was checked again.",
         "Parei para não repetir a mesma ação."),
        ("Pressed Tab 3 times.", "Apertei Tab 3 vezes."),
        ("Scrolled down in up.", "Rolei para baixo em up."),
        ("Wi-Fi is on now.", "Wi-Fi agora está ligado."),
        ("Task stopped", "Tarefa parada."),
        ("The limit of the API key at https://a.example/v1 is used up for now: You exceeded it. "
         "Check https://b.example/limits. \n* Quota exceeded, limit: 15, model: x",
         "O limite da chave acabou por enquanto."),
        ("Another window covers Seven, so I did not double-click.",
         "Outra janela está sobre Seven, então não fiz nada."),
    ],
)  # fmt: skip
def test_wording(text: str, shown: str) -> None:
    assert localized(text, "pt-BR") == localized(text, "pt_BR") == shown
    assert localized(text, "en") == localized(text, "") == localized(text, "de") == text


@pytest.mark.parametrize(
    "text",
    ["O total é 42. Tudo certo.", "The total is 42.", "Clicked A. Some words nobody knows",
     "", "Clicked it. " * 60 + "Clicked it."],
)  # fmt: skip
def test_what_is_not_known_stays_as_it_is(text: str) -> None:
    assert localized(text, "pt-BR") == text


def test_a_long_text_ends_quickly() -> None:
    done = threading.Event()
    text = " ".join(["Clicked a. b."] * 19) + " strange"
    threading.Thread(target=lambda: (localized(text, "pt"), done.set()), daemon=True).start()
    assert done.wait(5)


def test_the_bar_is_portuguese_and_the_assistant_still_gets_english(
    running: Running,  # noqa: F811
    call: Call,  # noqa: F811
) -> None:
    running.session.language = "pt-BR"
    events = running.session.bus.subscribe()
    cover(running)
    answer = call("click", target="Seven")
    assert "so I did not click" in answer["error"] and "try again" in answer["fix"]
    shown: dict[str, Any] = {}
    while not shown:
        event = events.get(timeout=2)
        if event.type == "response.text.done":
            shown = dict(event.data)
    # Without the advice, which is meant for the assistant.
    assert shown["text"].endswith("está sobre Seven, então não fiz nada. O clique iria para a "
                                  "janela errada.")  # fmt: skip


def test_the_advice_for_an_assistant_is_not_shown(running: Running, call: Call) -> None:  # noqa: F811
    running.session.language = "pt-BR"
    events = running.session.bus.subscribe()
    assert call("click", target="Nowhere")["fix"]
    while (event := events.get(timeout=2)).type != "response.text.done":
        pass
    assert event.data["text"].startswith("Não achei Nowhere em")
    assert "Use o nome" not in event.data["text"]
