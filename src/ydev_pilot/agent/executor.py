"""Do one command on the real screen and prove what it did.

After every action the window is compared with how it was before. A result is only ok when a state,
a text or the picture shows it, or when nothing had to be done.
"""

import dataclasses
import json
import os
import re
import sys
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, urlsplit

from PIL import Image

from ydev_pilot import diagnostics, ledger
from ydev_pilot.a11y.types import Element, ElementSource
from ydev_pilot.actions.apps import open_target
from ydev_pilot.agent.cache import RadixCache
from ydev_pilot.agent.commands import Command
from ydev_pilot.agent.dates import entries
from ydev_pilot.agent.finder import (
    Finder,
    How,
    Spot,
    same_app,
    short,
    spot_of,
    title,
    usable,
)
from ydev_pilot.agent.phrases import SITES, WEB_SEARCH
from ydev_pilot.agent.result import (
    COVERED,
    DIALOG,
    DRAFT,
    FOCUS,
    HELD,
    MENU,
    NOTHING,
    OUTSIDE_INPUT,
    PARTIAL,
    RECIPIENT,
    UNCERTAIN,
    CommandFailed,
    WindowGone,
    failure,
)
from ydev_pilot.agent.scene import (
    ENTRIES,
    Box,
    Place,
    Scene,
    center,
    changed,
    control_at,
    desktop_box,
    dirty_box,
    distance,
    holds,
)
from ydev_pilot.agent.scope import ActionBudget
from ydev_pilot.agent.sums import CLEAR
from ydev_pilot.agent.targets import (
    BACK,
    CONTROLS,
    FORWARD,
    SAME,
    SEARCH,
    STATES,
    Reading,
    clean,
    exact,
    nearest_names,
    normal,
    same_name,
    split_kind,
    window_named,
)
from ydev_pilot.events import EventBus
from ydev_pilot.interfaces import (
    Actuator,
    Brain,
    Grounder,
    ModelError,
    Overlay,
    Point,
    Screen,
    Shot,
)
from ydev_pilot.perception.change import (
    ScreenSignature,
    difference,
    motion,
    moved_on,
    sign,
    wait_until_still,
    what_moved,
)
from ydev_pilot.perception.screen import downscale
from ydev_pilot.perception.windows import Window, WindowSource, dialog_over
from ydev_pilot.providers.openai_compat import vision_message
from ydev_pilot.safety.consent import Consent
from ydev_pilot.safety.killswitch import KillSwitch, PausedError, StoppedError
from ydev_pilot.safety.policy import (
    SENDS,
    UNREAD,
    Deed,
    PolicyDecision,
    SafetyPolicy,
    forwards,
    is_system_dialog,
    press_risk,
)

_EFFECT_S = 1.5  # how long an action may take to show something
_TOLD_S = 1.5  # how much longer when the program itself says whether it worked
_OPEN_S = 15.0
_SCROLLS = 12
#: The keys that bring the caret to the end of a text.
_TO_END = ["cmd", "down"] if sys.platform == "darwin" else ["ctrl", "end"]
#: A page glides to its new place.
_REVEAL_S = 0.3
_MENU_GONE_S = 1.0  # how long a menu may take to fade away
#: Waits for a window that covers a control to go away. After the last one the person has to act.
_UNCOVER_S = (0.5, 1.0, 2.0, 4.0)
#: How long a look at the window with the keyboard holds. Keys come in bursts far apart.
_FOCUS_S = 0.01
#: A second click on one of these does the same as the first one.
_REPEATABLE = {"tab", "link", "listitem", "treeitem", "radio", "textbox"}
_FIELDS = {"textbox", "combobox"}
_FILE = re.compile(r"\.[a-z]\w{1,4}$", re.IGNORECASE)
#: What Finder leaves unmarked when it lets a name be changed: of "a.txt.txt" it marks only "a".
_ENDINGS = re.compile(r"(?:\.[a-z]\w{1,4})+", re.IGNORECASE)
#: From this height on a field holds a text of many lines.
_TALL = 80
_BROWSER = re.compile(
    r"firefox|chrom|\bedge\b|safari|brave|opera|vivaldi|epiphany|konqueror|librewolf", re.I
)
#: How the eyes are asked for a control that holds a state, a value or a text. Measured on settings
#: pages of three systems: with the bare name Deixis finds 14 of 28 such controls, with these 27.
_SWITCH = "the checkbox or switch for {}"
_VALUE = "the value box for {}"
_FIELD = "the text field for {}"
#: Commands that change nothing on the computer, so no action budget counts them.
_PASSIVE = {"point", "wait"}
#: Actions that often close the window they act in: OK, Import, Escape.
_MAY_CLOSE = {"click", "press_keys", "drag", "drag_between"}
#: How long the window for a file may take for each of its steps.
_PANEL_S = 4.0
#: Shortcuts that work without a window.
_GLOBAL_KEYS = {"win", "cmd", "alt", "mod", "print_screen"}
_YES_NO = {
    "type": "object",
    "properties": {"answer": {"type": "string", "enum": ["yes", "no", "unclear"]}},
    "required": ["answer"],
}


@dataclass(frozen=True)
class StepResult:
    """What became of one command.

    error says what went wrong, reason why and fix what the user can do. how tells what found the
    control or did the work. changed means that something on the screen is different now. cause
    names what was in the way, and state what a failure left behind, both as in agent.result.
    """

    ok: bool
    summary: str
    error: str = ""
    changed: bool = False
    how: How = ""
    code: str = "done"
    reason: str = ""
    fix: str = ""
    point: Point | None = None
    cause: str = ""
    state: str = ""


@dataclass(frozen=True)
class _Written:
    """A text that waits for its Enter, and where it was written."""

    text: str
    window: Window | None
    spot: Spot | None


class _LookAgain(Exception):
    """The user has answered a question, and the screen may be a different one now."""


class _NothingSent(Exception):
    """error came up before the first key went out."""

    def __init__(self, error: CommandFailed) -> None:
        super().__init__(str(error))
        self.error = error


