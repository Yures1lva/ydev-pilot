from __future__ import annotations

import importlib
import re
import threading
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from platformdirs import user_data_dir

from ydev_pilot import __version__, diagnostics, ledger
from ydev_pilot.config import HOSTED_COMPANIES, load_config, resolve_model
from ydev_pilot.events import EventBus
from ydev_pilot.interfaces import STT, TTS, Actuator, Brain, Grounder, Overlay, Point, Screen
from ydev_pilot.safety.killswitch import KillSwitch

if TYPE_CHECKING:
    import numpy as np

    from ydev_pilot.a11y.types import Element, ElementSource
    from ydev_pilot.agent.commands import Command
    from ydev_pilot.agent.decision import DecisionLoop
    from ydev_pilot.agent.executor import Executor, StepResult
    from ydev_pilot.agent.loop import AgentLoop
    from ydev_pilot.agent.result import AgentResult
    from ydev_pilot.agent.scope import ActionBudget
    from ydev_pilot.decide.log import DecisionLog
    from ydev_pilot.decide.types import Decider
    from ydev_pilot.interfaces import Shot
    from ydev_pilot.perception.only_window import ChosenWindow
    from ydev_pilot.perception.windows import Window, WindowSource
    from ydev_pilot.safety.policy import SafetyPolicy
    from ydev_pilot.voice.setup import VoiceSetup
else:
    class _NumpyTypes:
        ndarray = Any

    np = _NumpyTypes
    Element = ElementSource = DecisionLoop = Executor = StepResult = Any
    AgentLoop = AgentResult = Decider = Window = WindowSource = SafetyPolicy = VoiceSetup = Any


_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "make_brain": ("ydev_pilot.providers", "make_brain"),
    "make_decider": ("ydev_pilot.decide", "make_decider"),
}


def __getattr__(name: str) -> Any:
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = target
    value = getattr(importlib.import_module(module_name), attr_name)
    globals()[name] = value
    return value


def _attr(name: str) -> Any:
    return globals()[name] if name in globals() else __getattr__(name)


class _UnavailableGrounder:
    def locate(self, shot: Shot, target: str, window: Window | None = None) -> Point:
        return Point(0, 0, found=False, note="No vision model is configured")


class Runtime:
    def __init__(
        self,
        config: dict[str, Any],
        *,
        screen: Screen | None = None,
        actuator: Actuator | None = None,
        brain: Brain | None = None,
        grounder: Grounder | None = None,
        overlay: Overlay | None = None,
        tts: TTS | None = None,
        stt: STT | None = None,
        listener: Callable[[float], tuple[np.ndarray, int]] | None = None,
        bus: EventBus | None = None,
        stop: KillSwitch | None = None,
        decider: Decider | None = None,
        elements: ElementSource | None = None,
        windows: WindowSource | None = None,
    ) -> None:
        from ydev_pilot.agent.cache import RadixCache
        from ydev_pilot.config import require_hosted_consent

        require_hosted_consent(config)
        from ydev_pilot.safety.consent import Consent

        self.config = config
        # The configuration file has it on. A runtime made by hand says so itself.
        self.consent = Consent(
            lambda: bool(self.config.get("approve_all")) and not self.auto
        )
        if windows is None:
            from ydev_pilot.perception.windows import make_windows

            windows = make_windows()
        self._windows = windows
        self.bus = bus or EventBus()
        self.stop = stop or KillSwitch()
        self.radix_cache = RadixCache()
        # Who may see which program until Ydev Pilot closes: viewer, program and its process.
        self.shown: set[tuple[str, str, int]] = set()
        if screen is None:
            from ydev_pilot.perception.screen import MSSScreen

            pinned = int(config.get("monitor") or 0) or None
            screen = MSSScreen(monitor=pinned)
        self.screen = screen
        self.overlay = overlay
        self.tts = tts
        self.stt = stt
        self.listener = listener
        self._actuator = actuator
        self._brain = brain
        self._grounder = grounder
        self._decider = decider
        self._elements = elements
        self._voice: VoiceSetup | None = None
        ledger.configure(config, _log_path(self))

    @property
    def auto(self) -> bool:
        """The auto mode: the person wants no cards, only the history of what was done."""
        return bool(self.config.get("auto"))

    @property
    def windows(self) -> WindowSource:
        if not self.consent.required:
            return self._windows
        from ydev_pilot.safety.consent import GuardedWindows

        return GuardedWindows(self._windows, self.consent, _ask_to_raise)

    def get_actuator(self) -> Actuator:
        """The mouse and the keyboard, behind the lock of approve_all."""
        actuator = self._raw_actuator()
        if not self.consent.required:
            return actuator
        from ydev_pilot.safety.consent import guard_actuator

        guarded: Actuator = guard_actuator(actuator, self.consent)
        return guarded

    def _raw_actuator(self) -> Actuator:
        if self._actuator is None:
            from ydev_pilot.actions.input import PynputActuator

            speed = float(self.config.get("cursor_speed", 0.2))
            self._actuator = PynputActuator(
                stop=self.stop, cursor_speed=speed, allowed=self._press_allowed
            )
        return self._actuator

    @contextmanager
    def _press_allowed(self) -> Iterator[None]:
        """The same lock once more at the single press, for whoever got past the first one."""
        self.consent.check("a press")
        with _input_allowed():
            yield

    def get_brain(self) -> Brain:
        if self._brain is None:
            settings = resolve_model(self.config, "brain")
            self._brain = _attr("make_brain")(settings, role="brain", on_event=self._model_event)
        return self._brain

    def get_optional_brain(self) -> Brain | None:
        if self._brain is None and not self.config.get("brain", {}).get("model"):
            return None
        return self.get_brain()

    def get_grounder(self) -> Grounder:
        if self._grounder is None:
            from ydev_pilot.grounding.grounder import VLMLocator, adapter_for

            make_brain = _attr("make_brain")
            if self.config.get("eyes") or self.config.get("brain"):
                eyes = resolve_model(self.config, "eyes")
                brain = make_brain(eyes, role="eyes", on_event=self._model_event)
                adapter = adapter_for(
                    str(eyes.get("adapter", "generic-json")), str(eyes.get("model", ""))
                )
            else:
                optional_brain = self.get_optional_brain()
                if optional_brain is None:
                    self._grounder = _UnavailableGrounder()
                    return self._grounder
                brain = optional_brain
                adapter = adapter_for("generic-json")
            primary = VLMLocator(brain, adapter)
            advisor_cfg = self.config.get("eyes", {}).get("advisor")
            if isinstance(advisor_cfg, dict) and advisor_cfg.get("enabled", True):
                advisor_settings = self._advisor_settings(advisor_cfg)
                if advisor_settings is not None:
                    from ydev_pilot.grounding.ensemble import DEFAULT_AGREE_PX, EnsembleGrounder

                    advisor_brain = make_brain(
                        advisor_settings, role="eyes", on_event=self._model_event
                    )
                    advisor_adapter = adapter_for(
                        str(advisor_settings.get("adapter", "generic-json")),
                        str(advisor_settings.get("model", "")),
                    )
                    advisor_locator = VLMLocator(advisor_brain, advisor_adapter)
                    referee = self.get_optional_brain()
                    if referee is None or not getattr(referee, "vision", False):
                        referee = advisor_brain if getattr(advisor_brain, "vision", False) else None
                    mode = str(advisor_cfg.get("mode", "fallback")).lower()
                    agree_px = float(advisor_cfg.get("agree_px", DEFAULT_AGREE_PX))
                    self._grounder = EnsembleGrounder(
                        primary,
                        advisor_locator,
                        mode=mode,  # type: ignore[arg-type]
                        agree_px=agree_px,
                        referee=referee,
                    )
                    return self._grounder
            self._grounder = primary
        return self._grounder

    def _advisor_settings(self, advisor_cfg: dict[str, Any]) -> dict[str, Any] | None:
        if advisor_cfg.get("model"):
            return dict(advisor_cfg)
        if not self.config.get("brain", {}).get("model"):
            return None
        base = resolve_model(self.config, "brain")
        overrides = {
            k: v for k, v in advisor_cfg.items() if k not in {"enabled", "mode", "agree_px"}
        }
        return {**base, **overrides}

    def get_decider(self) -> Decider:
        if self._decider is None:
            settings = resolve_model(self.config, "decider")
            self._decider = _attr("make_decider")(settings, on_event=self._model_event)
        return self._decider

    def get_elements(self) -> ElementSource:
        if self._elements is None:
            from ydev_pilot.a11y import make_source

            named = {
                name: [str(app) for app in apps]
                for name in ("mouse_free_apps", "electron_apps")
                if isinstance(apps := self.config.get(name), list) and apps
            }
            self._elements = make_source(**named)
        if self.consent.required:
            from ydev_pilot.safety.consent import guard_elements

            guarded: ElementSource = guard_elements(self._elements, self.consent)
            return guarded
        return self._elements

    def get_voice(self) -> VoiceSetup:
        """The microphone and the voice. Each part loads when it is used for the first time."""
        if self._voice is None:
            from ydev_pilot.voice.setup import VoiceSetup

            self._voice = VoiceSetup(self.config)
        return self._voice

    def has_voice(self) -> bool:
        from ydev_pilot.voice.setup import VoiceUnavailable

        try:
            return self.tts is not None or not self.get_voice().missing()
        except VoiceUnavailable:
            return False

    def _model_event(self, event: dict[str, Any]) -> None:
        self.bus.emit("model", **event)


