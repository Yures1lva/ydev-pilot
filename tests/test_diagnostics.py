"""What is kept about the steps of Claude and ChatGPT, and what is never kept."""

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from test_blocks import Call, call, cover  # noqa: F401
from test_bridge import Running, running  # noqa: F401
from test_only_window import start  # noqa: F401
from ydev_pilot import cli, diagnostics


def test_a_step_leaves_one_line_without_anything_private(running: Running, call: Call) -> None:  # noqa: F811
    assert call("click", target="Seven")["ok"]
    call("click", target="My secret contact")
    call("type_text", text="my secret words")
    look, seven, missing, typed = diagnostics.read()
    assert (look["tool"], look["program"], look["ok"]) == ("look", "Calculator", True)
    assert look["cards"] == 2  # to come in, and to see the window
    assert (seven["tool"], seven["ok"], seven["cards"]) == ("click", True, 0)
    assert seven["client"] == "ChatGPT" and seven["seconds"] >= 0
    assert not missing["ok"] and missing["code"] == "not_found"
    assert typed["tool"] == "type_text"
    kept = diagnostics.path().read_text(encoding="utf-8")
    for private in ("secret", "Seven", "Bank", "9000"):
        assert private not in kept


def test_every_step_of_a_list_has_its_own_line_and_is_told(running: Running, call: Call) -> None:  # noqa: F811
    told: list[dict[str, Any]] = []
    running.runtime.bus.on("progress", lambda **data: told.append(data))
    steps = [{"do": "click", "target": "Seven"}, {"do": "click", "target": "Nowhere"}]
    call("do_steps", steps=[*steps, steps[0]])
    assert [(one["tool"], one["ok"]) for one in diagnostics.read()[1:]] == [
        ("click", True),
        ("click", False),
    ]
    assert told == [
        {"step": 1, "total": 3, "program": "Calculator"},
        {"step": 2, "total": 3, "program": "Calculator"},
    ]


def test_the_cause_and_a_changed_front_are_kept(running: Running, call: Call) -> None:  # noqa: F811
    cover(running)
    assert not call("click", target="Seven")["ok"]
    line = diagnostics.read()[-1]
    assert (line["cause"], line["state"]) == ("window_covered", "not_done")
    assert "Secret plan" not in json.dumps(line)


def test_it_can_be_switched_off(running: Running, call: Call) -> None:  # noqa: F811
    before = len(diagnostics.read())
    running.runtime.config["diagnostics"] = False
    assert call("click", target="Seven")["ok"]
    assert len(diagnostics.read()) == before


def test_a_disk_that_cannot_be_written_stops_no_step(
    running: Running,  # noqa: F811
    call: Call,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("")
    monkeypatch.setattr(diagnostics, "path", lambda: blocked / "below" / "x.jsonl")
    assert call("click", target="Seven")["ok"]


def line(**changes: Any) -> dict[str, Any]:
    return {
        "day": date.today().isoformat(),
        "program": "App",
        "tool": "click",
        "ok": True,
        **changes,
    }


def test_old_and_too_many_lines_go(monkeypatch: pytest.MonkeyPatch) -> None:
    file = diagnostics.path()
    file.parent.mkdir(parents=True)
    old = line(day=(date.today() - timedelta(days=8)).isoformat())
    file.write_text(json.dumps(old) + "\n")
    monkeypatch.setattr(diagnostics, "_written", 0)
    diagnostics._append(line(n=9))
    assert [one["n"] for one in diagnostics.read()] == [9]
    many = [old, *(line(n=n) for n in range(5))]
    file.write_text("".join(json.dumps(one) + "\n" for one in many) + "{broken\n")
    monkeypatch.setattr(diagnostics, "KEEP_LINES", 3)
    monkeypatch.setattr(diagnostics, "_written", 0)
    diagnostics._append(line(n=5))
    assert [one["n"] for one in diagnostics.read()] == [2, 3, 4, 5]


def test_the_command_counts_exports_and_clears(tmp_path: Path) -> None:
    run = CliRunner()
    assert "no step yet" in run.invoke(cli.app, ["diagnostics"]).output
    diagnostics._append(line(seconds=1.0, cards=1))
    diagnostics._append(line(ok=False, cause="window_covered", seconds=3.0, front_changed=True))
    shown = run.invoke(cli.app, ["diagnostics"]).output
    assert "window_covered 1" in shown and "2.00s" in shown
    row = json.loads(run.invoke(cli.app, ["diagnostics", "--json"]).output)["rows"][0]
    assert (row["steps"], row["ok"], row["cards"], row["front_changed"]) == (2, 1, 1, 1)
    target = tmp_path / "out.json"
    assert run.invoke(cli.app, ["diagnostics", "--export", str(target)]).exit_code == 0
    assert len(json.loads(target.read_text())) == 2
    # It never writes over a file that is there.
    assert run.invoke(cli.app, ["diagnostics", "--export", str(target)]).exit_code != 0
    assert "Deleted" in run.invoke(cli.app, ["diagnostics", "--clear"]).output
    assert diagnostics.read() == []


def test_the_command_works_in_a_program_that_has_loaded_nothing_yet() -> None:
    # The import at the top of this file would hide a wrong place in the table of late imports.
    code = (
        "from ydev_pilot import cli\n"
        "late = sorted(cli._LAZY_IMPORTS.items(), key=lambda item: item[1][0] != 'ydev_pilot')\n"
        "for name, _ in late: getattr(cli, name)\n"
    )
    ran = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert ran.returncode == 0, ran.stderr


def test_the_program_on_top_is_kept_here_and_told_to_nobody(running: Running, call: Call) -> None:  # noqa: F811
    pane = cover(running)
    told = call("click", target="Seven")
    assert told["cause"] == "window_covered" and "Editor" not in json.dumps(told)
    running.desk.panes.remove(pane)
    assert call("click", target="Seven")["ok"]
    covered, free = diagnostics.read()[-2:]
    assert (covered["covered_by"], free["covered_by"]) == ("Editor", "")
    assert "Secret" not in json.dumps(covered)
    assert "covered by: Editor 1" in diagnostics.render(diagnostics.summary([covered, free]))