class Executor:
    def __init__(
        self,
        screen: Screen,
        elements: ElementSource,
        windows: WindowSource,
        eyes: Grounder,
        hands: Callable[[], Actuator],
        *,
        ask: Callable[[str], bool],
        stop: KillSwitch | None = None,
        policy: SafetyPolicy | None = None,
        bus: EventBus | None = None,
        overlay: Overlay | None = None,
        brain: Brain | None = None,
        launch: Callable[[str], None] = open_target,
        log_path: Path | None = None,
        cache: RadixCache | None = None,
        before_act: Callable[[Place | None], None] | None = None,
        a11y_actions: str = "auto",
        budget: ActionBudget | None = None,
        consent: Consent | None = None,
    ) -> None:
        self.stop = stop or KillSwitch()
        self.bus = bus or EventBus()
        self.windows = windows
        self.policy = policy or SafetyPolicy()
        self.consent = consent or Consent(lambda: self.policy.approve_all)
        self.ask = ask
        self.overlay = overlay
        self.finder = Finder(
            screen,
            elements,
            windows,
            eyes,
            stop=self.stop,
            bus=self.bus,
            clear_ring=self.clear_ring,
            # Only the overlay of `ydev-pilot up` has a bar.
            bar=getattr(overlay, "bar", lambda: None),
            cache=cache,
        )
        self.brain = brain
        self.launch = launch
        self.log_path = log_path
        self.before_act = before_act
        self.budget = budget
        mode = a11y_actions.strip().lower()
        self._a11y_actions = mode if mode in {"auto", "always", "turbo", "off"} else "auto"
        self.step = 0
        self._hands = hands
        self._doing: tuple[str, dict[str, Any]] = ("", {})
        self._approved = ""
        # The questions answered with yes in this command, each with the screen it was asked on.
        self._yes: dict[str, ScreenSignature] = {}
        self._risky_yes = False
        self._reasked = False
        self._pressed = 0
        self._acted = False
        #: Set while another planned action follows, which looks at the screen again by itself.
        self.more_follows = False
        #: Tells that the press that is on its way worked.
        self._until: Callable[[], bool] | None = None
        self._checked_place = False
        self._opening: tuple[Scene, Scene, Callable[[], None], Place] | None = None
        #: Whether anything went out to the computer since this executor was made.
        self.touched = False
        #: A name that has to be in the window, such as the person a message is for.
        self.expected = ""
        self._will_send = False
        self._written: _Written | None = None
        self._waited = False

    @property
    def hands(self) -> Actuator:
        hands: Actuator = ledger.timed_actuator(self._hands())
        return hands

    # One command

    def run(self, command: Command) -> StepResult:
        """Do a command once. It starts again with a new look when the user took over meanwhile."""
        work = partial(getattr(self, f"_do_{command.action}"), command)
        return self._reported(*command_event(command), work)

    def write(self, text: str, target: str = "", enter: bool = False) -> StepResult:
        """Type a text and press Enter after it, but only while the text still stands there."""
        self._will_send, self._written = enter, None
        try:
            typed = self.run(Command("type", target, text=text))
            if not typed.ok or not enter or self.policy.dry_run:
                return typed
            sent = self.run(Command("press", keys=("enter",)))
            if sent.ok:
                return typed
            # The text is there, whatever became of Enter. Typed again, it would be there twice.
            pressed = self._acted or sent.state == UNCERTAIN
            return replace(sent, state=UNCERTAIN if pressed else PARTIAL)
        finally:
            self._will_send, self._written = False, None

    def click_on(
        self,
        target: str,
        button: str = "left",
        double: bool = False,
        until: Callable[[], bool] | None = None,
    ) -> StepResult:
        """Click a control that the caller names, with any mouse button.

        until tells that a press without the mouse worked, so no picture has to be compared.
        """
        arguments = {"target": target, "button": button, "double": double}

        def click() -> StepResult:
            scene = self._look(to_press=button == "left" and not double)
            return self._press(*self._in_view(target, scene), button, double)

        self._until = until
        try:
            return self._reported("click", arguments, click)
        finally:
            self._until = None

    def click_at(self, x: int, y: int, button: str = "left", double: bool = False) -> StepResult:
        """Click a place that the caller chose, in whatever window is there."""

        def click() -> StepResult:
            front = self.windows.target()
            self._clear_ends([front.box] if front is not None else [], (x, y))
            scene = self.finder.look_at((x, y))
            if (
                self._one_window
                and front is not None
                and scene.window is not None
                and scene.window.id != front.id
                and not self._floats_on(scene.window, front)
            ):
                # The caller saw one window only, and something else lies on that place of it.
                covered = Spot((x, y), "that place", "system")
                self._wait_uncovered(self.finder.now(), covered, scene.window, "click")
            element = control_at((x, y), scene.elements)
            name = element.name if element and element.name else f"{x},{y}"
            return self._press(scene, Spot((x, y), name, "system", element), button, double)

        arguments = {"target": None, "x": x, "y": y, "button": button, "double": double}
        return self._reported("click", arguments, click)

    def choose_file(self, path: str) -> StepResult:
        """Choose a file in the window that asks for one, and close that window with Open."""
        name = path.rsplit("/", 1)[-1]

        def choose() -> StepResult:
            scene = self._look()
            source = getattr(self.windows, "source", self.windows)
            asks = getattr(source, "file_panel", None)
            panel = asks(scene.window) if callable(asks) and scene.window is not None else None
            if panel is None:
                raise CommandFailed(
                    "No window asks for a file, so I did not choose one.",
                    "not_found",
                    "The program has to ask for the file first.",
                    "Click the button that attaches or opens a file, then choose it.",
                )
            self._permit("type", scene, f"Choose the file {name}", text=path)
            if self.policy.dry_run:
                return StepResult(True, f"Would choose {name}.", how="keyboard")
            self.clear_ring()
            self._go_to(panel, path, scene)
            if not self._soon(panel.ready):
                raise _unproven(
                    f"I went to {name}, but the window does not offer to open it.",
                    "The program may not take this kind of file.",
                    "Look at the window. Choose another file, or press Escape to close it.",
                )
            panel.confirm()
            if not self._soon(lambda: not panel.shown()):
                raise _unproven(f"I pressed Open for {name}, but the window is still there.")
            return StepResult(True, f"Chose the file {name}.", changed=True, how="closed")

        return self._reported("choose_file", {"file": name}, choose)

    def _go_to(self, panel: Any, path: str, scene: Scene) -> None:
        """Write the whole path into the field that the window has for it.

        Typed into the window itself, the first letters are lost while that field opens. And the
        shortcut counts each time: pressed with the field open, it opens it once more afterwards.
        """

        def writes() -> None:
            if panel.path() is None:
                raise CommandFailed(
                    "The field for the path lost the keyboard, so I stopped.",
                    "needs_user",
                    "Another window or field took it.",
                    "Look at the window, then try again.",
                    FOCUS,
                )

        if not panel.path_box():
            self.touched = True
            with self._keys_for(scene.window):
                self.hands.press_keys(["cmd", "shift", "g"])
        if not self._soon(lambda: panel.path() is not None):
            raise _unproven("The window for the file did not open its field for a path.")
        self.touched = self._acted = True
        panel.clear_path()
        guarding = getattr(self.hands, "guarding", None)
        with guarding(writes) if callable(guarding) else nullcontext():
            writes()
            self.hands.type_text(path)
            if not self._soon(lambda: panel.path() == path):
                raise _unproven("The path did not arrive whole, so I did not go there.")
            self.hands.press_keys(["enter"])
        if not self._soon(lambda: not panel.path_box()):
            raise _unproven("The window for the file did not go to that path.")

    def _soon(self, there: Callable[[], bool]) -> bool:
        """Whether this becomes true within a few seconds."""
        end = time.monotonic() + _PANEL_S
        while not there():
            self._unless_stopped()
            if time.monotonic() >= end:
                return False
            time.sleep(0.05)
        return True

    def drag_between(self, start: tuple[int, int], end: tuple[int, int]) -> StepResult:
        """Drag between two desktop points after checking the front window and visible effect."""

        def drag() -> StepResult:
            scene = self._look()
            window = scene.window
            covered = (
                min(start[0], end[0]) - 8,
                min(start[1], end[1]) - 8,
                abs(end[0] - start[0]) + 16,
                abs(end[1] - start[1]) + 16,
            )
            self._clear_ends([scene.box or covered, covered], start, end)
            if window is None or any(
                (top := self.finder.window_at(point)) is None or top.id != window.id
                for point in (start, end)
            ):
                raise CommandFailed(
                    "Both drag points must be inside the active window.",
                    "not_found",
                    "A drag point would land outside the window in front.",
                    "Choose two points inside the active window.",
                )
            start_element = control_at(start, scene.elements)
            end_element = control_at(end, scene.elements)
            first = Spot(
                start,
                start_element.name
                if start_element and start_element.name
                else f"{start[0]},{start[1]}",
                "accessibility" if start_element else "system",
                start_element,
            )
            last = Spot(
                end,
                end_element.name if end_element and end_element.name else f"{end[0]},{end[1]}",
                "accessibility" if end_element else "system",
                end_element,
            )
            self._permit("press", scene, f"Drag {first.name} to {last.name}", last)
            self._show(first, "Drag from here")
            point = self._show(last, "Drag here")
            if self.policy.dry_run:
                return StepResult(True, "Would drag between the two points.", how="system")

            scene = self._wake(scene)
            self.hands.move(*start)
            self.clear_ring()
            before = self.finder.settle(scene)
            self.touched = True
            self.hands.drag(start, end)
            self._acted = True
            shot = wait_until_still(
                self.finder.capture, check=self._unless_stopped, box=covered
            )
            if difference(before.shot, shot, covered) == 0:
                raise _unproven(
                    "I dragged between the points, but the covered area did not change."
                )
            after = self.finder.read(self.windows.target(), shot)
            self.finder.record_change(before, after)
            # Without the name, a model that missed its aim drags the next thing as well.
            done = "Dragged between the two points. Look again to see where it landed."
            if start_element and start_element.name:
                done = f"Dragged {first.name} to {last.name}. Look again to see where it landed."
            return StepResult(
                True,
                done,
                changed=True,
                how="system",
                point=point,
            )

        return self._reported("drag_between", {"from": start, "to": end}, drag)

    def find(self, target: str) -> Spot:
        """Find a control without touching it."""
        return self._uninterrupted(lambda: self.finder.find(target, self._look(False))[1])

    def _uninterrupted(self, work: Callable[[], Any]) -> Any:
        while True:
            self.stop.wait()
            try:
                return work()
            except (PausedError, _LookAgain):
                continue

    def _reported(
        self, action: str, arguments: dict[str, Any], work: Callable[[], StepResult]
    ) -> StepResult:
        begun = time.monotonic()
        self.finder.invalidate()
        self._doing, self._approved, self._pressed = (action, arguments), "", 0
        self._yes, self._risky_yes, self._reasked = {}, False, False
        self._checked_place = self._acted = self._waited = False
        before, self.touched = self.touched, False
        self.report("planned")
        try:
            if self.budget is not None and action not in _PASSIVE:
                # Counted before the work, so an action that fails or restarts counts once.
                self.budget.spend()
            # A yes given in this command ends with it.
            with self.consent.command():
                result = self._uninterrupted(work)
        except StoppedError:
            self.report("failed", error="Task stopped")
            raise
        except Exception as exc:
            result = self._closed_by_it(action, exc) or replace(
                self._failed(exc), state=UNCERTAIN if self.touched else NOTHING
            )
        finally:
            self.touched = self.touched or before
        status = "done" if result.ok else "denied" if result.code == "declined" else "failed"
        seconds = round(time.monotonic() - begun, 2)
        self.finder.invalidate()
        self.report(
            status, error=result.error, how=result.how, seconds=seconds, cause=result.cause,
            state=result.state, code="" if result.ok else result.code,
        )  # fmt: skip
        return result

    @staticmethod
    def _failed(exc: Exception) -> StepResult:
        ended = failure(exc)
        error = ended.summary
        return StepResult(
            False, error, error, code=ended.code, reason=ended.reason, fix=ended.fix,
            cause=ended.cause,
        )  # fmt: skip

    def _closed_by_it(self, action: str, exc: Exception) -> StepResult | None:
        """A window that closes right after a click or a key is what the click or key did.

        Called a failure, it would be done a second time, in another window.
        """
        if not isinstance(exc, WindowGone) or not self._acted or action not in _MAY_CLOSE:
            return None
        return StepResult(
            True, "Done, and the window closed. Look at the program again.", changed=True,
            how="closed",
        )  # fmt: skip

    def report(self, status: str, *, error: str = "", **details: Any) -> None:
        """Tell everybody who listens what happens, and keep it in the action log."""
        action, arguments = self._doing
        reported = dict(arguments)
        if "text" in reported:
            if action != "say":
                # Only the files that leave typed text out listen to this.
                self.bus.emit("typed", text=str(reported["text"]))
            reported["text"] = "[text omitted]"
        record = {
            "status": status, "action": action, "arguments": reported, "step": self.step,
            "error": error, **{key: value for key, value in details.items() if value},
        }  # fmt: skip
        self.bus.emit("action", **record)
        if self.log_path is None:
            return
        record = {
            "v": ledger.SCHEMA_VERSION, "kind": "action",
            "time": datetime.now(timezone.utc).isoformat(), **record,
        }  # fmt: skip
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    # Showing and asking

    def clear_ring(self) -> None:
        if self.overlay is not None:
            self.overlay.clear()

    def _clear_the_way(self, scene: Scene, spot: Spot) -> bool:
        """Have the bar of Ydev Pilot step aside when it lies on the control."""
        step_aside = getattr(self.overlay, "step_aside", None)
        if step_aside is None:
            return False
        top = self.finder.window_at(spot.place)
        if top is None or not top.own:
            return False
        control = _control_box(scene, spot.place) or (*spot.place, 1, 1)
        # An app without names is one large control, so the place itself comes last.
        step_aside(scene.box or control, control, (*spot.place, 1, 1))
        top = self.finder.window_at(spot.place)
        return top is None or not top.own

    def _clear_ends(
        self, areas: list[tuple[int, int, int, int]], *ends: tuple[int, int]
    ) -> None:
        """Have the bar of Ydev Pilot step aside when it lies on a place that the caller chose."""
        step_aside = getattr(self.overlay, "step_aside", None)
        if step_aside is None:
            return
        for end in ends:
            top = self.finder.window_at(end)
            if top is not None and top.own:
                step_aside(*areas, (*end, 1, 1))

    def _show(self, spot: Spot, label: str, *, glide: bool = True) -> Point:
        point = Point(*spot.place, box=spot.element.box if spot.element else None, note=label)
        self.bus.emit("point", point=point, target=spot.name, note=label)
        if self.overlay is not None:
            self.overlay.show_point(point, label)
            # The action at the point starts once the ghost cursor arrives there.
            if glide:
                with ledger.span("pointer_glide", via="ghost"):
                    self.overlay.glide_to(point)
        return point

    def _permit(
        self,
        deed: Deed,
        scene: Scene,
        what: str,
        spot: Spot | None = None,
        *,
        name: str = "",
        text: str = "",
        keys: tuple[str, ...] = (),
    ) -> None:
        """Ask before something risky. After a yes the command starts again with a new look."""
        if spot is not None and self._clear_the_way(scene, spot):
            raise _LookAgain
        forwarding = deed != "type" and self._forwarding(scene, spot, keys)
        if forwarding:
            self._check_marked(scene)
        else:
            self._check_expected(scene, spot)
        name, role = (spot.name, spot.role) if spot else (name, "")
        closes_window = bool(spot and spot.element and spot.element.closes_window)
        judged = self.policy.judge(
            deed,
            name=name,
            role=role,
            text=text,
            keys=keys,
            window=scene.window,
            closes_window=closes_window,
        )
        if judged.forbidden:
            raise _for_the_user(scene.window, judged.reason)
        if forwarding:
            # Also in the auto mode: nothing on the screen tells the program who gets it.
            judged = PolicyDecision(True, True, UNREAD)
            to = _quoted(self.expected) if self.expected.strip() else "everyone marked"
            # The list is a window without a title of its own.
            what = f"Forward to {to} in {scene.window.app if scene.window else 'the window'}"
        if self.policy.approve_all and spot is not None and self._reopens(spot.place):
            what += " (this opens the menu again first)"
        question = f"{what}? {judged.reason}".strip()
        if not judged.confirmation_required or self.policy.dry_run:
            return
        moving = motion(self.finder.capture, scene.shot, scene.box)
        now = _signature(scene.window, scene.shot, spot, moving)
        if question in self._yes:
            # The eyes may have looked since the scene was taken, so look once more right now.
            latest = _signature(scene.window, self.finder.capture(), spot, moving)
            if not any(moved_on(self._yes[question], then) for then in (now, latest)):
                return
            # The yes was for another screen. Ask once more, and never act on the old one.
            asked = self._yes[question]
            self._approved = ""
            self._yes.clear()
            self.report(
                "approval_dropped",
                error="The screen changed after the yes, so I asked again.",
                changed=[what_moved(asked, then) for then in (now, latest)],
            )
            if self._reasked:
                raise CommandFailed(
                    "The screen kept changing, so nothing was done.",
                    "unverified",
                    "A yes only counts for the screen it was given for.",
                    "Try again when the window stays as it is.",
                )
            self._reasked = True
        # Until this question has its yes, no earlier one allows anything.
        self.consent.revoke()
        action, arguments = self._doing
        if spot is not None and not self._hidden(scene, spot):
            # Who gets asked sees the place first.
            self._show(spot, "", glide=False)
        self.bus.emit("confirm_request", prompt=question, action=action, arguments=arguments)
        try:
            with ledger.span("confirm_wait"):
                approved = self.ask(question)
        finally:
            # The mark must not be in the picture that tells whether the screen has changed.
            self.clear_ring()
        self.finder.invalidate()
        self.bus.emit("confirm_reply", approved=approved, action=action)
        if not approved:
            raise CommandFailed("You said no, so nothing was done.", "declined", judged.reason)
        self._approved, self._yes[question] = question, now
        self._risky_yes = self._risky_yes or bool(judged.reason)
        self.consent.grant()
        if scene.window is not None and scene.window.focused:
            # Clicking the card took the keyboard, and a window without it is drawn paler. That
            # would pass for another screen, so it gets the keyboard back before the next look.
            self.windows.activate(scene.window)
            wait_until_still(
                self.finder.capture,
                timeout_s=0.6,
                still_s=0.1,
                check=self.stop.check,
                box=scene.box,
            )
            self.finder.invalidate()
        if spot is not None:
            self._open_again(spot.place)
        raise _LookAgain

    def _permit_all(self, deed: Deed, scene: Scene, what: str, **details: Any) -> None:
        """Ask about something harmless, which only approve_all wants to know."""
        if self.policy.approve_all:
            self._permit(deed, scene, what, **details)

    def _said(self, text: str) -> str:
        """The text in a question. Who approves everything gets to read all of it."""
        return f'"{text}"' if self.policy.approve_all else _quoted(text)

    def _reopens(self, place: Place) -> bool:
        """Whether the place came up with the last click, so a question makes it go away."""
        if self._opening is None:
            return False
        before, after, _, _ = self._opening
        was, now = (_control_box(scene, place) for scene in (before, after))
        if was is not None and was == now:
            # A key that only looks different now, such as AC and C of a calculator.
            return False
        return bool(
            difference(before.shot, after.shot, (place[0] - 8, place[1] - 8, 16, 16))
        )

    def _open_again(self, place: Place) -> None:
        """A question takes the focus, and that closes a menu. Open it the same way once more.

        The place came up with the last click, and the window looks as it did before that click.
        """
        if self._opening is None:
            return
        before, opened, click, there = self._opening
        if self._reopens(place):
            around = (place[0] - 8, place[1] - 8, 16, 16)
            if not difference(opened.shot, self.finder.capture(), around):
                return  # the question did not close it
            self.hands.move(*there)
            now = self.finder.settle(self._look())
            if not changed(before, now, there):
                self._effect(now, click, there)

    def _look(
        self, to_act: bool = True, to_press: bool = False, to_type: bool = False
    ) -> Scene:
        direct = self._a11y_actions != "off"
        scene = self.finder.look(
            to_act=to_act, to_press=to_press and direct, to_type=to_type and direct
        )
        if to_act:
            judged = self.policy.judge("press", window=scene.window)
            if judged.forbidden:
                raise _for_the_user(scene.window, judged.reason)
        return scene

    def _sees(self, picture: Image.Image, question: str) -> bool | None:
        """Ask the language model something about a picture that has the answer yes or no."""
        brain = self.brain
        if brain is None or not getattr(brain, "vision", False):
            return None
        text = f'{question} Reply with JSON: {{"answer": "yes"}}, "no" or "unclear".'
        message = vision_message(text, picture, image_first=True)
        # Reasoning models spend their budget thinking; 24 tokens leaves the JSON answer empty.
        reply = self.stop.during(lambda: brain.step([message], [], schema=_YES_NO, max_tokens=512))
        with suppress(ValueError, AttributeError):
            return {"yes": True, "no": False}.get(json.loads(reply.content or "{}").get("answer"))
        return None

    # Staying in the right place

    @property
    def _one_window(self) -> bool:
        """Whether the task sees the picture and the controls of one chosen window alone."""
        from ydev_pilot.perception.only_window import ChosenWindow

        return isinstance(self.windows, ChosenWindow)

    def _blocker(self, scene: Scene, spot: Spot) -> Window | None:
        """The window that would get a click on this control instead of its own window."""
        top = self.finder.window_at(spot.place)
        if top is None or scene.window is None or top.id == scene.window.id:
            return None
        if not same_app(top, scene.window):
            return top
        # A menu belongs to the control. A dialog does not, and the task has not seen it.
        dialog = self._dialog(scene.window) if self._one_window else None
        return top if dialog is not None and dialog.id == top.id else None

    def _hidden(self, scene: Scene, spot: Spot) -> bool:
        """Whether a ring here would point at the window on top, as if that one got the click."""
        return (
            self._one_window
            and not self.finder.presses_directly(scene.window)
            and self._blocker(scene, spot) is not None
        )

    def _dialog(self, window: Window) -> Window | None:
        return dialog_over(window, getattr(self.windows, "source", self.windows))

    def _floats_on(self, top: Window, window: Window) -> bool:
        """Whether this is a menu, a tip or a list of the same program and no dialog."""
        dialog = self._dialog(window)
        return same_app(top, window) and (dialog is None or dialog.id != top.id)

    def _in_the_way(
        self, top: Window, name: str, verb: str, window: Window | None
    ) -> CommandFailed:
        if same_app(top, window) and not top.own:
            return CommandFailed(
                f"A dialog of the program lies on {name}, so I did not {verb}.",
                "needs_user",
                "It has to be answered or closed before the window behind it can go on.",
                "Look again: that shows the dialog.",
                DIALOG,
            )
        return CommandFailed(
            f"{_covering(top)} covers {name}, so I did not {verb}.",
            "needs_user",
            "The click would go into the wrong window."
            if verb == "click"
            else "Another window covers the control.",
            f"Move or close {_covering(top)}, then try again.",
            COVERED,
        )

    def _wait_uncovered(self, scene: Scene, spot: Spot, top: Window, verb: str) -> None:
        """Wait a little for the control to come free. Always raises: to look again, or to fail."""
        failed = self._in_the_way(top, spot.name, verb, scene.window)
        if failed.cause == COVERED:
            diagnostics.covered("Ydev Pilot" if top.own else self._named(top).app)
        if (
            self._waited
            or self._acted  # A new start would do the first half of the command again.
            or failed.cause != COVERED
            or is_system_dialog(self._named(top))
        ):
            raise failed
        self._waited = True
        self.bus.emit("recovery", cause=COVERED, active=True)
        self._show_behind(scene, spot)
        try:
            for pause in _UNCOVER_S:
                self.finder.rest(pause)
                # The card of the bar can open at the very moment of the click.
                self._clear_the_way(scene, spot)
                if self._blocker(scene, spot) is None:
                    raise _LookAgain
        finally:
            self.bus.emit("recovery", cause=COVERED, active=False)
            self._show_behind(None, spot)
        raise failed

    def _show_behind(self, scene: Scene | None, spot: Spot, *, pressed: bool = False) -> None:
        """Show a covered control in a small picture of its window. No scene takes that away.

        Only where the picture holds the window alone: any other shows the window on top. It is
        an extra for the person, so nothing about it can end a step.
        """
        show = getattr(self.overlay, "show_behind", None)
        if show is None or not self._one_window or not getattr(self.overlay, "miniature", False):
            return
        with suppress(Exception):
            if scene is None or scene.window is None:
                show(None)
                return
            from ydev_pilot.interfaces import Behind
            from ydev_pilot.perception.only_window import blurred

            left, top, width, height = scene.window.box
            box = spot.box or (*spot.place, 1, 1)
            shares = (
                (box[0] - left) / width, (box[1] - top) / height, box[2] / width, box[3] / height
            )  # fmt: skip
            image = blurred(scene.shot.image, width, height)
            show(Behind(image, shares, box, scene.window.app, pressed))

    def _press_behind(
        self, scene: Scene, spot: Spot, button: str, double: bool, top: Window
    ) -> tuple[bool, Scene | None]:
        """Press a covered button by its handle, which no window on top of it can catch.

        Only where the picture shows the window alone, so that the effect can be seen. Never for
        anything risky, and never behind a dialog or a question of the system.
        """
        element = spot.element
        if (
            not self._one_window
            or self._a11y_actions == "off"
            or button != "left"
            or double
            or element is None
            or not element.ref
            or element.role != "button"
            or press_risk(spot.name, spot.role)
            or self._risky_yes
            or top.own
            or same_app(top, scene.window)
            or is_system_dialog(self._named(top))
        ):
            return False, None
        self._show_behind(scene, spot)
        after = None
        try:
            pressed, after = self._a11y_invoke(scene, spot, covered=True)
        finally:
            # Without a seen effect it is not shown as done.
            self._show_behind(scene if after is not None else None, spot, pressed=True)
        return pressed, after

    def _named(self, window: Window) -> Window:
        """The window with its name, which a chosen window hides from the task."""
        source = getattr(self.windows, "source", self.windows)
        return next((one for one in source.windows() if one.id == window.id), window)

    def _keeps_keyboard(self, window: Window | None) -> Callable[[], None]:
        """A check for each key: it must not go into another program than the one of window."""
        looked = float("-inf")

        def check() -> None:
            nonlocal looked
            if window is None or time.monotonic() - looked < _FOCUS_S:
                return
            front = next((one for one in self.windows.windows() if one.focused), None)
            if front is not None and not same_app(front, window):
                # The other window stays without a name: the task may not be allowed to know it.
                raise CommandFailed(
                    f"{title(window)} lost the keyboard, so I stopped before the next key.",
                    "needs_user",
                    "Another window is in front, and the keys would go there.",
                    "Look at the window before anything is typed or sent again.",
                    FOCUS,
                )
            looked = time.monotonic()

        return check

    def _wake(self, scene: Scene) -> Scene:
        """Make the program of the window the active one, also when its window lies in front.

        Otherwise the first click only wakes it, the title bar gets its colors, and that would
        pass for the effect of the click.
        """
        window = scene.window
        awake = getattr(getattr(self.windows, "source", self.windows), "awake", None)
        if window is None or window.own or not callable(awake) or awake(window):
            return scene
        self.stop.check()
        self.windows.activate(window)
        wait_until_still(
            self.finder.capture,
            timeout_s=0.6,
            still_s=0.1,
            check=self.stop.check,
            box=scene.box,
        )
        self.finder.invalidate()
        return self.finder.now()

    def _in_front(self, scene: Scene) -> Scene:
        """Text goes to the window with the focus, so that has to be the right one.

        A list of suggestions lies in front of its window and leaves the keyboard there. Only the
        system can tell that from a dialog or a second window, so without its word the text waits.
        """
        scene = self._wake(scene)
        if scene.window is not None and not scene.window.focused:
            source = getattr(self.windows, "source", self.windows)
            keeps = getattr(source, "has_keyboard", None)
            if callable(keeps) and keeps(scene.window):
                return scene
            raise CommandFailed(
                f"I did not type anything, because {title(scene.window)} is not in front.",
                "needs_user",
                "The text would go into another window.",
                "Click the window yourself, then try again.",
                FOCUS,
            )
        return scene

    @contextmanager
    def _keys_for(self, window: Window | None) -> Iterator[None]:
        """Send keys inside the block only while this window has the keyboard."""
        check = self._keeps_keyboard(window)
        try:
            check()
        except CommandFailed as error:
            raise _NothingSent(error) from None
        guarding = getattr(self.hands, "guarding", None)
        with guarding(check) if callable(guarding) else nullcontext():
            yield

    def _check_expected(self, scene: Scene, spot: Spot | None) -> None:
        """Refuse when the name that the caller expects is not at the place of the action.

        A list of conversations names everybody, so only what stands in the column of the text
        field counts, or the title of the window, or a single name in the row of Send.
        """
        # A name of only signs, as "???", is compared as it stands and never passed over.
        wanted = normal(self.expected) or self.expected.strip()
        if not wanted:
            return
        written = self._written.spot if self._written else None
        field = spot if spot is not None and spot.role in _FIELDS else written or _field(scene)
        column = field.box if field is not None else None
        names = [scene.window.title] if scene.window is not None else []
        for element in scene.elements:
            box = element.box
            if element.role in ENTRIES or not element.visible:
                continue
            if column is None:
                # Without a field, as while a voice message is recorded, a list has no column.
                here = not self._in_list(element, scene)
            else:
                here = box[0] < column[0] + column[2] and column[0] < box[0] + box[2]
            if here or self._beside_send(element, scene):
                names.append(element.name)
        if not any(f" {wanted} " in f" {normal(name) or name.strip()} " for name in names):
            raise CommandFailed(
                f"I do not see {short(self.expected)} where this would go, so I did nothing.",
                "needs_user",
                "Another conversation or document may be open now.",
                "Look at the window and open the right one first.",
                RECIPIENT,
            )

    def _list_to_forward(self, scene: Scene) -> tuple[Element, Element] | None:
        """The field and the Forward button of a list of people, which stand above each other.

        A Forward button beside a message has the text field below it, and only opens the list.
        """
        if not self.policy.chats(scene.window):
            return None
        fields = [e for e in scene.elements if e.role in _FIELDS and e.visible]
        return next(
            (
                (field, button)
                for button in scene.elements
                if button.visible and forwards(button.name, button.role)
                for field in fields
                if _one_column(field, button) and field.box[1] + field.box[3] <= button.box[1]
            ),
            None,
        )

    def _forwarding(self, scene: Scene, spot: Spot | None, keys: tuple[str, ...]) -> bool:
        """Whether this sends a message on to the people who are marked in a list."""
        found = self._list_to_forward(scene)
        if found is None:
            return False
        if self.policy.judge("keys", keys=keys, window=scene.window).reason == SENDS:
            return True  # Enter
        return spot is not None and forwards(spot.name, spot.role)

    def _check_marked(self, scene: Scene) -> None:
        """Refuse to forward without a name, or when somebody else is marked in the list.

        That the name stands in the list says nothing: everybody does.
        """
        wanted = normal(self.expected) or self.expected.strip()
        if not wanted:
            if not self.finder.by_name:
                return
            raise CommandFailed(
                "Nobody was named for this message, so I did not forward it.",
                "needs_user",
                "Forward sends it to everyone who is marked.",
                "Give the name of the one person or group as expect.",
                RECIPIENT,
            )
        found = self._list_to_forward(scene)
        if found is not None and any(
            (one.checked or one.selected)
            and one.role not in _FIELDS | {"tab"}
            and _one_column(one, found[0])
            and f" {wanted} " not in f" {normal(one.name) or one.name.strip()} "
            for one in scene.elements
        ):
            raise CommandFailed(
                f"Not only {short(self.expected)} is marked, so I did not forward it.",
                "needs_user",
                "Forward sends it to everyone who is marked.",
                "Look at the list and leave only the right one marked.",
                RECIPIENT,
            )

    @staticmethod
    def _beside_send(element: Element, scene: Scene) -> bool:
        """Whether this stands alone in the row of Send, as the recipient below a preview does.

        An entry at the end of a list can stand in that row too. It has others like it above.
        """
        return not Executor._in_list(element, scene) and any(
            one.role == "button" and one.visible and _one_row(one, element)
            and press_risk(one.name, one.role) == SENDS
            for one in scene.elements
        )  # fmt: skip

    @staticmethod
    def _in_list(element: Element, scene: Scene) -> bool:
        """Whether others of the same kind and width stand above or below it."""
        left, _, width, _ = element.box
        return any(
            other is not element and not _one_row(other, element)
            and other.role == element.role
            and abs(other.box[0] - left) <= 4 and abs(other.box[2] - width) <= 4
            for other in scene.elements
        )  # fmt: skip

    def _keep_draft(self, scene: Scene, spot: Spot | None) -> None:
        """Never send what the person began to write together with the new text."""
        value = spot.element.value if spot is not None and spot.element is not None else None
        if not self._will_send or spot is None or not _wrote(value, spot.name):
            return
        enter = self.policy.judge("keys", name=spot.name, keys=("enter",), window=scene.window)
        if enter.reason == SENDS:
            raise CommandFailed(
                f"{spot.name or 'The field'} already holds a text, so I did not add to it.",
                "needs_user",
                "Enter would send that text as well.",
                "Ask the person what to do with the text that is there.",
                DRAFT,
            )

    def _check_written(self, scene: Scene) -> None:
        """Enter sends whatever the field holds, so it has to be the text that was typed."""
        written = self._written
        if written is None:
            return
        same = scene.window is not None and written.window is not None and (
            scene.window.id == written.window.id
        )
        if written.window is not None and not same:
            there = False
        elif written.spot is None:
            there = _landed(written.text, scene)
        else:
            value = self._value(written.spot, scene)
            there = value is None or _contains(value, written.text) or any(
                e.role in _FIELDS and e.focused and e.value is not None
                and _contains(e.value, written.text)
                for e in scene.elements
            )  # fmt: skip
        if not there:
            raise CommandFailed(
                "The text is not in the field any more, so I did not press Enter.",
                "needs_user",
                "Another conversation, tab or window may be open now.",
                "Look at the window before you send anything.",
                RECIPIENT,
            )

    # Acting and proving

    def _prefer_a11y_actions(self) -> bool:
        """Whether to try direct accessibility actions before pointer/keyboard input."""
        if self._a11y_actions in {"always", "turbo"}:
            return True
        if self._a11y_actions != "auto":
            return False
        return bool(
            os.environ.get("WAYLAND_DISPLAY")
            or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland"
        )

    def _allow_a11y_fallback(self) -> bool:
        return self._a11y_actions in {"auto", "always", "turbo"}

    def _turbo_a11y(self) -> bool:
        return self._a11y_actions == "turbo"

    def _prepare_a11y_target(self, scene: Scene, spot: Spot, verb: str = "click") -> Scene:
        """Pre-send visual safety check: ensure target window is in front and unoccluded."""
        if scene.window is not None:
            front = self.windows.target()
            ready = (
                front is not None
                and front.id == scene.window.id
                and (
                    front.focused
                    or (verb == "click" and self.finder.presses_directly(scene.window))
                    or (verb == "type" and self.finder.types_directly(scene.window))
                )
            )
            if not ready and self.windows.activate(scene.window):
                scene = self.finder.now()
        self._clear_the_way(scene, spot)
        top = self.finder.window_at(spot.place)
        if top is not None and scene.window is not None and not same_app(top, scene.window):
            self.windows.activate(scene.window)
            top = self.finder.window_at(spot.place)
            if top is not None and not same_app(top, scene.window):
                self._wait_uncovered(scene, spot, top, verb)
            scene = self.finder.now()
        return scene

    def _effect(
        self,
        scene: Scene,
        act: Callable[[], None],
        place: Place | None = None,
        seconds: float = _EFFECT_S,
        *,
        move_pointer: bool = True,
        should_wait: Callable[[], bool] | None = None,
        fast_proof: bool = False,
        told: Callable[[], bool] | None = None,
    ) -> Scene | None:
        """Do something and return the desktop afterwards, or None when nothing changed.

        told asks the program itself whether it worked. Then no picture is compared, which can
        take seconds in a window that never stands still.
        """
        self._opening = None
        if place is not None and move_pointer:
            self.hands.move(*place)
        self.clear_ring()
        before = scene if fast_proof or told is not None else self.finder.settle(scene)
        if not self._checked_place and place is not None and move_pointer:
            # The last action may show its effect only now, with another control at this place.
            self._checked_place = True
            was, now = (control_at(place, seen.elements) for seen in (scene, before))
            if (was and (was.role, was.name, was.box)) != (now and (now.role, now.name, now.box)):
                raise _LookAgain
        if self.before_act is not None:
            self.before_act(place)
        touched, self.touched = self.touched, True
        try:
            act()
        except _NothingSent as nothing:
            self.touched = touched
            raise nothing.error from None
        self._acted = True
        self.finder.invalidate()
        if should_wait is not None and not should_wait():
            self.touched = touched
            return None
        end = time.monotonic() + seconds
        if told is not None:
            with ledger.span("proof_wait", act=self._doing[0], via="told") as proof:
                while not told():
                    self._unless_stopped()
                    if time.monotonic() >= end + _TOLD_S:
                        proof.set(ok=False)
                        return None
                    time.sleep(0.02)
                self.finder.invalidate()
                after = self.finder.read(self.windows.target(), self.finder.capture())
                self.finder.record_change(before, after)
                proof.set(ok=True)
                return after
        rushed = self.more_follows and self._doing[0] == "click" and not self._risky_yes
        pace = {"still_s": 0.06, "gap_s": 0.03} if rushed else {}
        with ledger.span("proof_wait", act=self._doing[0]) as proof:
            if fast_proof:
                for delay in (0.0, 0.03):
                    self._unless_stopped()
                    if delay:
                        time.sleep(delay)
                    after = self.finder.read(self.windows.target(), self.finder.capture())
                    if changed(before, after, place):
                        self.finder.record_change(before, after)
                        if place is not None and not self._risky_yes:
                            self._opening = before, after, act, place
                        proof.set(ok=True)
                        return after
            while True:
                shot = wait_until_still(
                    self.finder.capture, check=self._unless_stopped, box=before.box, **pace
                )
                after = self.finder.read(self.windows.target(), shot)
                if changed(before, after, place):
                    self.finder.record_change(before, after)
                    if place is not None and not self._risky_yes:
                        self._opening = before, after, act, place
                    proof.set(ok=True)
                    return after
                if time.monotonic() >= end:
                    proof.set(ok=False)
                    return None

    def _unless_stopped(self) -> None:
        """A pause has to wait now. Starting again would do the same thing a second time."""
        if self.stop.stopped:
            raise StoppedError("Task stopped")

    def _a11y_invoke(
        self, scene: Scene, spot: Spot, *, covered: bool = False
    ) -> tuple[bool, Scene | None]:
        """Invoke a control directly through the accessibility backend (e.g. AT-SPI2 DoAction).

        covered says that another window lies on it, and that this was looked at already.
        """
        element = spot.element
        invoke = getattr(self.finder.elements, "invoke", None)
        if element is None or not element.ref or not callable(invoke):
            return False, None
        if not covered:
            scene = self._prepare_a11y_target(scene, spot, "click")
        invoked = False

        def act() -> None:
            nonlocal invoked
            self.stop.check()
            if not covered:
                self._show_press()
            with ledger.span("input_dispatch", via="a11y"):
                invoked = bool(invoke(element))

        after = self._effect(
            scene,
            act,
            spot.place,
            move_pointer=False,
            should_wait=lambda: invoked,
            fast_proof=self._turbo_a11y(),
            told=self._until or self._stays_empty(scene, spot),
        )
        return invoked, (after if invoked else None)

    def _a11y_set_text(
        self,
        scene: Scene,
        spot: Spot,
        text: str,
        *,
        replace: bool,
        at_end: bool = False,
        old: str = "",
    ) -> tuple[bool, Scene | None]:
        """Write text directly through the accessibility backend (e.g. AT-SPI2 EditableText)."""
        element = spot.element
        set_text = getattr(self.finder.elements, "set_text", None)
        if element is None or not element.ref or not callable(set_text):
            return False, None
        exchange = getattr(self.finder.elements, "exchange", None)
        if old and not callable(exchange):
            return False, None
        scene = self._prepare_a11y_target(scene, spot, "type")
        # Without a caret it goes to the end.
        field = dataclasses.replace(element, focused=False) if at_end else element
        written = False
        had = self._value(spot, scene) if self.finder.types_directly(scene.window) else None

        def there() -> bool:
            self.finder.invalidate()
            value = self._value(spot, self.finder.now())
            return value is not None and value != had and _contains(value, text)

        def act() -> None:
            nonlocal written
            self.stop.check()
            with ledger.span("input_dispatch", via="a11y"):
                if old and exchange is not None:
                    written = bool(exchange(field, old, text))
                else:
                    written = bool(set_text(field, text, replace=replace))

        after = self._effect(
            scene,
            act,
            spot.place,
            move_pointer=False,
            should_wait=lambda: written,
            fast_proof=self._turbo_a11y(),
            told=None if had is None else _twice(there),
        )
        return written, (after if written else None)

    def _a11y_set_value(
        self, scene: Scene, spot: Spot, value: float
    ) -> tuple[bool, Scene | None]:
        """Set a numeric control directly through the accessibility backend (e.g. AT-SPI2 Value)."""
        element = spot.element
        set_value = getattr(self.finder.elements, "set_value", None)
        if element is None or not element.ref or not callable(set_value):
            return False, None
        scene = self._prepare_a11y_target(scene, spot, "change")
        updated = False

        def act() -> None:
            nonlocal updated
            self.stop.check()
            with ledger.span("input_dispatch", via="a11y"):
                updated = bool(set_value(element, value))

        after = self._effect(
            scene,
            act,
            spot.place,
            move_pointer=False,
            should_wait=lambda: updated,
            fast_proof=self._turbo_a11y(),
        )
        return updated, (after if updated else None)

    def _in_view(self, target: str, scene: Scene, wording: str = "{}") -> tuple[Scene, Spot]:
        """Find a control and scroll until it shows.

        A window names controls far below its lower edge. The mouse would miss them there, and
        could land in another program.
        """
        scene, spot = self.finder.find(target, scene, wording)
        if spot.element is None or spot.element.visible or self.policy.dry_run:
            return scene, spot
        if spot.element.ref and self.finder.presses_directly(scene.window):
            return scene, spot
        reveal = getattr(self.finder.elements, "reveal", None)
        self.stop.check()
        if callable(reveal) and reveal(spot.element):
            self.finder.invalidate()
            self.finder.rest(_REVEAL_S)
            scene, spot = self.finder.find(target, self._look(), wording)
        for _ in range(_SCROLLS):
            if not (way := _outside(spot, scene)) or scene.box is None:
                break
            moved = self._wheel(scene, way, 5, center(scene.box))
            if moved is None:
                break
            scene, spot = self.finder.find(target, moved, wording)
        if _outside(spot, scene):
            raise CommandFailed(
                f"{spot.name} is outside the visible part of {title(scene.window)}, "
                "so I did not touch it.",
                "not_found",
                "I tried to scroll there, but it did not come into view.",
                "Scroll to it first, then try again.",
            )
        return scene, spot

    def _hit_pointer(
        self, scene: Scene, spot: Spot, button: str = "left", double: bool = False
    ) -> Scene | None:
        """Click a control with the mouse, after making sure that the click lands in its window."""
        self._past_menus(scene, spot)
        front = self.windows.target()
        if scene.window is not None and (
            (
                button == "left"
                and spot.how == "eyes"
                and spot.element is None
                and self._opening is None
                and not self._approved
            )
            or front is None
            or front.id != scene.window.id
            or not front.focused
        ) and not self.windows.activate(scene.window):
            raise _unproven(
                f"I could not bring {title(scene.window)} to the front to click it."
            )
        if scene.box is None or holds(scene.box, spot.place):
            scene = self._wake(scene)
        self._clear_the_way(scene, spot)
        top = self._blocker(scene, spot)
        if top is not None and scene.window is not None:
            if not same_app(top, scene.window):
                self.windows.activate(scene.window)
                top = self._blocker(scene, spot)
            if top is not None:
                pressed, after = self._press_behind(scene, spot, button, double, top)
                if pressed:
                    return after
                self._wait_uncovered(scene, spot, top, "click")

        def click() -> None:
            self._show_press()
            self.hands.click(*spot.place, button, double)

        return self._effect(scene, click, spot.place, told=self._stays_empty(scene, spot))

    def _past_menus(self, scene: Scene, spot: Spot) -> None:
        """Refuse a click beside an open menu: it only closes the menu, and that looks like done.

        A control under the menu is no better, because the click would choose an entry.
        """
        menus = getattr(getattr(self.windows, "source", self.windows), "menus", None)
        if not self._one_window or not callable(menus) or scene.window is None:
            return
        covered = spot.how != "system" and spot.role != "menuitem" and any(
            e.role == "menuitem" and holds(e.box, spot.place) for e in scene.elements
        )
        end = time.monotonic() + _MENU_GONE_S
        while opened := menus(scene.window):
            if not covered and any(holds(menu.box, spot.place) for menu in opened):
                return
            if time.monotonic() >= end:
                entry = spot.role == "menuitem"
                raise CommandFailed(
                    f"{spot.name} is outside of the part of the menu that is on the screen."
                    if entry
                    else f"A menu is open, so I did not click {spot.name}.",
                    "needs_user",
                    "The click would only close the menu, or choose something else in it.",
                    "Press the first letters of the entry and then enter."
                    if entry
                    else "Choose an entry of the menu, or press esc first.",
                    MENU,
                )
            self.finder.rest(0.05)

    def _stays_empty(self, scene: Scene, spot: Spot) -> Callable[[], bool] | None:
        """How to tell that the clear key worked on an empty Calculator, where nothing changes."""
        display = getattr(self.finder.elements, "display", None)
        window = scene.window
        if window is None or not callable(display) or normal(spot.name) not in CLEAR:
            return None

        def empty() -> bool:
            return display(window) == ("", "0")

        return empty if empty() else None

    def _show_press(self) -> None:
        """Let the ghost cursor press down with the click. Nothing waits for it."""
        press = getattr(self.overlay, "press", None)
        if press is not None:
            press()

    def _hit(
        self, scene: Scene, spot: Spot, button: str = "left", double: bool = False
    ) -> Scene | None:
        """Click a control via direct accessibility action (when enabled) or mouse input."""
        can_a11y = (
            button == "left"
            and not double
            and spot.element is not None
            and bool(spot.element.ref)
        )
        prefer_a11y = can_a11y and (
            self._prefer_a11y_actions()
            or (self._a11y_actions == "auto" and self.finder.presses_directly(scene.window))
        )
        risky = bool(press_risk(spot.name, spot.role))
        if prefer_a11y:
            dispatched, after = self._a11y_invoke(scene, spot)
            if dispatched:
                if after is None:
                    raise _no_effect("Click", spot, scene)
                return after
        try:
            after = self._hit_pointer(scene, spot, button, double)
        except (CommandFailed, StoppedError, PausedError):
            raise
        except Exception:
            # A click that went out may have worked, so nothing presses a second time.
            again = can_a11y and not prefer_a11y and not risky and not self._acted
            if again and self._allow_a11y_fallback():
                dispatched, after = self._a11y_invoke(scene, spot)
                if dispatched:
                    if after is None:
                        raise _no_effect("Click", spot, scene) from None
                    return after
            raise
        return after

    def _press(
        self, scene: Scene, spot: Spot, button: str = "left", double: bool = False
    ) -> StepResult:
        """Click a control once and say what came of it."""
        verb = "Double-click" if double else "Right-click" if button == "right" else "Click"
        if double and (spot.role in ENTRIES or _FILE.search(spot.name)):
            self._permit("open", scene, f'Open "{spot.name}"', spot)
        else:
            self._permit("press", scene, f'{verb} "{spot.name}" in {title(scene.window)}', spot)
        turbo = (
            self._turbo_a11y()
            and button == "left"
            and not double
            and spot.element is not None
            and bool(spot.element.ref)
        )
        if self._hidden(scene, spot):
            point = Point(*spot.place, box=spot.box, note=verb)
        else:
            point = self._show(spot, verb, glide=not turbo)
        if self.policy.dry_run:
            return StepResult(True, f"Would {verb.lower()} {spot.name}.", how=spot.how, point=point)
        after = self._hit(scene, spot, button, double)
        if after is None and verb == "Click" and spot.role in _REPEATABLE:
            scene = self._look()
            spot = self._again(spot, scene) or spot
            if spot.element and (
                spot.element.selected
                or (spot.role in {"textbox", *ENTRIES} and spot.element.focused)
            ):
                return StepResult(True, f"{spot.name} is selected.", how=spot.how, point=point)
            after = self._hit(scene, spot)
        if after is None:
            raise _no_effect(verb, spot, scene)
        return StepResult(True, f"{verb}ed {spot.name}.", changed=True, how=spot.how, point=point)

    def _again(self, spot: Spot, scene: Scene) -> Spot | None:
        """The same control in a newer look at the window."""
        element = spot.element
        same = [
            e for e in scene.elements
            if element is not None and (e.role, e.name) == (element.role, element.name)
        ]  # fmt: skip
        if not same and element is not None:
            same = [
                e for e in scene.elements
                if e.role == element.role and distance(e.box, spot.place) == 0
            ]  # fmt: skip
        if not same:
            return None
        nearest = min(same, key=lambda e: distance(e.box, spot.place))
        return replace(spot_of(nearest), how=spot.how)

    def _value(self, spot: Spot, scene: Scene) -> str | None:
        now = self._again(spot, scene)
        if now is None or now.element is None:
            return None
        if (
            now.element.value is None
            and spot.role == "combobox"
            and spot.element is not None
            and not same_name(now.element.name, spot.element.name)
        ):
            return now.element.name
        return now.element.value

    # The commands

    def _do_click(self, command: Command) -> StepResult:
        scene, spot = self._in_view(command.target, self._look(to_press=True))
        if command.on and self._state(spot, scene):
            return StepResult(True, f"{spot.name} was already selected.", how=spot.how)
        return self._press(scene, spot)

    def _do_double_click(self, command: Command) -> StepResult:
        return self._press(*self._in_view(command.target, self._look()), double=True)

    def _do_right_click(self, command: Command) -> StepResult:
        return self._press(*self._in_view(command.target, self._look()), button="right")

    def _do_toggle(self, command: Command) -> StepResult:
        scene, spot = self._in_view(command.target, self._look(), _SWITCH)
        if command.on is not None and spot.role in _FIELDS:
            # "Apaga a data" means the text in it. A click there would pass for done.
            raise CommandFailed(
                f"{spot.name} is a field, so it cannot be switched on or off.",
                "not_found",
                "It holds a text or a choice.",
                f"Say what {spot.name} should contain, or that it should be empty.",
            )
        state = self._state(spot, scene)
        if command.on is not None and state is command.on:
            return StepResult(True, f"{spot.name} was already {_on(state)}.", how=spot.how)
        if state is None and spot.role not in CONTROLS - STATES:
            raise _unproven(
                f"I cannot tell whether {spot.name} is on or off, so I did not touch it.",
                "The app does not say it, and the picture does not show it clearly.",
                f'Say "click {spot.name}" to press it anyway.',
            )
        done = self._press(scene, spot)
        if state is None or self.policy.dry_run:
            return done
        after = self.finder.now()
        shown = self._state(self._again(spot, after) or spot, after)
        if shown is not (not state):
            raise _unproven(
                f"I clicked {spot.name}, but I cannot see that it is {_on(not state)} now.",
                "Something changed on the screen, but the state of the control did not follow.",
            )
        return replace(done, summary=f"{spot.name} is {_on(not state)} now.")

    def _state(self, spot: Spot, scene: Scene) -> bool | None:
        """Whether a checkbox, a switch or an option is on."""
        element = spot.element
        if element is not None and element.checked is not None:
            return element.checked
        if spot.role in {"listitem", "tab"}:
            return element.selected if element else None
        if spot.role not in {"", *STATES}:
            return None
        question = (
            f'The picture shows a control named "{spot.name}". '
            "Is it switched on, checked or selected?"
        )
        return self._sees(_row(scene, spot), question)

    def _do_set(self, command: Command) -> StepResult:
        scene, spot = self._in_view(command.target, self._look(), _VALUE)
        if spot.element is not None and spot.element.parts:
            return self._enter_date(scene, spot, command.text)
        wanted, value = command.text, spot.element.value if spot.element else None
        if value is not None and _shows(value, wanted):
            return StepResult(True, f"{spot.name} was already {wanted or 'empty'}.", how=spot.how)
        if spot.role in {"tab", "listitem", *STATES}:
            return self._press(scene, spot)
        change = f"Change {spot.name}"
        if self.policy.approve_all:
            change += f" to {self._said(wanted)}" if wanted else " to empty"
        self._permit("type", scene, change, spot, text=wanted)
        turbo = (
            self._turbo_a11y()
            and spot.element is not None
            and bool(spot.element.ref)
            and spot.role in {"slider", "textbox"}
        )
        point = self._show(spot, "Set", glide=not turbo)
        if self.policy.dry_run:
            return StepResult(True, f"Would set {spot.name} to {wanted}.", how=spot.how)
        if spot.role == "slider":
            done = self._slide(scene, spot, wanted)
        elif spot.role == "textbox" or not wanted:
            if self._prefer_a11y_actions():
                written, after = self._a11y_set_text(scene, spot, wanted, replace=True)
                if written:
                    if after is None:
                        raise _unproven(
                            f"I set {spot.name}, but I cannot see whether it worked."
                        )
                    done = self._proven(spot, after, wanted)
                else:
                    self._hit(scene, spot)
                    done = self._fill(spot, wanted)
            else:
                self._hit(scene, spot)
                done = self._fill(spot, wanted)
        else:
            done = self._choose(scene, spot, wanted)
        return replace(done, how=spot.how, point=point)

    def _choose(self, scene: Scene, spot: Spot, option: str) -> StepResult:
        """Open a list and choose one entry."""
        after = self._hit(scene, spot)
        opened = after or self.finder.now()
        known = {(e.role, e.name) for e in scene.elements}
        entries = [e for e in opened.elements if (e.role, e.name) not in known]
        named = exact(Reading(option), entries)
        entry = spot_of(named[0]) if named else None
        if entry is None and (after or spot.element):
            entry = self.finder.seen(f"{option} in the list", opened)[0]
        if entry is None and spot.element is None:
            question = f'Is the control named "{spot.name}" a text field that one can write into?'
            field = self._sees(_row(scene, spot), question)
            if field or (field is None and after):
                return self._fill(spot, option)
            if after is None:
                raise _no_effect("Click", spot, scene)
        if entry is None:
            self.hands.press_keys(["esc"])
            shown = ", ".join(nearest_names(option, entries))
            raise CommandFailed(
                f"{spot.name} has no entry named {option}.",
                "not_found",
                f"The list shows {shown}." if shown else "I do not see it in the open list.",
                "Use one of the names in the list.",
            )
        self._hit(opened, entry)
        return self._proven(spot, self.finder.now(), option, before=scene)

    def _enter_date(self, scene: Scene, spot: Spot, text: str) -> StepResult:
        """Fill in a date or a time, one box after the other, as a person would with the mouse."""
        assert spot.element is not None
        kinds = [kind for kind, _ in spot.element.parts]
        wanted = entries(text, kinds) if text.strip() else [""] * len(kinds)
        if wanted is None:
            raise CommandFailed(
                f"I cannot read {_quoted(text)} as what {spot.name} needs, so I did not type it.",
                "needs_user",
                "The field takes a whole date or time.",
                "Say it with the year, for example 25/12/2026, or as 14:30 for a time.",
            )
        told = f"Typed {_quoted(text)} into {spot.name}." if text.strip() else (
            f"{spot.name} is empty now."
        )
        if _filled_in(spot.element.value, wanted):
            return StepResult(True, f"{spot.name} was already {text.strip() or 'empty'}.",
                              how=spot.how)
        self._permit("type", scene, f"Type {self._said(text)} into {spot.name}", spot, text=text)
        point = self._show(spot, "Type here")
        if self.policy.dry_run:
            return StepResult(True, f"Would type into {spot.name}.", how=spot.how, point=point)
        opened = scene.windows
        for number, entry in enumerate(wanted):
            now = self._again(spot, scene)
            if now is None or now.element is None or len(now.element.parts) != len(wanted):
                break
            box = now.element.parts[number][1]
            # A click on a box that has the caret already changes nothing, and that is fine.
            self._hit(scene, replace(spot, place=center(box)))
            scene = self._in_front(self.finder.now())

            def write(entry: str = entry, window: Window | None = scene.window) -> None:
                with self._keys_for(window):
                    if entry:
                        self.hands.type_text(entry)
                    else:
                        self.hands.press_keys(["backspace"])

            self._effect(scene, write, seconds=0.4)
            scene = self.finder.now()
        known, page = {window.id for window in opened}, scene.window
        if page is not None and any(
            window.id not in known and window.pid == page.pid for window in scene.windows
        ):
            # The calendar stays open and hides what lies below the field. Tab leaves the field.
            with self._keys_for(scene.window):
                self.hands.press_keys(["tab"])
            self.finder.invalidate()
            self.finder.rest(0.2)
            scene = self.finder.now()
        shown = self._value(spot, scene)
        if not _filled_in(shown, wanted):
            raise _unproven(
                f"I typed into {spot.name}, but it shows {shown or 'nothing'}.",
                "The field may not allow this date or time.",
            )
        return StepResult(True, told, changed=True, how=spot.how, point=point)

    def _fill(self, spot: Spot, text: str) -> StepResult:
        """Replace what is in the field with the caret."""

        scene = self._in_front(self.finder.now())

        def write() -> None:
            with self._keys_for(scene.window):
                self.hands.press_keys(["mod", "a"])
                if text:
                    self.hands.type_text(text)
                else:
                    self.hands.press_keys(["backspace"])

        self._effect(scene, write)
        return self._proven(spot, self.finder.now(), text)

    def _proven(
        self, spot: Spot, scene: Scene, text: str, *, before: Scene | None = None
    ) -> StepResult:
        """Check that a field or a list shows what it was set to."""
        value, wanted = self._value(spot, scene), text or "empty"
        question = (
            f'Does the control named "{spot.name}" show the text "{text}"?'
            if text
            else f'Is the field named "{spot.name}" empty?'
        )
        picture = _row(scene, spot)
        right = self._sees(picture, question) if value is None else _shows(value, text)
        if value is not None and right is False and self._sees(picture, question) is True:
            right = True
        if (
            right is not True
            and before is not None
            and spot.box is not None
            and difference(before.shot, scene.shot, spot.box) > 0
        ):
            right = True
        if right is None:
            raise _unproven(
                f"I set {spot.name} to {wanted}, but I cannot read whether it worked.",
                "The app does not say what the control contains.",
            )
        if not right:
            raise _unproven(
                f"I could not set {spot.name} to {wanted}.", f"It shows {value}." if value else ""
            )
        return StepResult(True, f"{spot.name} is {wanted} now.", changed=True)

    def _slide(self, scene: Scene, spot: Spot, wanted: str) -> StepResult:
        """Move a slider directly via accessibility or with arrow keys, proving the result."""
        goal, value = _number(wanted), _number(spot.element.value) if spot.element else None
        if goal is None or value is None:
            raise _unproven(
                f"I cannot read the value of {spot.name}, so I did not touch it.",
                "The app does not say where the slider is.",
                'Move it yourself, or say for example "press right 5 times".',
            )
        if self._prefer_a11y_actions():
            updated, after = self._a11y_set_value(scene, spot, goal)
            if updated:
                if after is None:
                    raise _unproven(
                        f"I set {spot.name}, but I cannot see whether it moved to {goal:g}."
                    )
                moved = _number(self._value(spot, after))
                if moved is not None and (moved == goal or abs(goal - moved) < 0.01):
                    return StepResult(True, f"{spot.name} is {moved:g} now.", changed=True)
                raise _unproven(
                    f"I set {spot.name}, but I cannot see that it moved to {goal:g}."
                )
        self._hit(scene, spot)
        value = _number(self._value(spot, self.finder.now())) or value
        size = 0.0
        for _ in range(8):
            if value == goal or abs(goal - value) < size / 2:
                return StepResult(True, f"{spot.name} is {value:g} now.", changed=True)
            count = min(200, max(1, round(abs(goal - value) / size))) if size else 1
            for _ in range(count):
                self.hands.press_keys(["right" if goal > value else "left"])
            self.finder.invalidate()
            self.finder.rest(0.15)
            moved = _number(self._value(spot, self.finder.now()))
            if moved is None or moved == value:
                break
            size, value = abs(moved - value) / count, moved
        raise _unproven(f"{spot.name} is at {value:g}, and I could not bring it to {goal:g}.")

    def _takes_text(self, scene: Scene, spot: Spot | None) -> bool:
        """Whether this field takes a text without the keyboard."""
        return (
            spot is not None
            and spot.element is not None
            and bool(spot.element.ref)
            and self._a11y_actions == "auto"
            and self.finder.types_directly(scene.window)
        )

    @contextmanager
    def working_in(self, window: Window) -> Iterator[None]:
        """Work in this window, whichever one the person has in front."""
        from ydev_pilot.perception.only_window import ChosenWindow

        source = self.windows
        self.windows = self.finder.windows = ChosenWindow(source, window)
        try:
            yield
        finally:
            self.windows = self.finder.windows = source

    def _do_type(self, command: Command) -> StepResult:
        scene, spot = self._look(to_type=True), None
        window = window_named(command.target, scene.windows) if command.target else None
        if window is not None and not window.launcher:
            if self._a11y_actions == "auto" and self.finder.types_directly(window):
                with self.working_in(window):
                    return self._do_type(replace(command, target=""))
            self.windows.activate(window)
            scene = self._look()
        elif command.target:
            scene, spot = self._in_view(command.target, scene, _FIELD)
        body = command.at_end or bool(command.instead_of)
        spot = spot or (_body(scene) if body else None) or _field(scene)
        if command.instead_of:
            return self._exchange(scene, spot, command.instead_of, command.text)
        if spot is not None and spot.element is not None and spot.element.parts:
            return self._enter_date(scene, spot, command.text)
        direct = self._takes_text(scene, spot)
        if not direct and scene.window is not None and not scene.window.focused:
            # The keyboard writes into the window in front.
            scene = self._look()
            spot = (self._again(spot, scene) or spot) if spot else _field(scene)
        if scene.window is None and spot is None:
            raise _no_window("type anything", "The text")
        where = (spot.name if spot else "") or title(scene.window)
        text = command.text
        self._keep_draft(scene, spot)
        # In a messenger a new line is typed with Shift, so it sends nothing.
        soft = text if not self.policy.enter_sends(scene.window) else " ".join(text.splitlines())
        self._permit("type", scene, f"Type {self._said(text)} into {where}", spot, text=soft)
        self._written = _Written(text, scene.window, spot)
        turbo = (
            self._turbo_a11y()
            and spot is not None
            and spot.element is not None
            and bool(spot.element.ref)
        )
        point = self._show(spot, "Type here", glide=not turbo) if spot else None
        how = spot.how if spot else "keyboard"
        if self.policy.dry_run:
            return StepResult(True, f"Would type into {where}.", how=how, point=point)
        if (
            spot is not None
            and spot.element is not None
            and spot.element.ref
            and (direct or self._prefer_a11y_actions())
        ):
            written, after = self._a11y_set_text(
                scene, spot, text, replace=False, at_end=command.at_end
            )
            if written:
                if after is not None and self._arrived(scene, after, spot, text):
                    return StepResult(
                        True,
                        f"Typed {_quoted(text)} into {where}.",
                        changed=True,
                        how=how,
                        point=point,
                    )
                raise _unproven(
                    f"I typed into {where}, but I cannot see whether the text arrived there."
                )
            if direct:
                # Refused, so nothing was written. The keyboard needs the window in front.
                scene = self._look()
                spot = self._again(spot, scene) or spot
        to_end = command.at_end
        if spot is not None and not (spot.element and spot.element.focused):
            self._hit(scene, spot)
            # The click puts the caret into the middle of what is there.
            element = spot.element
            to_end = to_end or (
                element is not None and element.role == "textbox" and bool(element.value)
            )
        ready = self._in_front(self.finder.now())
        try:
            whole = not to_end and self._marks_only_the_name(ready, text)
            after = self._write(ready, text, to_end=to_end, whole=whole)
        except (CommandFailed, StoppedError, PausedError):
            raise
        except Exception:
            if (
                spot is not None
                and spot.element is not None
                and spot.element.ref
                and self._allow_a11y_fallback()
                and not self._prefer_a11y_actions()
                and not direct
            ):
                written, after = self._a11y_set_text(
                    ready, spot, text, replace=False, at_end=command.at_end
                )
                if written:
                    if after is not None and self._arrived(ready, after, spot, text):
                        return StepResult(
                            True,
                            f"Typed {_quoted(text)} into {where}.",
                            changed=True,
                            how=how,
                            point=point,
                        )
                    raise _unproven(
                        f"I typed into {where}, but I cannot see whether the text arrived there."
                    ) from None
            raise
        fallback = after is None
        if fallback:
            # Some windows (Spotify's search field) update without a picture change that the
            # change detector sees, so look at what is actually on screen once more.
            after = self.finder.now()
        if after is None or (
            spot is not None
            and not self._arrived(ready, after, spot, text, fallback=fallback)
        ) or (spot is None and not _landed(text, after)):
            raise _unproven(
                f"I typed into {where}, but the text did not arrive there.",
                "The field may not take text right now, or it changes what is typed.",
            )
        return StepResult(
            True, f"Typed {_quoted(text)} into {where}.", changed=True, how=how, point=point
        )

    def _exchange(self, scene: Scene, spot: Spot | None, old: str, new: str) -> StepResult:
        """Put a text in the place of words that are in a field, and leave all the rest."""
        value = (self._value(spot, scene) or "") if spot else ""
        where = (spot.name if spot else "") or title(scene.window)
        if spot is None or value.count(old) != 1:
            many = value.count(old) > 1
            raise CommandFailed(
                "Those words are there more than once, so I changed nothing."
                if many
                else f"I could not find those words in {where}.",
                "not_found",
                "Only words that are there exactly once can be changed.",
                "Give more of the words around it, exactly as they are written.",
            )
        if not self._takes_text(scene, spot):
            raise CommandFailed(
                f"I cannot change single words in {where} directly.",
                "not_found",
                "This program does not take a text without the keyboard.",
                "Double-click the word, then type the new one.",
            )
        self._permit("type", scene, f"Type {self._said(new)} into {where}", spot, text=new)
        self._written = _Written(new, scene.window, spot)
        point = self._show(spot, "Type here")
        if self.policy.dry_run:
            return StepResult(True, f"Would type into {where}.", how=spot.how, point=point)
        written, after = self._a11y_set_text(scene, spot, new, replace=False, old=old)
        now = self._value(spot, after) if after is not None else None
        if not written or now != value.replace(old, new):
            raise _unproven(f"I typed into {where}, but the text did not arrive there.")
        return StepResult(
            True,
            f"Changed {_quoted(old)} to {_quoted(new)} in {where}.",
            changed=True,
            how=spot.how,
            point=point,
        )

    def _arrived(
        self, before: Scene, after: Scene, spot: Spot, text: str, *, fallback: bool = False
    ) -> bool:
        """Whether a text is in its field now. It can also land in the field that had the caret."""
        value = self._value(spot, after)
        if value is not None and _contains(value, text):
            return True
        if fallback and any(
            element.role in _FIELDS
            and element.focused
            and element.value is not None
            and _contains(element.value, text)
            for element in after.elements
        ):
            return True
        if value is not None:
            return False
        left, _, width, _ = after.box or desktop_box(after.shot)
        line = spot.box or (left, spot.place[1] - 14, width, 28)
        if difference(before.shot, after.shot, line):
            return True
        # An empty document takes a text at its top, wherever the click was.
        # Send only the changed dirty-rect crop when compact (~5x fewer vision tokens).
        question = f"Does the picture show the text {_quoted(text)} in a field or a document?"
        return bool(self._sees(_changed_view(before, after), question))

    def _marks_only_the_name(self, scene: Scene, text: str) -> bool:
        """Whether a file name waits with its ending unmarked, and the text brings the same one.

        Finder and the window to save a file do that, and "a.txt" would become "a.txt.txt".
        """
        selection = getattr(self.finder.elements, "selection", None)
        found = selection(scene.window) if callable(selection) and scene.window else None
        if not found:
            return False
        value, marked = found
        rest = value.removeprefix(marked) if marked else ""
        if not _ENDINGS.fullmatch(rest):
            return False
        return text.casefold().endswith(rest[rest.rindex(".") :].casefold())

    def _write(
        self, scene: Scene, text: str, *, to_end: bool = False, whole: bool = False
    ) -> Scene | None:
        """Type a text once. It does not start again when the user takes over in the middle."""
        begun = False

        def write() -> None:
            nonlocal begun
            with self._keys_for(scene.window):
                begun = True
                if to_end:
                    self.hands.press_keys(_TO_END)
                if whole:
                    self.hands.press_keys(["mod", "a"])
                if not self.policy.enter_sends(scene.window):
                    self.hands.type_text(text)
                    return
                # Enter would send the first line, and the rest as another message.
                for number, line in enumerate(re.split(r"\r\n|\r|\n", text)):
                    if number:
                        self.hands.press_keys(["shift", "enter"])
                    if line:
                        self.hands.type_text(line)

        try:
            return self._effect(scene, write)
        except PausedError:
            if not begun:
                raise
            raise CommandFailed(
                "You took over while I was typing, so a part of the text may be missing.",
                "needs_user",
                "I do not type the same text twice.",
                "Look at the field, then tell me what to do.",
                OUTSIDE_INPUT if not self.stop.held else HELD,
            ) from None

    def _do_press(self, command: Command) -> StepResult:
        scene, shown = self._look(), _keys(command.keys)
        if command.target and command.target != "+".join(command.keys):
            named = [e for e in exact(Reading(command.target), scene.elements) if e.enabled]
            if len(named) == 1 and named[0].role in CONTROLS:
                return self._press(scene, spot_of(named[0]))
        if scene.window is None and not set(command.keys) & _GLOBAL_KEYS:
            raise _no_window(f"press {shown}", "The key")
        self._check_written(scene)
        focus = next((spot_of(e) for e in scene.elements if e.focused), None)
        question = f"Press {shown} in {title(scene.window)}"
        if self.policy.approve_all and command.amount > 1:
            question = f"Press {shown} {command.amount} times in {title(scene.window)}"
        self._permit("keys", scene, question, focus, keys=command.keys)
        if self.policy.dry_run:
            return StepResult(True, f"Would press {shown}.", how="keyboard")

        if not set(command.keys) & _GLOBAL_KEYS:
            scene = self._wake(scene)

        def press() -> None:
            # What was pressed before a pause is not pressed again after it.
            with self._keys_for(None if set(command.keys) & _GLOBAL_KEYS else scene.window):
                while self._pressed < max(1, command.amount):
                    self.hands.press_keys(list(command.keys))
                    self._pressed += 1

        after = self._effect(scene, press, seconds=0.5)
        times = f" {command.amount} times" if command.amount > 1 else ""
        if after is None:
            raise _unproven(
                f"I pressed {shown}{times} in {title(scene.window)}, but nothing changed.",
                "The app did not show any result of the key action.",
                "Check that the right window is active, then try again.",
            )
        return StepResult(True, f"Pressed {shown}{times}.", changed=True, how="keyboard")

    def _do_scroll(self, command: Command) -> StepResult:
        scene = self._look()
        place = center(scene.box) if scene.box else None
        if command.target and split_kind(clean(command.target))[1] not in {"page", "window", "app"}:
            scene, spot = self.finder.find(command.target, scene)
            place = spot.place
        if command.to and command.to not in {"top", "bottom"}:
            return self._scroll_to(command.to, scene, place)
        direction = command.direction or ("up" if command.to == "top" else "down")
        if self.policy.dry_run:
            return StepResult(True, f"Would scroll {direction}.", how="system")
        far = f"to the {command.to}" if command.to else f"{direction} {command.amount or 5} steps"
        self._permit_all("press", scene, f"Scroll {far} in {title(scene.window)}")
        amount = 30 if command.to else command.amount or 5
        moved = self._wheel(scene, direction, amount, place)
        where = f" in {short(command.target)}" if command.target else ""
        if moved is None:
            raise _unproven(
                f"I scrolled {direction}{where}, but nothing moved.",
                "It may be at the end already, or another part of the window has to be scrolled.",
                "Name the list or the part of the window to scroll.",
            )
        for _ in range(_SCROLLS if command.to else 0):
            moved = self._wheel(moved, direction, amount, place)
            if moved is None:
                break
        end = f"to the {command.to}" if command.to else direction
        return StepResult(True, f"Scrolled {end}{where}.", changed=True, how="system")

    def _wheel(
        self, scene: Scene, direction: str, amount: int, place: Place | None
    ) -> Scene | None:
        x, y = place or (None, None)
        turn = partial(self.hands.scroll, direction, amount, x, y)
        return self._effect(scene, turn, place, seconds=0.4)

    def _scroll_to(self, name: str, scene: Scene, place: Place | None) -> StepResult:
        target, steps, asked = clean(name), 0, False
        for direction in ("down", "up"):
            for _ in range(_SCROLLS):
                spot = self.finder.named(target, scene) or self.finder.seen(target, scene)[0]
                if spot is not None and not _outside(spot, scene):
                    point = self._show(spot, "Here")
                    found = f"{spot.name} is in view."
                    return StepResult(True, found, changed=steps > 0, how=spot.how, point=point)
                if not asked:
                    what = f'Scroll in {title(scene.window)} until "{target}" is in view'
                    self._permit_all("press", scene, what)
                    asked = True
                moved = self._wheel(scene, direction, 5, place)
                if moved is None:
                    break
                scene, steps = moved, steps + 1
            # The way back starts where the first look was.
            scene = self._wheel(scene, "up", 5 * steps, place) or scene
        raise self.finder.missing(target, scene)

    def _do_drag(self, command: Command) -> StepResult:
        scene, start = self._in_view(command.target, self._look())
        scene, end = self.finder.find(command.to, scene)
        self._clear_the_way(scene, start)
        self._permit("press", scene, f"Drag {start.name} to {end.name}", end)
        point = self._show(end, "Drag here")
        if self.policy.dry_run:
            return StepResult(True, f"Would drag {start.name} to {end.name}.", how=start.how)
        scene = self._wake(scene)
        after = self._effect(scene, lambda: self.hands.drag(start.place, end.place), start.place)
        if after is None:
            raise _unproven(f"I dragged {start.name} to {end.name}, but nothing moved.")
        done = f"Dragged {start.name} to {end.name}."
        return StepResult(True, done, changed=True, how=start.how, point=point)

    def _do_open(self, command: Command) -> StepResult:
        """Use a control in the window, then a window that is open, then start the app."""
        target = clean(command.target)
        name, kind = split_kind(target)
        app = kind in {"app", "window"}
        name = name if app and name else target
        scene, spot, elsewhere = self._look(), None, ""
        if not app:
            spot = self.finder.named(target, scene)
        window = window_named(name, scene.windows)
        if spot is None and window is not None:
            return self._bring(window)
        if not app and spot is None and scene.window and not scene.elements:
            # The names in this window are unknown, so a control can be missed.
            spot, elsewhere = self.finder.seen(target, scene)
        if spot is not None:
            double = spot.role in ENTRIES or bool(_FILE.search(spot.name))
            return self._press(scene, usable(spot), double=double)
        self._permit("open", scene, f"Open {name}", name=name)
        if self.policy.dry_run:
            return StepResult(True, f"Would open {name}.", how="system")
        try:
            return self._start(scene, name, lambda window: window_named(name, [window]) is not None)
        except FileNotFoundError:
            if site := SITES.get(normal(name)):
                address = f"https://{urlsplit(site).netloc}"
                self._permit_all("open", scene, f"Open the website {address}", name=address)
                return self._go(scene, address)
        if not app and scene.elements:
            spot, elsewhere = self.finder.seen(target, scene)
            if spot is not None:
                return self._press(scene, spot)
        if not app:
            raise self.finder.missing(target, scene, elsewhere)
        raise CommandFailed(
            f"There is no app named {name} on this computer.",
            "not_found",
            "It is not among the open windows and not among the installed apps.",
            "Check the name, or install the app first.",
        )

    def _start(self, scene: Scene, what: str, arrived: Callable[[Window], bool]) -> StepResult:
        """Open an app or an address and wait for its window."""
        known = {window.id for window in scene.windows}
        before = self.finder.capture()
        if self.before_act is not None:
            self.before_act(None)
        self.consent.check(f"opening {what}")
        self.touched = True
        self.launch(what)
        end = time.monotonic() + _OPEN_S
        while time.monotonic() < end:
            self.finder.rest(0.2)
            front = self.windows.target()
            if front is not None and (front.id not in known or arrived(front)):
                wait_until_still(
                    self.finder.capture, timeout_s=3, check=self.stop.check, box=front.box
                )
                front = self.windows.target() or front
                return StepResult(True, f"{title(front)} is open.", changed=True, how="system")
            if front is None and difference(before, self.finder.capture()):
                return StepResult(True, f"Opened {what}.", changed=True, how="system")
        raise _unproven(
            f"I opened {what}, but no window of it came up within {_OPEN_S:g} seconds.",
            "It may still be loading, or it runs in the background.",
            "Wait a moment and look for its window.",
        )

    def _bring(self, window: Window) -> StepResult:
        front = self.windows.target()
        if front is not None and front.id == window.id and front.focused:
            return StepResult(True, f"{title(window)} is already in front.", how="system")
        if self.policy.dry_run:
            return StepResult(True, f"Would switch to {title(window)}.", how="system")
        self._permit_all("press", self.finder.now(), f"Switch to {title(window)}")
        if not self.windows.activate(window):
            raise _unproven(
                f"I could not bring {title(window)} to the front.",
                "The system did not let Ydev Pilot change the window.",
                "Click the window yourself, then go on.",
            )
        return StepResult(True, f"{title(window)} is in front.", changed=True, how="system")

    def _do_goto(self, command: Command) -> StepResult:
        scene, where = self._look(), command.target
        if where not in {"back", "forward"}:
            self._permit("open", scene, f"Open {where}", name=where)
            if self.policy.dry_run:
                return StepResult(True, f"Would open {where}.", how="system")
            return self._go(scene, where)
        if scene.window is None or not _is_browser(scene.window):
            name = BACK if where == "back" else FORWARD
            buttons = [e for e in scene.elements if SAME.get(normal(e.name)) == name]
            if buttons:
                return self._press(scene, usable(spot_of(buttons[0])))
            if spot := self.finder.seen(f"{where.capitalize()} button", scene)[0]:
                return self._press(scene, spot)
        mac = getattr(self.hands, "platform", "") == "darwin"
        arrow, bracket = ("left", "[") if where == "back" else ("right", "]")
        keys = ["cmd", bracket] if mac else ["alt", arrow]
        if self.policy.dry_run:
            return StepResult(True, f"Would go {where}.", how="keyboard")
        going = f"Go {where} in {title(scene.window)} with {_keys(keys)}"
        self._permit_all("keys", scene, going, keys=tuple(keys))
        scene = self._wake(scene)
        if self._effect(scene, lambda: self.hands.press_keys(keys)) is None:
            raise _unproven(
                f"I could not go {where} in {title(scene.window)}.",
                f"I see no {where} button, and {_keys(keys)} changed nothing.",
                "Name the button or the page to go to.",
            )
        return StepResult(True, f"Went {where}.", changed=True, how="keyboard")

    def _go(self, scene: Scene, address: str) -> StepResult:
        before = scene.window
        done = self._start(
            scene,
            address,
            lambda window: before is None or (window.id, window.title) != (before.id, before.title),
        )
        site = re.sub(r"^https?://(?:www\.)?|/$", "", address)
        return replace(done, summary=f"Opened {site}.")

    def _do_search(self, command: Command) -> StepResult:
        """Use the search field of the window. Without one, search the web."""
        scene, text = self._look(), command.text
        browser = scene.window is not None and _is_browser(scene.window)
        fields = [
            e for e in scene.elements
            if e.role in _FIELDS and any(SAME.get(w) == SEARCH for w in normal(e.name).split())
        ]  # fmt: skip
        spot = spot_of(fields[0]) if fields else None
        has_field = any(e.role in _FIELDS for e in scene.elements)
        if spot is None and scene.window is not None and (
            not browser or command.target or has_field
        ):
            try:
                spot = self.finder.seen("search field", scene)[0]
            except ModelError:
                if not browser or command.target:
                    raise
                spot = None
        if spot is None and command.target:
            raise self.finder.missing("search field", scene)
        if self.policy.dry_run:
            return StepResult(True, f"Would search for {_quoted(text)}.")
        if spot is None:
            address = WEB_SEARCH.format(quote_plus(text))
            site = urlsplit(address).netloc
            self._permit_all(
                "open", scene, f"Search the web for {self._said(text)} on {site}", name=address
            )
            return self._go(scene, address)
        sending = " and press Enter" if self.policy.approve_all else ""
        self._permit(
            "type",
            scene,
            f"Search for {self._said(text)} in {title(scene.window)}{sending}",
            spot,
            text=text,
        )
        sends = self.policy.judge(
            "keys", name=spot.name, role=spot.role, keys=("enter",), window=scene.window
        )
        # The question above names Enter under approve_all, so a harmless one needs no second.
        if sends.risky or not self.policy.approve_all:
            self._permit(
                "keys", scene, f"Send the search in {title(scene.window)}", spot, keys=("enter",)
            )
        point = self._show(spot, "Search here")
        self._hit(scene, spot)
        self._fill(spot, text)
        if self._effect(self.finder.now(), lambda: self.hands.press_keys(["enter"])) is None:
            raise _unproven(f"I searched for {_quoted(text)}, but nothing came up.")
        done = f"Searched for {_quoted(text)}."
        return StepResult(True, done, changed=True, how=spot.how, point=point)

    def _do_switch(self, command: Command) -> StepResult:
        windows = self.windows.windows()
        window = window_named(command.target, windows)
        if window is not None:
            return self._bring(window)
        scene = self._look()
        name = split_kind(clean(command.target))[0] or command.target
        tabs = [e for e in exact(Reading(name), scene.elements) if e.role == "tab"]
        if tabs:
            return self._press(scene, spot_of(tabs[0]))
        raise CommandFailed(
            f"{name} is not open.", "not_found", _open_windows(windows),
            f'Say "open {name}" to start it.',
        )  # fmt: skip

    def _do_close(self, command: Command) -> StepResult:
        return self._put_away(command, "close", self.windows.close)

    def _do_minimize(self, command: Command) -> StepResult:
        return self._put_away(command, "minimize", self.windows.minimize)

    def _put_away(
        self, command: Command, action: str, put_away: Callable[[Window], bool]
    ) -> StepResult:
        """Close or minimize a window and wait until it is gone from the screen."""
        scene = self._look()
        window = scene.window
        if command.target:
            window = window_named(command.target, scene.windows)
            if window is None and (spot := self.finder.named(command.target, scene)) is not None:
                return self._press(scene, spot)
        if window is None:
            raise CommandFailed(
                f"I could not find a window to {action}.", "not_found",
                _open_windows(scene.windows), "Name the window or bring it to the front.",
            )  # fmt: skip
        question = f"{action.capitalize()} {title(window)}"
        self._permit("close", replace(scene, window=window), question)
        if self.policy.dry_run:
            return StepResult(True, f"Would {action} {title(window)}.", how="system")
        self.touched = True
        if put_away(window):
            done = f"{action.capitalize().rstrip('e')}ed {title(window)}."
            return StepResult(True, done, changed=True, how="system")
        front = self.windows.target()
        if front is not None and front.id != window.id and front.pid == window.pid:
            raise CommandFailed(
                f"{title(window)} asks something before it closes.",
                "needs_user",
                f"The question is in the window {title(front)}.",
                "Answer it yourself, then tell me to go on.",
            )
        raise _unproven(f"I tried to {action} {title(window)}, but it is still there.")

    def _do_wait(self, command: Command) -> StepResult:
        if command.seconds:
            self.finder.rest(command.seconds)
            return StepResult(True, f"Waited {command.seconds:g} seconds.", how="system")
        wait_until_still(self.finder.capture, timeout_s=10, still_s=1, check=self.stop.check)
        return StepResult(True, "Waited until the screen was still.", how="system")

    def _do_point(self, command: Command) -> StepResult:
        _, spot = self.finder.find(command.target, self._look(False))
        point = self._show(spot, command.text or spot.name)
        return StepResult(True, f"{spot.name} is here.", how=spot.how, point=point)