_runtime: Runtime | None = None
_config: dict[str, Any] | None = None
_risk_allowed: ContextVar[bool] = ContextVar("risk_allowed", default=False)
# One task can use two executors, the one of the fixed commands and the one of the loop.
_task_budget: ContextVar[ActionBudget | None] = ContextVar("task_budget", default=None)
_task_confirmer: ContextVar[Callable[[str], bool] | None] = ContextVar(
    "task_confirmer",
    default=None,
)


# A question waits for a person. Until it is answered, no other call may send input or speak:
# a click, a key or a spoken "yes" that reaches the question would answer it. The mark in the
# runtime folder carries this to the other Ydev Pilot processes, such as ydev-pilot mcp.
_questions = 0
_questions_lock = threading.Lock()


@contextmanager
def _question_open() -> Iterator[None]:
    from ydev_pilot.agent.result import CommandFailed
    from ydev_pilot.safety import question

    global _questions
    with _questions_lock:
        _questions += 1
    if not question.opened():
        with _questions_lock:
            _questions -= 1
        raise CommandFailed(
            "The confirmation safety marker could not be acquired, so nothing was done.",
            "unavailable",
            "Other Ydev Pilot processes could not be prevented from answering the question.",
            "Check that the user runtime folder is writable, then try again.",
        )
    try:
        yield
    finally:
        question.closed()
        with _questions_lock:
            _questions -= 1


def _refuse_while_asking() -> None:
    from ydev_pilot.agent.result import CommandFailed
    from ydev_pilot.safety import question

    if _questions or question.open_elsewhere():
        raise CommandFailed(
            "A question is waiting for the person, so nothing was done.",
            "waiting",
            "Only the person at this computer can answer it.",
            "Answer the question, then try again.",
        )


@contextmanager
def _input_allowed() -> Iterator[None]:
    """Hold back a question while one press goes out, and refuse the press while one waits."""
    with _questions_lock:
        _refuse_while_asking()
        yield


def configure(config: dict[str, Any]) -> None:
    global _config, _runtime
    _config = config
    _runtime = None


def use_runtime(runtime: Runtime) -> None:
    global _runtime
    _runtime = runtime


def attach_overlay(overlay: Overlay) -> None:
    _get_runtime().overlay = overlay


