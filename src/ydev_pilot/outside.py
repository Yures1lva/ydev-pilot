"""Lets another assistant, such as Claude or ChatGPT, use the Ydev Pilot that is already open.

Every call becomes a request of the live session, next to those of the person: one at a time, with
the same arrows, cards, safety rules and stop key. The other assistant sees one window, and only
after the person allowed it. It never gets the whole screen, the microphone or field values.
"""

from __future__ import annotations

import inspect
import threading
import unicodedata
from collections.abc import Callable, Iterable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ydev_pilot import __version__
from ydev_pilot.perception.windows import only_floats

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
_IN_STEPS = ("open", "click", "type_text", "press_keys", "scroll", "drag")
_MOST_STEPS = 40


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
            "do_steps": self._do_steps, "drag": self._drag,
        }.get(tool)  # fmt: skip
        if tool == "status":
            return {"ok": True, "version": __version__, "busy": self._session.busy}
        if work is None:
            return _error("There is no such tool.", "invalid")

        def run() -> dict[str, Any]:
            from ydev_pilot import api

            try:
                self._let_in(viewer)
                with api._watch_takeover(self._runtime, "do"):
                    return work(viewer, **arguments)
            except TypeError as error:
                return _error(f"The arguments do not fit: {error}", "invalid")
            except Exception as error:
                return api._failed(error)

        def progress(kind: str, data: dict[str, Any]) -> None:
            if kind == "command":
                send({"progress": str(data.get("action") or data.get("type") or "working")})

        return self._session.perform(f"{viewer}: {_label(tool, arguments)}", run, progress, gone)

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
        screen, elements = api._only(self._runtime, chosen)
        image, _ = downscale(screen.capture().image, _PICTURE)
        self._pictures[viewer] = image.size
        snapshot = elements.snapshot()
        window = chosen.chosen()
        return {
            "ok": True,
            "summary": f"Looked at {window.app or window.title}.",
            "program": window.app,
            "title": window.title,
            "controls": [_control(element) for element in snapshot.elements],
            "width": image.width,
            "height": image.height,
            "png_base64": png_base64(image),
        }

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

    def _act(self, viewer: str, work: Callable[[Executor], StepResult]) -> dict[str, Any]:
        from ydev_pilot import api

        chosen = self._window(viewer)

        def in_place(executor: Executor) -> StepResult:
            # What needs the keyboard or the mouse brings the window to the front by itself.
            if not executor.finder.may_stay_behind(chosen.target()):
                chosen.bring_forward()
            return work(executor)

        return api._act(in_place, windows=chosen, viewer=viewer)

    def _click(
        self,
        viewer: str,
        target: str = "",
        x: int | None = None,
        y: int | None = None,
        button: str = "left",
        double: bool = False,
    ) -> dict[str, Any]:
        if target:
            return self._act(viewer, lambda executor: executor.click_on(target, button, double))
        if x is None or y is None:
            return _error("Name a target, or give x and y.", "invalid")
        places = self._places(viewer, (x, y))
        if places is None:
            return _error("x and y are pixels of the last picture from look.", "invalid", "Look.")
        return self._act(viewer, lambda executor: executor.click_at(*places[0], button, double))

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
            return self._act(viewer, lambda executor: executor.run(command))
        if target or to or x is None or y is None or to_x is None or to_y is None:
            return _error("Give target and to, or all of x, y, to_x and to_y.", "invalid")
        places = self._places(viewer, (x, y), (to_x, to_y))
        if places is None:
            return _error("The pixels are not in the last picture from look.", "invalid", "Look.")
        return self._act(viewer, lambda executor: executor.drag_between(*places))

    def _type(
        self, viewer: str, text: str, target: str = "", enter: bool = False
    ) -> dict[str, Any]:
        from ydev_pilot.agent.commands import Command

        def work(executor: Executor) -> StepResult:
            typed = executor.run(Command("type", target, text=text))
            if typed.ok and enter:
                sent = executor.run(Command("press", keys=("enter",)))
                return sent if not sent.ok else typed
            return typed

        return self._act(viewer, work)

    def _press(self, viewer: str, keys: list[str]) -> dict[str, Any]:
        from ydev_pilot.agent.commands import Command

        command = Command("press", keys=tuple(keys))
        return self._act(viewer, lambda executor: executor.run(command))

    def _scroll(
        self, viewer: str, direction: str, amount: int = 5, target: str = ""
    ) -> dict[str, Any]:
        from ydev_pilot.agent.commands import Command

        command = Command("scroll", target, direction=direction, amount=amount)
        return self._act(viewer, lambda executor: executor.run(command))

    def _point(self, viewer: str, target: str, note: str = "") -> dict[str, Any]:
        from ydev_pilot.agent.commands import Command

        command = Command("point", target, text=note)
        return self._act(viewer, lambda executor: executor.run(command))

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
            given = {name: value for name, value in step.items() if name != "do"}
            try:
                self._runtime.stop.check()
                result = self._step(step["do"])(viewer, **given)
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
        "drag": "arrastar",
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