def command_event(command: Command) -> tuple[str, dict[str, Any]]:
    """The name and the arguments under which a command is reported."""
    target = command.target
    match command.action:
        case "double_click":
            return "click", {"target": target, "double": True}
        case "right_click":
            return "click", {"target": target, "button": "right"}
        case "toggle":
            return "toggle", {"target": target, "on": command.on}
        case "type":
            return "type_text", {"text": command.text, "target": target}
        case "set" | "search":
            return command.action, {"target": target, "text": command.text}
        case "press":
            return "press_keys", {"keys": list(command.keys), "amount": max(1, command.amount)}
        case "scroll":
            return "scroll", {
                "target": target, "direction": command.direction or "down",
                "amount": command.amount or 5, "to": command.to,
            }  # fmt: skip
        case "drag":
            return "drag", {"from_target": target, "to_target": command.to}
        case "open" | "goto":
            return "open", {"what": target}
        case "wait":
            return "wait", {"seconds": command.seconds}
    return command.action, {"target": target}


def _unproven(error: str, reason: str = "", fix: str = "") -> CommandFailed:
    return CommandFailed(
        error,
        "unverified",
        reason or "The app did not react the way it should.",
        fix or "Look at the window before you try again.",
    )


def _no_effect(verb: str, spot: Spot, scene: Scene) -> CommandFailed:
    by_eye = spot.how == "eyes"
    where = f" at {spot.place[0]},{spot.place[1]}" if by_eye else ""
    if scene.window is not None and scene.window.elevated:
        app = scene.window.app or title(scene.window)
        return _unproven(
            f"I {verb.lower()}ed {spot.name}{where} in {title(scene.window)}, "
            "but nothing changed on the screen.",
            f"{app} runs with administrator rights and Ydev Pilot does not, "
            "so Windows ignores the input Ydev Pilot sends it.",
            "Start Ydev Pilot from a PowerShell window opened with Run as administrator, "
            f"or run {app} without administrator rights.",
        )
    return _unproven(
        f"I {verb.lower()}ed {spot.name}{where} in {title(scene.window)}, "
        "but nothing changed on the screen.",
        "I know the place only from the picture, so it can be the wrong one."
        if by_eye
        else "The control may do nothing right now, or it works without showing it.",
        f'Say "show me {spot.name}" to see where I clicked.' if by_eye else "",
    )