def attach_voice(
    *,
    tts: TTS | None = None,
    stt: STT | None = None,
    listener: Callable[[float], tuple[np.ndarray, int]] | None = None,
) -> None:
    runtime = _get_runtime()
    runtime.tts = tts
    runtime.stt = stt
    runtime.listener = listener


def _get_runtime() -> Runtime:
    global _runtime
    if _runtime is None:
        _runtime = Runtime(_config if _config is not None else load_config())
    return _runtime


def _policy(runtime: Runtime) -> SafetyPolicy:
    from ydev_pilot.safety.policy import SafetyPolicy

    return SafetyPolicy(
        yolo=bool(
            runtime.config.get("allow_risky") or runtime.config.get("yolo") or _risk_allowed.get()
        ),
        dry_run=bool(runtime.config.get("dry_run")),
        approve_all=runtime.consent.required,
        auto=lambda: runtime.auto,
    )


def _ask(prompt: str) -> bool:
    """Ask the user in the way the caller chose, or in the overlay."""
    diagnostics.asked()
    runtime = _get_runtime()
    confirmer = _task_confirmer.get()
    if confirmer is not None:
        return confirmer(prompt)
    if runtime.overlay is not None:
        with _question_open():
            return runtime.overlay.ask_confirm(prompt)
    from ydev_pilot.agent.result import ConfirmationUnavailable

    if runtime.consent.required:
        raise ConfirmationUnavailable(
            prompt,
            "Run it while 'ydev-pilot up' is open, so that it can ask you before each action.",
        )
    raise ConfirmationUnavailable(
        prompt,
        "Run it while 'ydev-pilot up' is open, or set allow_risky = true in the configuration to "
        "allow risky actions without a question.",
    )


def _ask_to_raise(prompt: str) -> bool:
    """Ask before a window comes to the front, where everybody who listens can see it."""
    bus = _get_runtime().bus
    bus.emit("confirm_request", prompt=prompt, action="activate", arguments={})
    approved = _ask(prompt)
    bus.emit("confirm_reply", approved=approved, action="activate")
    return approved


def action_log(config: dict[str, Any]) -> Path:
    default = Path(user_data_dir("ydev-pilot")) / "actions.jsonl"
    return Path(str(config.get("action_log") or default))


def _log_path(runtime: Runtime) -> Path | None:
    # action_log = false (the live benchmark) means no file at all, not the default one.
    if runtime.config.get("action_log") is False:
        return None
    return action_log(runtime.config)


def _decision_log(runtime: Runtime) -> DecisionLog | None:
    """The log of every decision, only when the configuration names a file for it."""
    from ydev_pilot.decide.log import DecisionLog

    path = runtime.config.get("decision_log")
    return DecisionLog(Path(str(path))) if path else None


#: How long a program that a task opens may take to show its window.
_FOLLOW_S = 8.0


def _remote(runtime: Runtime) -> bool:
    """Whether the models run on somebody else's computer."""
    return bool(runtime.config.get("hosted"))


def _plain(text: str) -> str:
    """Lower case words without accents, with a space on both sides."""
    split = unicodedata.normalize("NFKD", text.casefold())
    bare = "".join(sign for sign in split if not unicodedata.combining(sign))
    words = " ".join(re.findall(r"[^\W_]+", bare))
    return f" {words} "


def _window_in(request: str, windows: WindowSource) -> Window | None:
    """The window of the program that the request names, otherwise the one in front."""
    from ydev_pilot.agent.scope import ScopedWindows

    front = windows.target()
    if isinstance(windows, ScopedWindows):
        return front
    said = _plain(request)
    named = [
        window
        for window in windows.windows()
        if not window.own
        and not window.launcher
        and _plain(window.app).strip()
        and _plain(window.app) in said
    ]
    if front is not None and any(window.id == front.id for window in named):
        return front
    # The longest name says the most: "Google Chrome" before "Chrome".
    return max(named, key=lambda window: len(window.app), default=front)


def _choose_window(runtime: Runtime, windows: WindowSource, request: str) -> ChosenWindow:
    """Ask whether a remote model may see one window. A yes holds for one task."""
    from ydev_pilot.agent.result import CommandFailed
    from ydev_pilot.perception.only_window import ChosenWindow

    window = _window_in(request, windows)
    if window is None:
        raise CommandFailed(
            "No window is open, so nothing was sent.",
            "not_found",
            fix="Open the window you want me to work in, then try again.",
        )
    provider = _provider(runtime)
    _let_see(runtime, windows, window, provider)
    return ChosenWindow(windows, window)


def _open_named(windows: WindowSource, request: str) -> None:
    """Open the program that the request names when no window of it can be seen."""
    from ydev_pilot.actions.installed import named_in
    from ydev_pilot.agent.scope import ScopedWindows
    from ydev_pilot.agent.targets import window_named

    name = None if isinstance(windows, ScopedWindows) else named_in(request)
    if name is not None and window_named(name, windows.windows()) is None:
        _open_program(windows, name)


def _open_program(windows: WindowSource, name: str, *others: str) -> None:
    """Open a program and wait for its window. others are its names in other languages."""
    from ydev_pilot.agent.commands import Command
    from ydev_pilot.agent.result import CommandFailed
    from ydev_pilot.agent.targets import window_named

    step = _executor(windows).run(Command("open", f"{name} app"))

    def shown() -> bool:
        return any(window_named(each, windows.windows()) for each in (name, *others))

    if not step.ok and not shown():
        raise CommandFailed(step.error, step.code, step.reason, step.fix)
    # The screen changes as soon as a program starts, and its window comes later.
    runtime, end = _get_runtime(), time.monotonic() + _FOLLOW_S
    while not shown():
        runtime.stop.check()
        if time.monotonic() >= end:
            raise CommandFailed(
                f"I opened {name}, but no window of it came up.",
                "not_found",
                fix="Open its window yourself, then try again.",
            )
        time.sleep(0.1)


