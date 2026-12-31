"""Lets another assistant, such as Claude or ChatGPT, use the Ydev Pilot that is already open.

Every call becomes a request of the live session, next to those of the person: one at a time, with
the same arrows, cards, safety rules and stop key. The other assistant sees one window, and only
after the person allowed it. It never gets the whole screen, the microphone or field values.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import secrets
import sys
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ydev_pilot import __version__, diagnostics
from ydev_pilot.perception.windows import dialog_over, only_floats

if TYPE_CHECKING:
    from ydev_pilot.agent.executor import Executor, StepResult
    from ydev_pilot.api import Runtime
    from ydev_pilot.perception.only_window import ChosenWindow
    from ydev_pilot.perception.windows import Window
    from ydev_pilot.session.duplex import DuplexSession

Send = Callable[[dict[str, Any]], None]
_NAMES = {"claude": "Claude", "chatgpt": "ChatGPT", "openai": "ChatGPT", "codex": "ChatGPT"}
_PICTURE = 1280
#: What one list of steps may hold. Nothing in it needs a new picture first.
_IN_STEPS = ("open", "click", "type_text", "press_keys", "scroll", "drag", "choose_file")
_MOST_STEPS = 40
#: Tools that only look. They need no mouse, and they go on while the person has paused the rest.
_READS = {"look", "point"}
_ENTER = {"enter", "return"}
#: How long a program may take to show what comes after a window that closed, and its last frame.
_NEXT_S = 1.5
#: How long the window for a file may take to come up after the click that asks for it.
_PANEL_S = 5.0


@dataclass
class _Doubt:
    """A step that may have worked. looked: seen since then. sends: it can reach other people."""

    sends: bool
    looked: bool = False


def viewer_name(client: str) -> str:
    """The name on the cards. The client chooses it, so it can hold nothing but a short name."""
    folded = client.casefold()
    for known, name in _NAMES.items():
        if known in folded:
            return name
    letters = "".join(
        sign for sign in unicodedata.normalize("NFKC", client) if sign.isalnum() or sign in " -_."
    )
    return " ".join(letters.split())[:30].strip() or "another assistant"


class Outside:
    """What the other assistants may do in one running Ydev Pilot."""

    def __init__(self, runtime: Runtime, session: DuplexSession) -> None:
        self._runtime, self._session = runtime, session
        self._known: set[str] = set()
        #: The window each assistant works in, and the size of the picture it saw last.
        self._windows: dict[str, ChosenWindow] = {}
        self._pictures: dict[str, tuple[int, int]] = {}
        #: The window to go back to when a dialog on top of it is done.
        self._behind: dict[str, ChosenWindow] = {}
        #: Steps without a sure end, under a keyed digest, so that no text is kept anywhere.
        self._doubts: dict[str, dict[str, _Doubt]] = {}
        self._salt = secrets.token_bytes(16)
        #: Assistants whose last step closed a menu or a window. What follows takes a moment.
        self._closing: set[str] = set()

    def call(
        self,
        client: str,
        tool: str,
        arguments: dict[str, Any],
        send: Send = lambda message: None,
        gone: Callable[[], bool] = lambda: False,
    ) -> dict[str, Any]:
        """Do one call and wait for its end. gone tells that nobody waits for it any more."""
        viewer = viewer_name(client)
        work = {
            "look": self._look, "open": self._open, "click": self._click, "type_text": self._type,
            "press_keys": self._press, "scroll": self._scroll, "point": self._point,
            "do_steps": self._do_steps, "drag": self._drag, "choose_file": self._choose_file,
        }.get(tool)  # fmt: skip
        if tool == "status":
            return self._status(viewer)
        if work is None:
            return _error("There is no such tool.", "invalid")
        if self._runtime.stop.held and tool not in _READS:
            return _held()

        def run() -> dict[str, Any]:
            from ydev_pilot import api

            def enter() -> dict[str, Any]:
                self._let_in(viewer)
                # Reading needs no mouse, so the person may move theirs meanwhile.
                with api._watch_takeover(self._runtime, "show" if tool in _READS else "do"):
                    return work(viewer, **arguments)

            try:
                # In a list each step gets a line of its own.
                return enter() if tool == "do_steps" else self._noted(viewer, tool, enter)
            except TypeError as error:
                return _error(f"The arguments do not fit: {error}", "invalid")
            except Exception as error:
                return api._failed(error)

        def progress(kind: str, data: dict[str, Any]) -> None:
            if kind == "command":
                send({"progress": str(data.get("action") or data.get("type") or "working")})

        return self._session.perform(f"{viewer}: {_label(tool, arguments)}", run, progress, gone)

    def _noted(
        self, viewer: str, tool: str, work: Callable[[], dict[str, Any]]
    ) -> dict[str, Any]:
        """Do a step and keep how it ended, also when it raises."""
        from ydev_pilot import api

        with diagnostics.step(self._runtime, viewer, tool) as end:
            try:
                answer = work()
            except Exception as error:
                end(api._failed(error), self._program(viewer))
                raise
            end(answer, self._program(viewer))
        return answer

    def _program(self, viewer: str) -> str:
        """The program the assistant works in. The person allowed that one, so it has a name."""
        chosen = self._windows.get(viewer)
        return str(chosen.app) if chosen is not None else ""

    def _status(self, viewer: str) -> dict[str, Any]:
        """Whether the next step could work, and who or what everything waits for."""
        stop, asking = self._runtime.stop, self._session.asking
        missing = _missing_permission(self._runtime)
        waiting = (
            "pilot_approval" if asking
            else "paused_by_person" if stop.held
            else "pointer_moved" if stop.paused
            else "system_permission" if missing
            else ""
        )  # fmt: skip
        told: dict[str, Any] = {
            "ok": True,
            "version": __version__,
            "busy": self._session.busy,
            "waiting_for": waiting,
            "can_act": not waiting and not self._session.busy,
        }
        if missing:
            told["missing_permission"] = missing
        chosen = self._windows.get(viewer)
        if chosen is not None:
            with suppress(Exception):
                window = chosen.target()
                told["window"] = {
                    "program": chosen.app,
                    "open": window is not None,
                    "in_front": window is not None and window.focused,
                    "dialog_open": window is not None
                    and dialog_over(window, self._runtime.windows) is not None,
                }
        return told

    def _let_in(self, viewer: str) -> None:
        """One card for each assistant. The yes holds until Ydev Pilot closes."""
        from ydev_pilot import api
        from ydev_pilot.agent.result import CommandFailed

        if viewer in self._known or self._runtime.auto:
            return
        if not api._ask(f"Let {viewer} use this computer until Ydev Pilot closes?"):
            raise CommandFailed("The person said no, so nothing was done.", "declined")
        self._known.add(viewer)

    def _window(self, viewer: str, program: str = "", *, looks: bool = False) -> ChosenWindow:
        """The window to work in: the named program, the one from before, or the one in front."""
        from ydev_pilot import api
        from ydev_pilot.agent.result import CommandFailed
        from ydev_pilot.perception.only_window import ChosenWindow

        source, chosen = self._runtime.windows, self._windows.get(viewer)
        if program:
            window = api._window_in(program, source)
            if window is not None and api._plain(window.app) not in api._plain(program):
                window = None
            if window is None:
                raise CommandFailed(
                    "That program has no open window.", "not_found", fix="Open it with open first."
                )
        else:
            window = chosen.target() if chosen is not None else source.target()
            if looks and chosen is not None:
                if window is None and (behind := self._behind.pop(viewer, None)) is not None:
                    window = behind.target()
                if window is not None and (dialog := dialog_over(window, source)) is not None:
                    # The program asks something, and nothing else in it goes on before that.
                    self._behind[viewer] = ChosenWindow(source, window)
                    window = dialog
            if window is None and chosen is not None and looks:
                # A dialog closed. Only look goes on in another window: nothing is done unseen.
                same = [one for one in source.windows() if one.app == chosen.app and not one.own]
                window = _main_window(same[0], same) if same else None
        if window is None:
            if chosen is not None and not looks:
                raise CommandFailed("The window has closed.", "not_found", fix="Look again first.")
            self._windows.pop(viewer, None)
            raise CommandFailed(
                "There is no window to work in.", "not_found", fix="Open a program with open first."
            )
        if program:
            self._behind.pop(viewer, None)
        if program or chosen is None:
            window = _main_window(window, source.windows())
        if chosen is not None and chosen.id == window.id:
            return chosen
        api._let_see(self._runtime, source, window, viewer)
        self._pictures.pop(viewer, None)
        self._windows[viewer] = ChosenWindow(source, window)
        return self._windows[viewer]

    # The tools

    def _look(self, viewer: str, program: str = "") -> dict[str, Any]:
        from ydev_pilot import api
        from ydev_pilot.perception.screen import downscale, png_base64

        chosen = self._window(viewer, program, looks=True)
        if viewer in self._closing:
            self._closing.discard(viewer)
            if not program:
                chosen = self._what_follows(viewer, chosen)
        screen, elements = api._only(self._runtime, chosen)
        image, _ = downscale(screen.capture().image, _PICTURE)
        self._pictures[viewer] = image.size
        snapshot = elements.snapshot()
        window = chosen.chosen()
        for doubt in self._doubts.get(viewer, {}).values():
            doubt.looked = True
        behind = self._behind.get(viewer)
        about = behind.target() if behind is not None else None
        return {
            "ok": True,
            "summary": f"Looked at {window.app or window.title}.",
            "program": window.app,
            "title": window.title,
            **({"dialog_of": about.title or about.app} if about is not None else {}),
            "controls": [_control(element) for element in snapshot.elements],
            "width": image.width,
            "height": image.height,
            "png_base64": png_base64(image),
        }

    def _what_follows(self, viewer: str, chosen: ChosenWindow) -> ChosenWindow:
        """Wait for the next window or picture after one that closed: a file dialog, a preview.

        Looked at once, it would still show what was there before.
        """
        from ydev_pilot import api
        from ydev_pilot.agent.result import CommandFailed
        from ydev_pilot.perception.change import difference, wait_until_still

        def screen_of(one: ChosenWindow) -> Any:
            return api._only(self._runtime, one)[0]

        with suppress(CommandFailed):
            first, end = screen_of(chosen).capture(), time.monotonic() + _NEXT_S
            while time.monotonic() < end:
                self._runtime.stop.check()
                time.sleep(0.05)
                now = self._window(viewer, looks=True)
                if now.id != chosen.id:
                    chosen = now
                    break
                if difference(first, screen_of(chosen).capture()):
                    break
            wait_until_still(
                screen_of(chosen).capture, timeout_s=_NEXT_S, check=self._runtime.stop.check
            )
        return self._window(viewer, looks=True)

    def _open(self, viewer: str, what: str) -> dict[str, Any]:
        from ydev_pilot import api
        from ydev_pilot.agent.commands import Command

        address = urlsplit(what).scheme in {"http", "https"}
        # "app" keeps it from pressing a control of that name in a window nobody allowed.
        command = Command("goto", what) if address else Command("open", f"{what} app")
        done = api._act(lambda executor: executor.run(command))
        if not done["ok"]:
            return done
        self._windows.pop(viewer, None)
        window = self._window(viewer).chosen()
        return {"ok": True, "summary": f"{window.app or what} is open.", "program": window.app}

    def _act(
        self,
        viewer: str,
        work: Callable[[Executor], StepResult],
        *step: Any,
        sends: bool = False,
        expect: str = "",
    ) -> dict[str, Any]:
        """Do one step in the window. step names it, so that a doubtful one is not done twice."""

        chosen = self._window(viewer)
        if (dialog := dialog_over(chosen.chosen(), self._runtime.windows)) is not None:
            # Keys would go into the dialog, and nobody has looked at it.
            return {
                **_error(
                    f"{dialog.app or 'The program'} has opened a dialog, so nothing was done.",
                    "needs_user", "Look again: that shows the dialog, and you work in it then.",
                ),
                "cause": "dialog_open", "state": "not_done",
            }  # fmt: skip
        doubts = self._doubts.setdefault(viewer, {})
        text = json.dumps([chosen.id, expect, *step], ensure_ascii=False, default=str)
        key = hashlib.blake2b(text.encode(), key=self._salt, digest_size=16).hexdigest()
        if (refused := self._again(viewer, doubts.get(key))) is not None:
            return refused
        doubts.pop(key, None)
        result = self._act_once(viewer, chosen, work, expect)
        if result.get("state") in {"partial", "uncertain"}:
            doubts[key] = _Doubt(sends)
            while len(doubts) > _MOST_STEPS:
                del doubts[next(iter(doubts))]
        return result

    def _again(self, viewer: str, doubt: _Doubt | None) -> dict[str, Any] | None:
        """Why this step may not be done once more, or None when it may."""
        from ydev_pilot import api

        if doubt is None:
            return None
        told = {"cause": "effect_unconfirmed", "state": "uncertain"}
        if not doubt.looked:
            return {
                **_error(
                    "The last try of this same step may have worked, so it was not repeated.",
                    "uncertain", "Look first. Repeat it only if the window shows it is missing.",
                ),
                **told,
            }  # fmt: skip
        # A picture cannot always tell a new message from an old one, so a person decides.
        if doubt.sends and not api._ask(
            f"{viewer} may have sent this already and could not confirm it. Send it again?"
        ):
            return {**_error("The person said no, so it was not sent again.", "declined"), **told}
        return None

    def _act_once(
        self,
        viewer: str,
        chosen: ChosenWindow,
        work: Callable[[Executor], StepResult],
        expect: str,
    ) -> dict[str, Any]:
        from ydev_pilot import api

        def in_place(executor: Executor) -> StepResult:
            executor.expected = expect
            executor.finder.by_name = True
            # What needs the keyboard or the mouse brings the window to the front by itself.
            if not executor.finder.may_stay_behind(chosen.target()):
                chosen.bring_forward()
            return work(executor)

        result = api._act(in_place, windows=chosen, viewer=viewer)
        if result.get("how") == "closed":
            self._closing.add(viewer)
        return result

    def _click(
        self,
        viewer: str,
        target: str = "",
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        double: bool = False,
        expect: str = "",
    ) -> dict[str, Any]:
        from ydev_pilot.safety.policy import SENDS, press_risk

        step = ("click", target, x, y, button, double)
        if target:
            return self._act(
                viewer, lambda executor: executor.click_on(target, button, double), *step,
                sends=press_risk(target) == SENDS, expect=expect,
            )  # fmt: skip
        if x is None or y is None:
            return _error("Name a target, or give x and y.", "invalid")
        places = self._places(viewer, (x, y))
        if places is None:
            return _error("x and y are pixels of the last picture from look.", "invalid", "Look.")
        return self._act(
            viewer, lambda executor: executor.click_at(*places[0], button, double), *step,
            expect=expect,
        )  # fmt: skip

    def _places(self, viewer: str, *points: tuple[int, int]) -> list[tuple[int, int]] | None:
        """Where these pixels of the last picture are on the screen, None for one outside it."""
        chosen, picture = self._window(viewer), self._pictures.get(viewer)
        if picture is None or not all(
            0 <= x < picture[0] and 0 <= y < picture[1] for x, y in points
        ):
            return None
        chosen.bring_forward()
        left, top, width, height = chosen.chosen().box
        return [
            (left + round(x * width / picture[0]), top + round(y * height / picture[1]))
            for x, y in points
        ]

    def _drag(
        self,
        viewer: str,
        target: str = "",
        to: str = "",
        x: int | None = None,
        y: int | None = None,
        to_x: int | None = None,
        to_y: int | None = None,
    ) -> dict[str, Any]:
        from ydev_pilot.agent.commands import Command

        points = (x, y, to_x, to_y)
        if target and to and points == (None,) * 4:
            command = Command("drag", target, to=to)
            return self._act(viewer, lambda executor: executor.run(command), "drag", target, to)
        if target or to or x is None or y is None or to_x is None or to_y is None:
            return _error("Give target and to, or all of x, y, to_x and to_y.", "invalid")
        places = self._places(viewer, (x, y), (to_x, to_y))
        if places is None:
            return _error("The pixels are not in the last picture from look.", "invalid", "Look.")
        return self._act(viewer, lambda executor: executor.drag_between(*places), "drag", points)

    def _type(
        self, viewer: str, text: str, target: str = "", enter: bool = False, expect: str = ""
    ) -> dict[str, Any]:
        return self._act(
            viewer, lambda executor: executor.write(text, target, enter),
            "type", text, target, enter, sends=enter, expect=expect,
        )  # fmt: skip

    def _press(self, viewer: str, keys: list[str], expect: str = "") -> dict[str, Any]:
        from ydev_pilot.agent.commands import Command

        command = Command("press", keys=tuple(keys))
        plain = {key.strip().casefold() for key in keys}
        enter = bool(_ENTER & plain)
        # Both names are one key, so the other one is no way around a doubt.
        same = sorted(plain - _ENTER) + ["enter"] * enter
        return self._act(
            viewer, lambda executor: executor.run(command), "press", same,
            sends=enter and self._file_panel(viewer) is None, expect=expect,
        )  # fmt: skip

    def _file_panel(self, viewer: str) -> Any:
        """The window for a file that the assistant works in, or None. Enter sends nothing there."""
        asks, chosen = getattr(self._runtime.windows, "file_panel", None), self._windows.get(viewer)
        window = chosen.target() if chosen is not None else None
        return asks(window) if callable(asks) and window is not None else None

    def _choose_file(self, viewer: str, path: str) -> dict[str, Any]:
        """Choose a file in the window that the program opened for it, then go on behind it."""
        file = Path(path).expanduser()
        if not file.is_absolute() or not file.is_file():
            return _error(
                "There is no such file, so nothing was done.", "not_found",
                "Give the whole path of one file, starting with /.",
            )  # fmt: skip
        if not callable(getattr(self._runtime.windows, "file_panel", None)):
            return _error("Only the Mac can do this so far.", "unavailable")
        end = time.monotonic() + _PANEL_S
        while True:
            # A dialog that was not looked at gets no key. This one is known by what it is.
            chosen = self._window(viewer, looks=True)
            if self._file_panel(viewer) is not None or time.monotonic() >= end:
                break
            self._runtime.stop.check()
            time.sleep(0.1)
        behind = self._behind.get(viewer)
        result = self._act_once(viewer, chosen, lambda one: one.choose_file(str(file)), "")
        if result["ok"] and behind is not None and behind.target() is not None:
            # The next step of a list works in the window that asked for the file.
            self._behind.pop(viewer, None)
            self._pictures.pop(viewer, None)
            self._windows[viewer] = behind
        return result

    def _scroll(
        self, viewer: str, direction: str, amount: int = 5, target: str = ""
    ) -> dict[str, Any]:
        from ydev_pilot.agent.commands import Command

        command = Command("scroll", target, direction=direction, amount=amount)
        # Scrolling can be repeated: it changes nothing but the view.
        return self._act_once(viewer, self._window(viewer), lambda one: one.run(command), "")

    def _point(self, viewer: str, target: str, note: str = "") -> dict[str, Any]:
        from ydev_pilot.agent.commands import Command

        command = Command("point", target, text=note)
        return self._act_once(viewer, self._window(viewer), lambda one: one.run(command), "")

    def _do_steps(self, viewer: str, steps: list[dict[str, Any]]) -> dict[str, Any]:
        """Do the steps in order, each like a call of its own, and stop at the first that fails.

        The answer shows the window at the end, so the other assistant need not ask for it.
        """
        from ydev_pilot import api

        if wrong := self._wrong_steps(steps):
            return _error(wrong, "invalid", "Nothing was done. Correct the list and send it again.")
        result: dict[str, Any] = {}
        done = 0
        for step in steps:
            self._runtime.bus.emit(
                "progress", step=done + 1, total=len(steps), program=self._program(viewer)
            )
            given = {name: value for name, value in step.items() if name != "do"}
            try:
                # The person may have the mouse for a moment. That is no reason to give up.
                self._runtime.stop.wait()
                work = partial(self._step(step["do"]), viewer, **given)
                result = self._noted(viewer, step["do"], work)
            except Exception as error:
                result = api._failed(error)
            if not result["ok"]:
                break
            done += 1
        ended: dict[str, Any] = {"ok": True, "summary": f"Did all {done} steps."}
        if done < len(steps):
            ended = {
                **result,
                "summary": f"Did {done} of {len(steps)} steps, then stopped.",
                "failed_step": done + 1,
            }
            if result.get("code") in {"declined", "stopped"}:
                return {**ended, "done": done}
        return {**self._shown(viewer), **ended, "done": done}

    def _step(self, name: str) -> Callable[..., dict[str, Any]]:
        steps: dict[str, Callable[..., dict[str, Any]]] = {
            "open": self._open, "click": self._click, "type_text": self._type,
            "press_keys": self._press, "scroll": self._scroll, "drag": self._drag,
            "choose_file": self._choose_file,
        }  # fmt: skip
        return steps[name]

    def _wrong_steps(self, steps: Any) -> str:
        """What is wrong with the list, before anything of it is done."""
        if not isinstance(steps, list) or not 1 <= len(steps) <= _MOST_STEPS:
            return f"Give a list of 1 to {_MOST_STEPS} steps."
        for number, step in enumerate(steps, 1):
            name = step.get("do") if isinstance(step, dict) else None
            if name not in _IN_STEPS:
                return f"Step {number} needs do with one of: {', '.join(_IN_STEPS)}."
            given = {key: value for key, value in step.items() if key != "do"}
            if name == "click" and not given.get("target"):
                return f"Step {number} needs the name of the control as target."
            if name == "drag" and not (given.get("target") and given.get("to")):
                return f"Step {number} needs the names of two controls as target and to."
            if {"x", "y", "to_x", "to_y"} & given.keys():
                return f"Step {number} cannot use x and y. The picture is old by then."
            try:
                inspect.signature(self._step(name)).bind("", **given)
            except TypeError as error:
                return f"Step {number} does not fit: {error}."
        return ""

    def _shown(self, viewer: str) -> dict[str, Any]:
        """The window as it is now. Nothing when that would need a new yes or cannot be seen."""
        chosen = self._windows.get(viewer)
        try:
            if chosen is None or chosen.target() is None:
                return {}
            return self._look(viewer)
        except Exception:
            return {}


def _main_window(window: Window, windows: Iterable[Window]) -> Window:
    """The large window of the same program when this one is only a tip or a floating button."""
    same = [one for one in windows if one.pid == window.pid and one.app == window.app]
    if not only_floats(window.box[2:], [one.box[2:] for one in same]):
        return window
    return max(same, key=lambda one: one.box[2] * one.box[3])


def _control(element: Any) -> dict[str, Any]:
    # No value: a text field can hold what the person typed.
    return {"role": element.role, "name": element.name, "enabled": element.enabled}


def _label(tool: str, arguments: dict[str, Any]) -> str:
    """What the bar shows. Typed text stays out of it."""
    named = {
        "look": "program", "open": "what", "click": "target", "point": "target",
        "drag": "target",
    }  # fmt: skip
    words = {
        "look": "olhar", "open": "abrir", "click": "clicar", "type_text": "escrever",
        "press_keys": "apertar teclas", "scroll": "rolar", "point": "mostrar",
        "drag": "arrastar", "choose_file": "escolher um arquivo",
    }  # fmt: skip
    if tool == "do_steps":
        steps = arguments.get("steps")
        count = len(steps) if isinstance(steps, list) else 0
        return f"fazer {count} {'passo' if count == 1 else 'passos'}"
    detail = str(arguments.get(named.get(tool, ""), "") or "")
    return " ".join(f"{words[tool]} {detail}".split())[:200]


def _error(text: str, code: str, fix: str = "") -> dict[str, Any]:
    return {
        "ok": False,
        "summary": text,
        "error": text,
        "code": code,
        **({"fix": fix} if fix else {}),
    }


def _held() -> dict[str, Any]:
    return {
        **_error(
            "The person paused Ydev Pilot, so nothing was done.",
            "paused",
            "Wait until the person presses Resume. look and status still work.",
        ),
        "cause": "paused_by_person",
        "state": "not_done",
    }


def _missing_permission(runtime: Runtime) -> str:
    """The permission of macOS that is missing, "" when there is none or nobody can tell."""
    if sys.platform != "darwin" or runtime._actuator is not None:
        return ""
    with suppress(Exception):
        import Quartz

        # Both only look. Neither brings up a question of the system.
        if not Quartz.CGPreflightPostEventAccess():
            return "accessibility"
        if not Quartz.CGPreflightScreenCaptureAccess():
            return "screen_recording"
    return ""


_open_one: Outside | None = None
_lock = threading.Lock()


def let_in(running: Outside | None) -> None:
    """The open Ydev Pilot takes calls from now on. None ends that."""
    global _open_one
    with _lock:
        _open_one = running


def answer(payload: dict[str, Any], send: Send, gone: Callable[[], bool]) -> dict[str, Any]:
    """Answer one call that came in through the channel of the running instance."""
    with _lock:
        running = _open_one
    if running is None:
        return _error("Ydev Pilot is still starting.", "starting", "Try again in a moment.")
    arguments = payload.get("arguments")
    return running.call(
        str(payload.get("client", "")),
        str(payload.get("tool", "")),
        arguments if isinstance(arguments, dict) else {},
        send,
        gone,
    )