def _covering(window: Window) -> str:
    """What to call a window that lies on a control. Some come without any name."""
    return "Ydev Pilot" if window.own else title(window) or "Another window"


def _no_window(action: str, what: str) -> CommandFailed:
    return CommandFailed(
        f"I did not {action}, because no window is open that could take it.",
        "not_found",
        f"{what} would go into the terminal or get lost.",
        "Open the app first, or name the field.",
    )


def _control_box(scene: Scene, place: Place) -> Box | None:
    control = control_at(place, scene.elements)
    return control.box if control is not None else None


def _signature(
    window: Window | None, shot: Shot, spot: Spot | None, moving: Box | None
) -> ScreenSignature:
    """The screen a question is asked on, bound to the control it is about."""
    control = (spot.role, spot.name, spot.element.box) if spot and spot.element else None
    return sign(
        window, shot, place=spot.place if spot else None, control=control, moving=moving
    )


def _for_the_user(window: Window | None, reason: str) -> CommandFailed:
    return CommandFailed(
        f"{title(window)} is waiting for you, so I did not touch it.",
        "needs_user",
        reason,
        "Answer it yourself, then tell me to go on.",
    )


def _landed(text: str, after: Scene) -> bool:
    """Whether a text typed with no named field arrived. The caret is the only witness: when the
    focused control reads its content back and the text is nowhere, the typing was cut short.
    When no focused control reads back, there is nothing to check, and the typing stays trusted."""
    if not any(e.focused and e.value is not None for e in after.elements):
        return True
    return any(_contains(e.value, text) for e in after.elements if e.value is not None)