def _ready_notes(
    windows: WindowSource, request: str, commands: list[Command] | None
) -> list[Command] | None:
    """Get Notes ready for a text, so that only the writing itself is left to do.

    Whatever opens Notes also starts a new note: the one it shows then belongs to the person, and
    nobody chose it for this text.
    """
    from ydev_pilot.actions.installed import programs
    from ydev_pilot.agent.commands import Command
    from ydev_pilot.agent.notes import for_notes, spoken_note
    from ydev_pilot.agent.scope import ScopedWindows
    from ydev_pilot.agent.targets import window_named

    if isinstance(windows, ScopedWindows):
        return commands
    note = spoken_note(request) or for_notes(commands)
    if note is None:
        return commands
    # The window carries the name in the language of the Mac.
    names = sorted(n for n, path in programs().values() if path.endswith("/Notes.app"))

    def shown() -> Window | None:
        listed = windows.windows()
        return next((w for n in names if (w := window_named(n, listed)) is not None), None)

    window = shown()
    fresh = note.fresh or window is None
    if window is None or note.open:
        _open_program(windows, *names)
        window = shown()
    assert window is not None
    if fresh:
        _new_note(windows, window)
    return [Command("type", window.app, text=note.text)]


def _sum(windows: WindowSource, request: str) -> AgentResult | None:
    """Do a plain sum on the Calculator and read its display. None leaves it to the model."""
    from ydev_pilot.actions.installed import programs
    from ydev_pilot.agent.result import AgentResult
    from ydev_pilot.agent.scope import ScopedWindows
    from ydev_pilot.agent.sums import CLEAR, DECIMAL, same_sum, spoken_sum, written
    from ydev_pilot.agent.targets import window_named

    runtime = _get_runtime()
    display = getattr(runtime.get_elements(), "display", None)
    keys = spoken_sum(request)
    if keys is None or not callable(display) or isinstance(windows, ScopedWindows):
        return None
    names = sorted(n for n, path in programs().values() if path.endswith("/Calculator.app"))

    def shown() -> Window | None:
        listed = windows.windows()
        return next((w for n in names if (w := window_named(n, listed)) is not None), None)

    if not names:
        return None
    runtime.stop.reset()
    window = shown()
    if window is None:
        _open_program(windows, *names)
        window = shown()
    if window is None or display(window) is None:
        return None
    executor = _executor(windows)
    steps = 0

    def named(wanted: set[str]) -> str:
        elements = executor.finder.look(to_press=True).elements
        return next((e.name for e in elements if e.role == "button" and e.enabled
                     and _plain(e.name).strip() in wanted), "")  # fmt: skip

    def press(name: str, *, clears: bool = False) -> StepResult:
        nonlocal steps
        before = display(window)
        steps += 1
        executor.step = steps
        runtime.bus.emit("step", step=steps, max_steps=len(keys) + 2)
        # The first press of the clear key can change nothing but the key itself.
        return executor.click_on(
            name,
            until=lambda: display(window) != before or clears and named(CLEAR) != name,
        )

    step: StepResult | None = None
    with executor.working_in(window):
        for _ in range(3):
            if display(window) == ("", "0"):
                break
            if not (clear := named(CLEAR)):
                return None
            step = press(clear, clears=True)
            if not step.ok:
                break
        else:
            if display(window) != ("", "0"):
                return None
        if step is None or step.ok:
            for key in [*keys, "="]:
                name = named(DECIMAL) if key == "," else key
                if not name:
                    return None
                step = press(name)
                if not step.ok:
                    break
    assert step is not None
    if not step.ok:
        if step.code in {"not_found", "unverified"}:
            return None
        result = AgentResult(False, step.error, steps, step.reason, step.code, step.fix)
    else:
        last, now = display(window) or ("", "")
        if not same_sum(keys, last) or not now:
            return None  # Somebody else pressed a key as well, so this is another sum.
        result = AgentResult(True, f"{written(keys)} = {now}", steps, code="done")
    runtime.bus.emit("status", status="Done" if result.ok else "Stopped")
    runtime.bus.emit("done", **asdict(result))
    return result


def _new_note(windows: WindowSource, window: Window) -> None:
    """Start an empty note. Without one nothing is written, never into another note."""
    from ydev_pilot.agent.notes import NEW_NOTE
    from ydev_pilot.agent.result import CommandFailed

    executor, stop = _executor(windows), _get_runtime().stop
    pressed, end = False, time.monotonic() + _FOLLOW_S

    def empty() -> bool:
        executor.finder.invalidate()
        elements = executor.finder.look(to_press=True).elements
        fields = [e for e in elements if e.role == "textbox" and e.enabled]
        return len(fields) == 1 and fields[0].value == ""

    def stays_empty() -> bool:
        # A note that is just being opened can look empty for a moment.
        if not empty():
            return False
        time.sleep(0.1)
        return empty()

    with executor.working_in(window):
        while time.monotonic() < end:
            stop.check()
            if stays_empty():
                return
            elements = executor.finder.look(to_press=True).elements
            button = next(
                (e for e in elements if e.role == "button" and e.enabled
                 and _plain(e.name).strip() in NEW_NOTE), None,
            )  # fmt: skip
            if button is not None and not pressed:
                pressed = True
                executor.click_on(button.name, until=empty)
                executor.finder.invalidate()
                continue
            time.sleep(0.1)
            executor.finder.invalidate()
    raise CommandFailed(
        "I could not start a new note, so I wrote nothing.",
        "needs_user",
        "The note that is open belongs to you.",
        "Open an empty note yourself, then ask me again.",
    )


#: What these programs show is secret, so a yes for one of them is never kept.
_SECRET_APPS = re.compile(
    r" (?:1password|bitwarden|lastpass|dashlane|keepass\w*|keychain|chaves|passwords?|senhas) "
)


