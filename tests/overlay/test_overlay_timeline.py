"""The timeline tells what was asked, allowed and done, and keeps secrets out."""

import sys
import threading
from pathlib import Path
from typing import Any

import pytest
from test_overlay_app import make_app

from conftest import wait_for  # same directory, placed on sys.path by pytest
from ydev_pilot.overlay.timeline import MOST_ENTRIES, Timeline, TimelinePanel, label_in

OPTIONS = ["Allow", "Deny"]


def asked(line: Timeline, prompt: str, choice: str | None = None, response: str = "r1") -> None:
    line.note("confirm.request", {"response_id": response, "prompt": prompt, "options": OPTIONS})
    if choice is not None:
        line.note("confirm.closed", {"response_id": response, "choice": choice})


def started(line: Timeline, label: str = "Click Send", number: str = "c1") -> None:
    line.note("computer.commands", {"response_id": "r1", "commands": [{"id": number,
                                                                    "label": label}]})  # fmt: skip


def ended(line: Timeline, ok: bool, error: str = "", number: str = "c1") -> None:
    result = {"id": number, "ok": ok, "error": error}
    line.note("computer.command.results", {"response_id": "r1", "results": [result]})


def test_an_allowed_action_from_the_request_to_the_end() -> None:
    line = Timeline("pt-BR")
    line.note("input_text", {"text": "envia a mensagem"})
    started(line)
    assert (line.entries[1].text, line.entries[1].state) == ("Clicar em Send", "running")
    asked(line, 'Click "Send" in Mail? This sends something to other people.')
    entry = line.entries[1]
    assert (entry.text, entry.state) == ('Clicar em "Send" em Mail', "waiting")
    line.note("confirm.closed", {"response_id": "r1", "choice": "Allow"})
    assert entry.state == "running"
    ended(line, True)
    line.note("response.done", {"response_id": "r1", "status": "completed"})
    assert entry.state == "ok"
    assert entry.notes == ["Isso envia algo para outras pessoas.", "Você permitiu"]
    assert [(e.kind, e.text) for e in line.entries] == [
        ("you", "envia a mensagem"), ("action", 'Clicar em "Send" em Mail'), ("end", "Terminei"),
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("choice", "note"),
    [("Deny", "Você negou"), ("", "Sem resposta, então vale como não")],
)
def test_a_no_and_no_answer_are_told_apart(choice: str, note: str) -> None:
    line = Timeline("pt-BR")
    started(line)
    asked(line, 'Click "Send" in Mail?', choice)
    ended(line, False, "You said no, so nothing was done.")
    assert line.entries[0].state == "denied" and line.entries[0].notes == [note]


def test_two_questions_of_one_action_both_stay() -> None:
    line = Timeline("en")
    started(line, "Search cats")
    asked(line, 'Search for "cats" in Safari and press Enter?', "Allow")
    asked(line, "Send the search in Safari?", "Deny")
    ended(line, False, "You said no")
    entry = line.entries[0]
    assert entry.text == 'Search for "cats" in Safari and press Enter'
    assert entry.notes == ["You allowed it", "Send the search in Safari", "You said no"]
    assert entry.state == "denied"


def test_a_failure_says_why_and_a_stop_leaves_nothing_open() -> None:
    line = Timeline("en")
    started(line)
    ended(line, False, "Mail covers Send, so I did not click.")
    assert line.entries[0].state == "failed"
    assert line.entries[0].notes == ["Mail covers Send, so I did not click."]
    started(line, number="c2")
    line.note("response.done", {"response_id": "r1", "status": "cancelled"})
    assert [entry.state for entry in line.entries] == ["failed", "stopped", "stopped"]