def _one_row(one: Element, other: Element) -> bool:
    return one.box[1] < other.box[1] + other.box[3] and other.box[1] < one.box[1] + one.box[3]


def _one_column(one: Element, other: Element) -> bool:
    return one.box[0] < other.box[0] + other.box[2] and other.box[0] < one.box[0] + one.box[2]


def _field(scene: Scene) -> Spot | None:
    """The field that gets a text: the one with the caret, or the only one there is."""
    fields = [e for e in scene.elements if e.role in _FIELDS and e.enabled]
    chosen = [e for e in fields if e.focused] or [e for e in fields if e.role == "textbox"]
    return spot_of(chosen[0]) if len(chosen) == 1 else None


def _body(scene: Scene) -> Spot | None:
    """The one tall field of a window, such as an open note. A search field may have the caret."""
    tall = [e for e in scene.elements if e.role == "textbox" and e.enabled and e.box[3] >= _TALL]
    return spot_of(tall[0]) if len(tall) == 1 else None


def _row(scene: Scene, spot: Spot) -> Image.Image:
    """The picture of a control with what is left and right of it, twice as large."""
    x, y = spot.place
    left, _, width, _ = scene.box or desktop_box(scene.shot)
    half = max(22, spot.element.box[3] // 2 + 6 if spot.element else 0)
    picture = _cut(scene.shot, (max(left, x - 320), y - half, min(left + width, x + 320), y + half))
    return picture.resize((picture.width * 2, picture.height * 2), Image.Resampling.LANCZOS)


def _whole(scene: Scene) -> Image.Image:
    """The picture of the window."""
    x, y, width, height = scene.box or desktop_box(scene.shot)
    return downscale(_cut(scene.shot, (x, y, x + width, y + height)), 1280)[0]


def _changed_view(before: Scene, after: Scene) -> Image.Image:
    """Compact dirty-rect crop of what changed in the window, falling back to the whole window."""
    area = after.box or desktop_box(after.shot)
    dirty = dirty_box(before, after, area, padding=32)
    if dirty is not None:
        x, y, width, height = dirty
        area_px = max(1, area[2] * area[3])
        if width >= 32 and height >= 32 and width * height < 0.5 * area_px:
            return downscale(_cut(after.shot, (x, y, x + width, y + height)), 1280)[0]
    return _whole(after)


def _cut(shot: Shot, area: tuple[int, int, int, int]) -> Image.Image:
    """The part of a picture between two corners of the desktop."""
    left, top, right, bottom = (
        round(side * shot.scale) - shot.origin[index % 2] for index, side in enumerate(area)
    )
    return shot.image.crop((left, top, right, bottom))


def _open_windows(windows: list[Window] | tuple[Window, ...]) -> str:
    names = [title(window) for window in windows if not window.own and not window.launcher]
    return f"Open windows: {', '.join(names)}." if names else "I see no open window."


def _is_browser(window: Window) -> bool:
    return bool(_BROWSER.search(f"{window.app} {window.title}"))


def _keys(keys: list[str] | tuple[str, ...]) -> str:
    return "+".join(key.capitalize() if len(key) > 1 else key.upper() for key in keys)


def _quoted(text: str) -> str:
    return f'"{text}"' if len(text) <= 60 else f'"{text[:57]}..."'


def _on(state: bool) -> str:
    return "on" if state else "off"


def _number(text: str | None) -> float | None:
    found = re.search(r"-?\d+(?:[.,]\d+)?", text or "")
    return float(found[0].replace(",", ".")) if found else None


def _filled_in(value: str | None, wanted: list[str]) -> bool:
    """Whether the boxes of a date or a time show these entries."""
    if value is None:
        return False
    shown = re.findall(r"\d+|[ap](?=\.?m)", value.casefold())
    return shown == [entry for entry in wanted if entry]


def _shows(value: str, wanted: str) -> bool:
    if value.strip() == wanted.strip() or (wanted and same_name(value, wanted)):
        return True
    # A slider says "80 %" or "80.0" for 80.
    number = _number(wanted)
    return re.fullmatch(r"[\d.,]+ ?%?", wanted.strip()) is not None and (
        _number(value) == number and len(re.findall(r"\d+(?:[.,]\d+)?", value)) == 1
    )


def _twice(check: Callable[[], bool]) -> Callable[[], bool]:
    """The same check, true only when it still holds a moment later."""

    def both() -> bool:
        if not check():
            return False
        time.sleep(0.1)
        return check()

    return both


def _wrote(value: str | None, name: str) -> bool:
    """Whether a field holds a text. An empty one may show its own name as a hint."""
    shown = "".join(
        sign for sign in value or "" if not sign.isspace() and unicodedata.category(sign) != "Cf"
    )
    return bool(shown) and normal(value or "") != normal(name)


def _outside(spot: Spot, scene: Scene) -> str:
    """The way to scroll to a control that lies outside its window, "" when it is inside."""
    element, window = spot.element, scene.window
    if element is None or element.visible or window is None:
        return ""
    (_, top, _, height), y = window.box, spot.place[1]
    return "up" if y < top else "down" if y >= top + height else ""


def _bare(text: str) -> str:
    return re.sub(r"\W", "", text).casefold()


def _contains(value: str, text: str) -> bool:
    """Whether the text arrived. Apps turn quotes around and add capital letters on their own."""
    if _bare(text) not in _bare(value):
        return False
    lines, there = ([bare for one in t.splitlines() if (bare := _bare(one))] for t in (text, value))
    if len(lines) < 2 or len(there) < 2:
        return True  # Some fields do not say where their lines end.
    # The letters alone do not show that a line ended at another place than it should.
    return any(
        there[at].endswith(lines[0])
        and there[at + 1 : at + len(lines) - 1] == lines[1:-1]
        and there[at + len(lines) - 1].startswith(lines[-1])
        for at in range(len(there) - len(lines) + 1)
    )