def _let_see(runtime: Runtime, windows: WindowSource, window: Window, viewer: str) -> None:
    """Ask before somebody outside this computer sees a window.

    With approve_all the yes holds for one task. Otherwise it holds for this program until it or
    Ydev Pilot closes, and the question says so.
    """
    from ydev_pilot.agent.result import CommandFailed

    app, title = window.app.strip(), window.title.strip()
    name = f"{app} ({title})" if app and title and title != app else app or title or "the window"
    kept = bool(app) and not runtime.consent.required and not _SECRET_APPS.search(_plain(app))
    seen = (viewer, app, window.pid)
    if kept and (seen in runtime.shown or runtime.auto):
        return
    prompt = f"Show {app} to {viewer} until Ydev Pilot closes?" if kept else (
        f"Show {name} to {viewer}?"
    )
    runtime.bus.emit("confirm_request", prompt=prompt, action="show_window", arguments={})
    approved = _ask(prompt)
    runtime.bus.emit("confirm_reply", approved=approved, action="show_window")
    if not approved:
        raise CommandFailed("You said no, so nothing was sent or done.", "declined")
    if window.focused:
        # It was in front already. The card only took the keyboard, and it goes back with this yes.
        with runtime.consent.command():
            runtime.consent.grant()
            windows.activate(window)
    if kept:
        runtime.shown.add(seen)


def _open_and_follow(
    runtime: Runtime, windows: ChosenWindow, viewer: str
) -> Callable[[str], None]:
    """Open a program for a task, and go on in its window once the person lets the viewer see it."""

    def launch(what: str) -> None:
        from ydev_pilot.actions import apps

        first = windows.source.target()
        apps.open_target(what)
        end = time.monotonic() + _FOLLOW_S
        front = None
        while time.monotonic() < end:
            runtime.stop.check()
            time.sleep(0.1)
            front = windows.source.target()
            named = front is not None and _plain(front.app).strip() in _plain(what)
            came = front is not None and (first is None or front.id != first.id)
            if front is not None and front.id != windows.id and (came or named):
                break
        else:
            return
        assert front is not None
        _let_see(runtime, windows.source, front, viewer)
        windows.choose(front)

    return launch


def _refuse_to_open(what: str) -> None:
    from ydev_pilot.agent.result import CommandFailed

    raise CommandFailed(
        "This task stays in the window you allowed, so nothing else was opened.",
        "needs_user",
        fix="Ask for the other program in a request of its own.",
    )


def _senses(
    runtime: Runtime, windows: WindowSource
) -> tuple[Screen, ElementSource, Grounder, Brain | None]:
    """What a task can see and who looks at it.

    With a remote model there are two cases and no third: the whole screen and no model at all, or
    the models and only the window that the person allowed.
    """
    from ydev_pilot.perception.only_window import ChosenWindow, WindowElements, WindowScreen

    elements = runtime.get_elements()
    if not _remote(runtime):
        return runtime.screen, elements, runtime.get_grounder(), runtime.get_optional_brain()
    if not isinstance(windows, ChosenWindow):
        return runtime.screen, elements, _UnavailableGrounder(), None
    return (
        WindowScreen(windows),
        WindowElements(elements, windows),
        runtime.get_grounder(),
        runtime.get_optional_brain(),
    )


def _provider(runtime: Runtime) -> str:
    return HOSTED_COMPANIES.get(str(runtime.config.get("hosted")), "the remote model")


def _only(runtime: Runtime, windows: WindowSource) -> tuple[Screen, ElementSource]:
    from ydev_pilot.perception.only_window import ChosenWindow, WindowElements, WindowScreen

    assert isinstance(windows, ChosenWindow)
    return WindowScreen(windows), WindowElements(runtime.get_elements(), windows)


def _executor(windows: WindowSource | None = None, viewer: str = "") -> Executor:
    """viewer names the program outside Ydev Pilot that looks at the chosen window and decides."""
    from ydev_pilot.agent.executor import Executor
    from ydev_pilot.perception.only_window import ChosenWindow

    runtime = _get_runtime()
    windows = windows or runtime.windows
    screen, elements, eyes, brain = _senses(runtime, windows)
    chosen = isinstance(windows, ChosenWindow)
    launch: Callable[[str], None] | None = None
    if isinstance(windows, ChosenWindow):
        launch = (
            _refuse_to_open
            if runtime.consent.required
            else _open_and_follow(runtime, windows, viewer or _provider(runtime))
        )
    if viewer:
        # Somebody else looks here, so no model of Ydev Pilot gets to see the window as well.
        eyes, brain = _UnavailableGrounder(), None
        screen, elements = _only(runtime, windows)
    return Executor(
        screen,
        elements,
        windows,
        eyes,
        runtime.get_actuator,
        ask=_ask,
        stop=runtime.stop,
        policy=_policy(runtime),
        bus=runtime.bus,
        overlay=runtime.overlay,
        brain=brain,
        log_path=_log_path(runtime),
        cache=None if chosen else runtime.radix_cache,
        a11y_actions=str(runtime.config.get("a11y_actions", "auto")),
        budget=_task_budget.get(),
        consent=runtime.consent,
        **({"launch": launch} if launch is not None else {}),
    )


@contextmanager
def _own_budget() -> Iterator[None]:
    """Whatever budget the task sets inside the block ends with it."""
    token = _task_budget.set(None)
    try:
        yield
    finally:
        _task_budget.reset(token)


@contextmanager
def _approved_risk() -> Iterator[None]:
    token = _risk_allowed.set(True)
    try:
        yield
    finally:
        _risk_allowed.reset(token)


@contextmanager
def _with_task_confirmer(confirmer: Callable[[str], bool]) -> Iterator[None]:
    def asking(prompt: str) -> bool:
        with _question_open():
            return confirmer(prompt)

    token = _task_confirmer.set(asking)
    try:
        yield
    finally:
        _task_confirmer.reset(token)


def _failed(error: Exception, **details: Any) -> dict[str, Any]:
    from ydev_pilot.agent.result import failure

    ended = failure(error)
    return {
        "ok": False,
        "error": ended.summary,
        "reason": ended.reason,
        "code": ended.code,
        "fix": ended.fix,
        **({"cause": ended.cause} if ended.cause else {}),
        **details,
    }


