"""What happened to each step of Claude and ChatGPT, to find out why some of them stop.

One line per step on this computer, for a week. It tells the program, the way, the cause and
whether the front window or the mouse changed. It never holds a text, a title, the name of a
control or conversation, a file path or a picture. Nothing sends it anywhere.
"""

from __future__ import annotations

import hashlib
import json
import math
import secrets
import statistics
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from platformdirs import user_data_dir

from ydev_pilot import __version__

if TYPE_CHECKING:
    from ydev_pilot.api import Runtime

KEEP_DAYS = 7
KEEP_LINES = 2000
#: The file is cleaned at the first step of a run and then after this many.
_CLEAN_EVERY = 200
_started = time.monotonic()
_salt = secrets.token_bytes(16)
_lock = threading.Lock()
_questions = 0
_covering = ""
_written = 0


def path() -> Path:
    return Path(user_data_dir("ydev-pilot")) / "diagnostics.jsonl"


def asked() -> None:
    """A card of Ydev Pilot came up. Cards of Claude, ChatGPT or macOS are not seen here."""
    global _questions
    _questions += 1


def covered(program: str) -> None:
    """This program lay on the control. It stays here: no assistant is told the name."""
    global _covering
    _covering = program or "?"


def _window(runtime: Runtime) -> tuple[str, str]:
    """The program in front, and a name for its window that means nothing after this run."""
    with suppress(Exception):
        if (window := runtime.windows.target()) is not None:
            text = f"{window.pid} {window.id}".encode()
            return window.app, hashlib.blake2b(text, key=_salt, digest_size=4).hexdigest()
    return "", ""


def _pointer(runtime: Runtime) -> tuple[int, int] | None:
    with suppress(Exception):
        backend: Any = getattr(runtime._actuator, "backend", None)
        if backend is not None:
            x, y = backend.position()
            return int(x), int(y)
    return None


@contextmanager
def step(
    runtime: Runtime, client: str, tool: str
) -> Iterator[Callable[[dict[str, Any], str], None]]:
    """Watch one step. Give its answer and its program to what this yields."""
    global _covering
    if not runtime.config.get("diagnostics", True) or runtime.config.get("dry_run"):
        yield lambda answer, program: None
        return
    _covering = ""
    began, questions = time.monotonic(), _questions
    front, mouse = _window(runtime), _pointer(runtime)
    ended: dict[str, Any] = {}

    def end(answer: dict[str, Any], program: str) -> None:
        ended.update(
            program=program,
            ok=bool(answer.get("ok")),
            **{key: str(answer.get(key) or "") for key in ("code", "cause", "state", "how")},
        )

    try:
        yield end
    finally:
        after, moved = _window(runtime), _pointer(runtime)
        _append(
            {
                "day": date.today().isoformat(),
                "at": round(began - _started, 1),
                "version": __version__,
                "client": client,
                "tool": tool,
                **(ended or {"ok": False, "code": "error"}),
                "covered_by": _covering,
                "window": after[1],
                "front_changed": front != after,
                "front_before": front[0],
                "front_after": after[0],
                "pointer_px": round(math.dist(mouse, moved)) if mouse and moved else None,
                "cards": _questions - questions,
                "seconds": round(time.monotonic() - began, 2),
            }
        )


def _append(record: dict[str, Any]) -> None:
    """Add a line, and drop what is too old. A full or read-only disk must not stop a step."""
    global _written
    with _lock, suppress(OSError):
        file = path()
        file.parent.mkdir(parents=True, exist_ok=True)
        if _written % _CLEAN_EVERY == 0:
            _clean(file)
        _written += 1
        with file.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")


def _clean(file: Path) -> None:
    lines = read()
    kept = [line for line in lines if line["day"] >= _oldest()][-KEEP_LINES:]
    if len(kept) < len(lines):
        fresh = file.with_suffix(".new")
        fresh.write_text("".join(json.dumps(one) + "\n" for one in kept), encoding="utf-8")
        fresh.replace(file)


def _oldest() -> str:
    return (date.today() - timedelta(days=KEEP_DAYS)).isoformat()


def read() -> list[dict[str, Any]]:
    """The kept steps, oldest first. A damaged line is skipped."""
    try:
        lines = path().read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []
    found = []
    for line in lines:
        with suppress(ValueError):
            record = json.loads(line)
            if isinstance(record, dict) and isinstance(record.get("day"), str):
                found.append(record)
    return found


def recent() -> list[dict[str, Any]]:
    """The kept steps that are not too old. Old lines stay in the file until the next step."""
    return [one for one in read() if one["day"] >= _oldest()]


def clear() -> bool:
    """Delete what is kept. Returns whether there was something."""
    with _lock:
        try:
            path().unlink()
        except FileNotFoundError:
            return False
    return True


def summary(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """The numbers per program and tool, the most used first."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for one in steps:
        groups.setdefault((str(one.get("program") or "?"), str(one.get("tool"))), []).append(one)
    rows = [
        {
            "program": program,
            "tool": tool,
            "steps": len(group),
            "ok": sum(bool(one.get("ok")) for one in group),
            "uncertain": sum(one.get("state") in {"uncertain", "partial"} for one in group),
            "front_changed": sum(bool(one.get("front_changed")) for one in group),
            "pointer_moved": sum(bool(one.get("pointer_px")) for one in group),
            "cards": sum(int(one.get("cards") or 0) for one in group),
            "median_seconds": round(
                statistics.median(float(one.get("seconds") or 0) for one in group), 2
            ),
            "causes": dict(
                Counter(
                    str(one.get("cause") or one.get("code") or "unknown")
                    for one in group
                    if not one.get("ok")
                ).most_common()
            ),
            "covered_by": dict(
                Counter(str(one["covered_by"]) for one in group if one.get("covered_by"))
                .most_common()
            ),
        }
        for (program, tool), group in groups.items()
    ]
    return {"steps": len(steps), "rows": sorted(rows, key=lambda row: -int(str(row["steps"])))}


def render(numbers: dict[str, Any]) -> str:
    """The summary as text."""
    lines = [f"{numbers['steps']} steps of Claude and ChatGPT in the last {KEEP_DAYS} days", ""]
    lines.append(
        f"{'program':<18}{'tool':<12}{'ok':>9}{'front':>7}{'mouse':>7}{'cards':>7}{'median':>9}"
    )
    for row in numbers["rows"]:
        lines.append(
            f"{row['program'][:17]:<18}{row['tool']:<12}{row['ok']:>4}/{row['steps']:<4}"
            f"{row['front_changed']:>7}{row['pointer_moved']:>7}{row['cards']:>7}"
            f"{row['median_seconds']:>8.2f}s"
        )
        if row["causes"]:
            told = ", ".join(f"{cause} {count}" for cause, count in row["causes"].items())
            lines.append(f"  stopped by: {told}")
        if row["covered_by"]:
            told = ", ".join(f"{name} {count}" for name, count in row["covered_by"].items())
            lines.append(f"  covered by: {told}")
    lines += ["", "front: the window in front changed. mouse: the pointer moved, by anybody."]
    return "\n".join(lines)