@pytest.mark.parametrize(
    "question",
    [
        'Type "hunter2 "quoted"" into Password? This types into a field for a password or a '
        "payment.",
        'Change Card to "hunter2"? The text contains the number of a payment card.',
    ],
)
def test_a_secret_does_not_stay_on_the_screen(question: str) -> None:
    line = Timeline("pt-BR")
    asked(line, question, "Allow")
    said = line.entries[0].text + "".join(line.entries[0].notes)
    assert "hunter2" not in said and "quoted" not in said and "[escondido]" in said


def test_labels_and_the_length_of_a_long_day() -> None:
    assert label_in("Press ctrl+c", "pt-BR") == "Apertar ctrl+c"
    assert label_in("Press ctrl+c", "en") == "Press ctrl+c"
    assert label_in("Unheard of", "pt-BR") == "Unheard of"
    line = Timeline("en")
    for number in range(MOST_ENTRIES + 20):
        line.note("input_text", {"text": str(number)})
    assert len(line.entries) == MOST_ENTRIES and line.entries[-1].text == str(MOST_ENTRIES + 19)


def test_the_panel_follows_the_events_and_the_button_opens_it(qapp, backdrop, pump) -> None:
    app, session = make_app(backdrop)
    panel = app.timeline_panel
    assert not panel.isVisible()  # only the person opens it
    app.pill._timeline.click()
    assert panel.isVisible() and panel._empty.isVisible()

    text = "<b>open</b> " + "x" * 200
    session.emit("input_text", item_id="i1", text=text)
    wait_for(lambda: len(panel.rows) == 1, pump, "the entry was not shown")
    # Markup is shown as it is, and long words do not make the panel wider.
    assert text in panel.rows[0].what.text().replace("\u200b", "")
    assert panel.scroll.widget().minimumSizeHint().width() <= panel.scroll.width()

    for number in range(30):
        session.emit("input_text", item_id="i1", text=f"request {number}")
    bar = panel.scroll.verticalScrollBar()
    wait_for(lambda: len(panel.rows) == 31 and bar.maximum() > 0 and bar.value() == bar.maximum(),
             pump, "the newest entry was not in view")  # fmt: skip
    bar.setValue(0)
    session.emit("input_text", item_id="i1", text="one more")
    wait_for(lambda: len(panel.rows) == 32, pump, "the entry was not shown")
    pump(0.05)
    assert bar.value() == 0  # whoever reads further up stays there

    app.pill._timeline.click()
    assert not panel.isVisible()
    app.tray.timeline_action.trigger()
    assert panel.isVisible()
    app.close()
    assert not panel.isVisible()


def test_the_empty_panel_says_so(qapp) -> None:
    panel = TimelinePanel(Timeline("pt-BR"))
    panel.toggle()
    assert panel._empty.text() == "Nada ainda. Tudo o que eu fizer aparece aqui."
    panel.close_button.click()
    assert not panel.isVisible()


@pytest.mark.parametrize("choice", OPTIONS)
def test_the_events_of_a_real_task_make_a_full_timeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    """The real executor on a simulated desktop, so the order of the events is the true one."""
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_approve_all import make
    from ydev_pilot import api
    from ydev_pilot.session.backend import LocalBackend

    make(tmp_path, monkeypatch)
    line = Timeline("pt-BR")
    names = {"command": ("computer.commands", "commands"),
             "result": ("computer.command.results", "results")}  # fmt: skip

    def emit(kind: str, data: dict[str, Any]) -> None:
        if kind in names:
            event, field = names[kind]
            line.note(event, {"response_id": "r1", field: [data]})

    def confirm(prompt: str, options: list[str]) -> str:
        asked(line, prompt, choice)
        return choice

    backend = LocalBackend(api._get_runtime())
    backend.run("click OK", "act", [], emit, confirm, threading.Event())
    assert [entry.text for entry in line.entries] == ['Clicar em "OK" em Letter']
    allowed = choice == "Allow"
    assert line.entries[0].state == ("ok" if allowed else "denied")
    assert line.entries[0].notes == ["Você permitiu" if allowed else "Você negou"]
    sys.modules.pop("test_approve_all", None)