def _act(
    work: Callable[[Executor], StepResult],
    *,
    windows: WindowSource | None = None,
    viewer: str = "",
    **details: Any,
) -> dict[str, Any]:
    """Let the executor do one thing and tell the caller what came of it."""
    from ydev_pilot.agent.result import NOTHING, UNCERTAIN

    executor = None
    try:
        _refuse_while_asking()
        with ledger.task():
            executor = _executor() if windows is None else _executor(windows, viewer)
            result = work(executor)
    except Exception as exc:
        # Stopped in the middle, or closed under its hands: what went out before counts.
        touched = bool(getattr(executor, "touched", False))
        return {**_failed(exc, **details), "state": UNCERTAIN if touched else NOTHING}
    if result.point is not None and "x" in details:
        details.update(x=result.point.x, y=result.point.y)
    answer = {
        "ok": result.ok,
        "summary": result.summary,
        "code": result.code,
        "how": result.how,
        "changed": result.changed,
        **details,
    }
    if not result.ok:
        answer.update(error=result.error, reason=result.reason, fix=result.fix)
        answer.update(cause=result.cause, state=result.state)
    return answer


def screenshot(monitor: int | None = None, max_side: int = 1280) -> dict[str, Any]:
    try:
        from ydev_pilot.perception.screen import downscale, png_base64

        shot = _get_runtime().screen.capture(monitor)
        image, _ = downscale(shot.image, max_side)
        return {
            "ok": True,
            "png_base64": png_base64(image),
            "width": image.width,
            "height": image.height,
            "monitor": shot.monitor,
        }
    except Exception as exc:
        return _failed(exc)


def locate(target: str) -> dict[str, Any]:
    """Find a control without touching it."""
    try:
        executor = _executor()
        hits = executor.finder._seen.hits
        spot = executor.find(target)
    except Exception as exc:
        return _failed(exc, found=False)
    x, y = spot.place
    _get_runtime().bus.emit("point", point=Point(x, y, box=spot.box), target=spot.name, note="")
    return {
        "ok": True,
        "x": x,
        "y": y,
        "found": True,
        "box": spot.box,
        "note": spot.name,
        "how": spot.how,
        "cached": executor.finder._seen.hits > hits,
    }


def _control(element: Element) -> dict[str, Any]:
    # No value: a text field can hold what the person typed.
    state: dict[str, bool] = {
        "enabled": element.enabled,
        "focused": element.focused,
        "visible": element.visible,
    }
    for name in ("checked", "selected", "expanded"):
        flag = getattr(element, name)
        if flag is not None:
            state[name] = flag
    return {
        "id": element.id,
        "role": element.role,
        "name": element.name,
        "state": state,
        "box": list(element.box),
    }


def controls() -> dict[str, Any]:
    """List the controls of the front window from the accessibility tree, without values."""
    try:
        snapshot = _get_runtime().get_elements().snapshot()
    except Exception as exc:
        # An empty list with a note tells the client to fall back to a screenshot.
        return {
            "ok": True,
            "app": "",
            "window": "",
            "source": "none",
            "note": f"The accessibility tree could not be read: {exc}",
            "controls": [],
        }
    return {
        "ok": True,
        "app": snapshot.app,
        "window": snapshot.window,
        "source": snapshot.source,
        "note": snapshot.note,
        "controls": [_control(element) for element in snapshot.elements],
    }


def click(
    target: str | None = None,
    x: int | None = None,
    y: int | None = None,
    button: str = "left",
    double: bool = False,
) -> dict[str, Any]:
    if not target and (x is None or y is None):
        return _failed(ValueError("Provide a target or both x and y coordinates"))

    def work(executor: Executor) -> StepResult:
        if target or x is None or y is None:
            return executor.click_on(target or "", button, double)
        return executor.click_at(x, y, button, double)

    return _act(work, x=x, y=y, button=button, double=double)


def type_text(text: str, target: str | None = None, enter: bool = False) -> dict[str, Any]:
    return _act(
        lambda executor: executor.write(text, target or "", enter),
        characters=len(text),
        enter=enter,
    )


def press_keys(keys: list[str]) -> dict[str, Any]:
    from ydev_pilot.agent.commands import Command

    return _act(lambda executor: executor.run(Command("press", keys=tuple(keys))), keys=keys)


def scroll(direction: str, amount: int = 5, target: str | None = None) -> dict[str, Any]:
    from ydev_pilot.agent.commands import Command

    command = Command("scroll", target or "", direction=direction, amount=amount)
    return _act(lambda executor: executor.run(command), direction=direction, amount=amount)


def open(what: str) -> dict[str, Any]:
    from ydev_pilot.agent.commands import Command

    command = Command("goto" if urlsplit(what).scheme in {"http", "https"} else "open", what)
    return _act(lambda executor: executor.run(command), what=what)


def point(target: str, note: str = "") -> dict[str, Any]:
    if _get_runtime().overlay is None:
        from ydev_pilot.agent.result import CommandFailed

        return _failed(
            CommandFailed(
                "The overlay is not running",
                "error",
                fix='Run ydev-pilot point "<target>" in a terminal to open the overlay.',
            )
        )
    from ydev_pilot.agent.commands import Command

    command = Command("point", target, text=note)
    return _act(lambda executor: executor.run(command), x=0, y=0, note=note)


def say(text: str) -> dict[str, Any]:
    try:
        _refuse_while_asking()
        runtime = _get_runtime()
        # The overlay shows the text, also where nothing can speak it.
        silent = runtime.overlay is not None and not runtime.has_voice()
        speaker = None if silent else runtime.tts or runtime.get_voice().speaker()
        runtime.bus.emit("say", text=text)
        if speaker is not None:
            speaker.speak(text)
        return {"ok": True, "text": text, "spoken": speaker is not None}
    except Exception as exc:
        return _failed(exc)


