"""What the person reads about a step of Claude or ChatGPT: what was done, what stopped, and why."""

import queue
from datetime import date, timedelta
from typing import Any

import pytest

from test_blocks import Call, call, cover  # noqa: F401
from test_bridge import Running, running  # noqa: F401
from test_only_window import start  # noqa: F401
from ydev_pilot import diagnostics
from ydev_pilot.agent import result
from ydev_pilot.overlay import causes
from ydev_pilot.overlay.timeline import Entry, Timeline

ALL = [getattr(result, name) for name in (
    "COVERED", "DIALOG", "MENU", "FOCUS", "OUTSIDE_INPUT", "LAYOUT", "APPROVAL", "PERMISSION",
    "UNCONFIRMED", "DRAFT", "RECIPIENT", "HELD",
)]  # fmt: skip


def told(events: Any, locale: str = "pt-BR") -> list[Entry]:
    """The timeline of everything the session has published so far."""
    line = Timeline(locale)
    while True:
        try:
            event = events.get(timeout=0.3)
        except queue.Empty:
            return line.entries
        line.note(event.type, dict(event.data))


def test_a_step_of_an_assistant_is_not_told_as_a_request_of_the_person(
    running: Running,  # noqa: F811
    call: Call,  # noqa: F811
) -> None:
    events = running.session.bus.subscribe()
    assert call("click", target="Seven")["ok"]
    entries = told(events)
    assert (entries[0].kind, entries[0].text) == ("helper", "ChatGPT: clicar Seven")
    assert [(one.text, one.state) for one in entries[1:]] == [
        ("Clicar em Seven", "ok"), ("Terminei", "ok"),
    ]  # fmt: skip


def test_a_covered_window_is_told_once_with_what_helps(running: Running, call: Call) -> None:  # noqa: F811
    cover(running)
    events = running.session.bus.subscribe()
    answer = call("do_steps", steps=[{"do": "click", "target": "Seven"}])
    assert answer["cause"] == "window_covered"
    entries = told(events)
    why = "Outra janela estava por cima do lugar."
    assert sum(why in one.notes for one in entries) == 1
    failed = next(one for one in entries if why in one.notes)
    assert failed.kind == "action" and failed.state == "failed"
    assert failed.notes == [why, "Nada foi feito.", "Tire essa janela da frente."]
    assert (entries[-1].text, entries[-1].state) == ("Parei antes de terminar", "failed")
    assert entries[-1].notes == [f"Parou no passo {answer['failed_step']}"]
    assert "Secret plan" not in str(entries)


def test_a_step_that_never_began_is_explained_at_the_end(running: Running, call: Call) -> None:  # noqa: F811
    events = running.session.bus.subscribe()
    assert not call("look", program="Nowhere")["ok"]
    assert told(events)[-1].notes[0] == "Não achei isso na janela."


@pytest.mark.parametrize("locale", ["pt-BR", "en"])
def test_every_cause_has_its_words(locale: str) -> None:
    for cause in ALL:
        lines = causes.explained({"cause": cause}, locale)
        assert len(lines) == 2 and all(lines), cause
        assert causes.week([{"ok": False, "cause": cause}], 7, locale).count("(1)") == 1


def test_an_unknown_cause_keeps_its_own_words() -> None:
    data = {"code": "needs_user", "cause": "unknown", "state": "uncertain", "error": "Odd thing."}
    assert causes.explained(data, "pt-BR") == [
        "Odd thing.", "Pode ter sido feito. Confira antes de repetir.",
    ]  # fmt: skip
    assert causes.explained({"cause": "menu_open", "error": "Named."}, "en")[0] == "Named."
    # A language without words of its own gets the English ones.
    assert causes.explained({"cause": "menu_open"}, "de") == causes.explained(
        {"cause": "menu_open"}, "en"
    )


@pytest.mark.parametrize(
    ("cause", "text"),
    [("", "Fiz uma pergunta para você"), ("unknown", "Fiz uma pergunta para você"),
     ("pilot_approval", "Fiz uma pergunta para você"), ("menu_open", "Parei antes de terminar")],
)  # fmt: skip
def test_only_a_question_is_called_a_question(cause: str, text: str) -> None:
    line = Timeline("pt-BR")
    line.note("response.done", {"response_id": "r", "status": "asked", "cause": cause})
    assert line.entries[0].text == text


def test_the_week_counts_what_stopped_the_steps() -> None:
    covered = {"ok": False, "cause": "window_covered"}
    steps = [{"ok": True}] * 5 + [covered] * 2 + [{"ok": False, "code": "error"}]
    assert causes.week(steps, 7, "pt-BR") == (
        "Claude e ChatGPT, últimos 7 dias: 5 de 8 passos deram certo. "
        "O que mais parou: janela coberta (2), outro motivo (1)."
    )
    assert "mais parou" not in causes.week([{"ok": True}], 7, "pt-BR")
    assert causes.week([], 7, "pt-BR") == ""


def test_old_steps_are_not_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    now, old = date.today(), date.today() - timedelta(days=8)
    monkeypatch.setattr(
        diagnostics, "read", lambda: [{"day": old.isoformat()}, {"day": now.isoformat()}]
    )
    assert diagnostics.recent() == [{"day": now.isoformat()}]
