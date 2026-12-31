"""Questions in Portuguese: everything the program can ask is known, and nothing of it gets lost."""

import re
from pathlib import Path
from typing import Any

import pytest

from test_approve_all import COMMANDS, Person, make, opened  # noqa: F401
from ydev_pilot import api
from ydev_pilot.agent.commands import Command
from ydev_pilot.questions import REASONS_PT, localized
from ydev_pilot.safety import policy

_ENGLISH = re.compile(r"\b(?:the|into|press|until|view|times|steps|with|this|can|to)\b", re.I)


@pytest.mark.parametrize("command", COMMANDS, ids=str)
def test_every_question_of_the_executor_is_translated(
    command: Command, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: Any  # noqa: F811
) -> None:
    person = Person(make(tmp_path, monkeypatch), lambda prompt: True)
    with api._with_task_confirmer(person):
        api._executor().run(command)

    assert person.asked
    for question in person.asked:
        shown = localized(question, "pt-BR")
        assert shown != question and not _ENGLISH.search(shown), shown


def test_every_reason_of_the_policy_is_translated() -> None:
    source = Path(policy.__file__).read_text(encoding="utf-8")
    reasons = set(re.findall(r'"((?:This|The text|Keys in|Only you)\b[^"]*\.)"', source))
    assert len(reasons) > 15
    assert reasons == set(REASONS_PT)


@pytest.mark.parametrize(
    ("question", "shown"),
    [
        ('Click "OK" in Letter?', 'Clicar em "OK" em Letter?'),
        (
            'Click "Send" in Letter? This sends something to other people.',
            'Clicar em "Send" em Letter? Isso envia algo para outras pessoas.',
        ),
        (
            'Forward to "Ana" in WhatsApp?',
            'Encaminhar para "Ana" em WhatsApp?',
        ),
        ("Forward to everyone marked in WhatsApp?", "Encaminhar a todos os marcados em WhatsApp?"),
        ("Go back in Safari with Cmd+[?", "Voltar em Safari com Cmd+[?"),
        ("Press Enter in the window?", "Apertar Enter em a janela?"),
        ("Scroll down 5 steps in Notes?", "Rolar para baixo 5 passos em Notes?"),
        ('Change Volume to "20"?', 'Mudar Volume para "20"?'),
        (
            'Click "Cut" in Notes (this opens the menu again first)?',
            'Clicar em "Cut" em Notes (antes, abre o menu de novo)?',
        ),
        ("Something nobody knows?", "Something nobody knows?"),
        ("No question at all", "No question at all"),
    ],
)
def test_wording(question: str, shown: str) -> None:
    assert localized(question, "pt-BR") == shown.replace("em a janela", "na janela")
    assert localized(question, "en") == question


@pytest.mark.parametrize(
    "text",
    [
        'a" into b? This can cost money.',
        "two\nlines? yes",
        "{0} {} %s",
        "rm -rf /? This runs the selected file.",
    ],
)
def test_the_text_to_type_stays_word_for_word(text: str) -> None:
    assert text in localized(f'Type "{text}" into Subject?', "pt-BR")
    assert text in localized(f'Change Subject to "{text}"?', "pt")