def listen(seconds: float = 8.0) -> dict[str, Any]:
    """Return what the user says, as soon as the sentence is over. Waits seconds for the start."""
    try:
        runtime = _get_runtime()
        if runtime.stt is None or runtime.listener is None:
            transcript = runtime.get_voice().hear(seconds)
        else:
            audio, sample_rate = runtime.listener(seconds)
            transcript = runtime.stt.transcribe(audio, sample_rate)
        runtime.bus.emit("transcript", text=transcript)
        return {"ok": True, "text": transcript, "seconds": seconds}
    except Exception as exc:
        return _failed(exc)


def route(request: str, context: str = "") -> str:
    """Tell what a request wants: act, show, answer or ask. context is the conversation so far.

    It needs no look at the screen, and no model when the request is a plain command. Raises when
    the decision model cannot answer.
    """
    from ydev_pilot.agent import route as router

    runtime = _get_runtime()
    can_answer = runtime.get_optional_brain() is not None
    with ledger.task():
        return runtime.stop.during(
            lambda: router.route(
                request,
                context,
                runtime.get_decider(),
                runtime.bus,
                can_answer=can_answer,
                blind=_remote(runtime),
                decision_log=_decision_log(runtime),
            )
        )


def _watch_takeover(runtime: Runtime, mode: str) -> AbstractContextManager[Any]:
    """Pause the kill switch when the user moves the mouse during an active task."""
    if mode == "show" or runtime.config.get("dry_run") or not runtime.config.get("takeover", True):
        return nullcontext()
    if runtime._actuator is not None and not hasattr(runtime._actuator, "backend"):
        return nullcontext()
    try:
        actuator = runtime.get_actuator()
        backend = getattr(actuator, "backend", None)
        position = getattr(backend, "position", None)
        if not callable(position):
            return nullcontext()
        position()
    except Exception:
        return nullcontext()
    from ydev_pilot.safety.takeover import TakeoverWatcher

    before = getattr(actuator, "last_input", 0.0)

    def mouse_free() -> bool:
        """Only buttons that need no mouse so far. The first real input ends it for this task."""
        return bool(getattr(runtime._elements, "direct", False)) and (
            getattr(actuator, "last_input", 0.0) == before
        )

    return TakeoverWatcher(
        runtime.stop, position, actuator=actuator, bus=runtime.bus, mouse_free=mouse_free
    )


def _handover_report(command: Command, step: StepResult) -> str:
    if command.action in {"type", "set", "search"}:
        where = command.target or "the active window"
        outcome = "succeeded" if step.ok else f"failed with {step.code}"
        return f"{command.action} on {where} {outcome}."
    return step.summary if step.ok else f"{step.error} {step.reason}".strip()


def run_task(
    goal: str,
    mode: str = "do",
    max_steps: int = 25,
    context: str = "",
    app: str | None = None,
    max_seconds: float | None = None,
    max_actions: int | None = None,
) -> dict[str, Any]:
    """Finish a whole request. context is the conversation so far, kept apart from the request.

    app keeps every step inside the windows of that app. max_seconds defaults to the
    configured max_seconds, where 0 means no time limit. max_actions defaults to the
    configured max_actions, where 0 means no limit, and also counts commands without a model.
    """
    try:
        runtime = _get_runtime()
    except Exception as exc:
        return _failed(exc)
    from ydev_pilot.agent.commands import parse
    from ydev_pilot.agent.followup import follow_up, remember
    from ydev_pilot.agent.instant import carry_out
    from ydev_pilot.agent.result import failure
    from ydev_pilot.agent.scope import ActionBudget, ScopedWindows, scoped
    from ydev_pilot.history import recorded_task
    from ydev_pilot.report import logged_run

    app = (app or "").strip()
    with (
        logged_run(runtime.bus, goal, runtime.config, scope=app),
        recorded_task(runtime.bus, goal, mode, runtime.config) as task,
        _watch_takeover(runtime, mode),
        ledger.task(),
        _own_budget(),
    ):
        try:
            _refuse_while_asking()
            if max_seconds is None:
                max_seconds = float(runtime.config.get("max_seconds") or 0)
            if max_actions is None:
                max_actions = int(runtime.config.get("max_actions") or 0)
            _task_budget.set(ActionBudget(max_actions))
            windows = scoped(runtime.windows, app)
            if isinstance(windows, ScopedWindows):
                # Before any model starts: an app without a window ends the task at once.
                windows.bring_forward()
            commands = follow_up(goal)
            if commands is None:
                commands = parse(goal)
            if mode == "do" and not runtime.config.get("dry_run"):
                if not commands and (summed := _sum(windows, goal)) is not None:
                    task.result = asdict(summed)
                    return _answer(summed)
                commands = _ready_notes(windows, goal, commands)
            if _remote(runtime):
                result = _remote_task(
                    runtime, goal, mode, max_steps, context, max_seconds, windows, commands
                )
                task.result = asdict(result)
                return _answer(result)
            hand_over = runtime.config.get("planner", "decision") == "llm" and mode == "do"
            rememberable = False
            if commands:
                if hand_over:
                    trace: list[tuple[Command, StepResult]] = []
                    result = carry_out(
                        commands,
                        _executor(windows),
                        show=mode == "show",
                        model_fallback=True,
                        trace=trace,
                    )
                    missed = not result.ok and result.code in {"not_found", "unverified"}
                    found_by_eyes = result.ok and any(step.how == "eyes" for _, step in trace)
                    rememberable = result.ok and not found_by_eyes
                else:
                    trace = []
                    result = carry_out(commands, _executor(windows), show=mode == "show")
                    missed = found_by_eyes = False
                    rememberable = result.ok
                if hand_over and (missed or found_by_eyes):
                    from ydev_pilot.agent.loop import AgentLoop as RuntimeAgentLoop

                    attempted = [
                        command for command, step in trace if step.ok or step.code == "unverified"
                    ]
                    reports = " ".join(_handover_report(command, step) for command, step in trace)
                    note = f"Fixed commands ran first. {reports}"
                    loop = _loop(runtime, mode, windows)
                    assert isinstance(loop, RuntimeAgentLoop)
                    result = loop.run(
                        goal,
                        mode,
                        max_steps,
                        f"{context}\n{note}".strip(),
                        max_seconds,
                        prior_attempts=attempted,
                        prior_results=[
                            step for _, step in trace if step.ok or step.code == "unverified"
                        ],
                        prior_proven=any(step.ok for _, step in trace),
                        **_reminder(runtime, loop),
                    )
            else:
                loop = _loop(runtime, mode, windows)
                result = loop.run(
                    goal, mode, max_steps, context, max_seconds, **_reminder(runtime, loop)
                )
            if commands and rememberable:
                remember(commands)
        except Exception as exc:
            # The loops report how they end. This one could not start.
            result = failure(exc)
            runtime.bus.emit("done", **asdict(result))
        task.result = asdict(result)
    return _answer(result)


def _remote_task(
    runtime: Runtime,
    goal: str,
    mode: str,
    max_steps: int,
    context: str,
    max_seconds: float,
    windows: WindowSource,
    commands: list[Command] | None,
) -> AgentResult:
    """Do what needs no model on this computer. Only then ask for a window and let one see it."""
    from ydev_pilot.agent.followup import remember
    from ydev_pilot.agent.instant import carry_out
    from ydev_pilot.agent.loop import AgentLoop as RuntimeAgentLoop

    trace: list[tuple[Command, StepResult]] = []
    if commands:
        result = carry_out(
            commands, _executor(windows), show=mode == "show", model_fallback=True, trace=trace
        )
        if result.ok:
            remember(commands)
        if result.ok or result.code not in {"not_found", "unverified"}:
            return result
    if mode == "do" and not trace:
        _open_named(windows, goal)
    loop = _loop(runtime, mode, _choose_window(runtime, windows, goal))
    tried: dict[str, Any] = {}
    if trace and isinstance(loop, RuntimeAgentLoop):
        # Only what was asked for and how it ended. The reports can name other windows.
        reports = " ".join(
            f"{command.action}: {'done' if step.ok else step.code}." for command, step in trace
        )
        context = f"{context}\nFixed commands ran first. {reports}".strip()
        tried = {
            "prior_attempts": [
                command for command, step in trace if step.ok or step.code == "unverified"
            ],
            "prior_proven": any(step.ok for _, step in trace),
            "prior_results": [
                step for _, step in trace if step.ok or step.code == "unverified"
            ],
        }
    return loop.run(goal, mode, max_steps, context, max_seconds, **tried)


def _reminder(runtime: Runtime, loop: AgentLoop | DecisionLoop) -> dict[str, Any]:
    """The past tasks for the language model of loop. Empty when there is nothing to tell it."""
    from ydev_pilot.history import recent_text, visible_to

    past = recent_text(runtime.config)
    past = visible_to(loop.brain, past) if past else ""
    return {"past_tasks": past} if past else {}


def _answer(result: AgentResult) -> dict[str, Any]:
    response: dict[str, Any] = {
        "ok": result.ok,
        "summary": result.summary,
        "steps": result.steps,
        "reason": result.reason,
        "code": result.code,
    }
    if not result.ok:
        response.update(error=result.summary, fix=result.fix)
    return response


def _loop(
    runtime: Runtime, mode: str, windows: WindowSource | None = None
) -> AgentLoop | DecisionLoop:
    from ydev_pilot.perception.only_window import ChosenWindow

    chosen = isinstance(windows, ChosenWindow)
    if _remote(runtime) and not chosen:
        raise RuntimeError("A remote model needs a window that the person allowed")
    planner = str(runtime.config.get("planner", "decision"))
    if planner not in {"decision", "llm"}:
        raise ValueError("planner must be 'decision' or 'llm'")
    # Without a confirmer of the caller, the loops ask in the overlay through _ask, which holds
    # every other call back while the question is open.
    confirm = _task_confirmer.get() or (_ask if runtime.overlay is not None else None)
    common: dict[str, Any] = {
        "overlay": runtime.overlay,
        "confirm": confirm,
        "tts": runtime.tts,
        "bus": runtime.bus,
        "policy": _policy(runtime),
        "stop": runtime.stop,
        "max_side": int(runtime.config.get("max_side", 1280)),
        "log_path": _log_path(runtime),
        "instructions": str(runtime.config.get("instructions", "")),
        "windows": windows or runtime.windows,
    }
    executor = _executor(windows)
    screen, elements, eyes, brain = _senses(runtime, windows or runtime.windows)
    hands = (screen, eyes, runtime.get_actuator())
    if planner == "llm" and mode != "auto":
        from ydev_pilot.agent.loop import AgentLoop

        return AgentLoop(
            runtime.get_brain(),
            *hands,
            executor=executor,
            lookahead=int(runtime.config.get("lookahead_steps") or (12 if chosen else 1)),
            without=(
                frozenset({"open"}) if chosen and runtime.consent.required else frozenset()
            ),
            repeats=chosen,
            **common,
        )
    from ydev_pilot.agent.decision import DecisionLoop

    return DecisionLoop(
        runtime.get_decider(),
        elements,
        *hands,
        brain=brain,
        act_min_confidence=float(runtime.config.get("act_min_confidence", 0.6)),
        decision_log=_decision_log(runtime),
        executor=executor,
        **common,
    )


def status() -> dict[str, Any]:
    try:
        runtime = _get_runtime()
        return {
            "ok": True,
            "version": __version__,
            "profile": runtime.config.get("profile"),
            "stopped": runtime.stop.stopped,
            "overlay": runtime.overlay is not None,
            "voice": runtime.has_voice(),
        }
    except Exception as exc:
        return _failed(exc)


def last_run() -> dict[str, Any]:
    """Return what `ydev-pilot logs` prints. Before the first run the log is empty, with a note."""
    from ydev_pilot import report

    try:
        log = report.last_run(_get_runtime().config)
    except Exception as exc:
        return _failed(exc)
    if log is None:
        return {"ok": True, "log": "", "note": "Nothing has been run yet."}
    return {"ok": True, "log": log, "note": ""}
