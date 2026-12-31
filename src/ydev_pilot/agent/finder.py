"""Look at the desktop and find what a command names.

A control is looked for by its exact name, then by the eyes, then by a close name.
"""

import hashlib
import re
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import partial
from typing import Any, Literal

from ydev_pilot import ledger
from ydev_pilot.a11y.types import Element, ElementSource, Snapshot
from ydev_pilot.agent.cache import RadixCache
from ydev_pilot.agent.result import CommandFailed
from ydev_pilot.agent.scene import (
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
    moving_area,
)
from ydev_pilot.agent.targets import (
    CONTROLS,
    ROLES,
    Reading,
    clean,
    close,
    exact,
    likeness,
    names_beyond,
    nearest_names,
    place_of,
    readings,
    sides,
    split_kind,
    window_named,
)
from ydev_pilot.events import EventBus
from ydev_pilot.grounding.ensemble import EnsembleGrounder
from ydev_pilot.grounding.grounder import VLMLocator
from ydev_pilot.interfaces import Bar, Grounder, ModelError, Screen, Shot
from ydev_pilot.perception.change import difference, wait_until_still
from ydev_pilot.perception.screen import capture_place
from ydev_pilot.perception.windows import Window, WindowSource
from ydev_pilot.safety.killswitch import KillSwitch
from ydev_pilot.safety.policy import press_risk

How = Literal["", "accessibility", "eyes", "keyboard", "system", "closed"]

_LOOKS = 3
_AGAIN_S = 1.0
#: A picture this old shows, together with two new ones, that a window stands still.
_OLD_ENOUGH_S = 0.3
_STRUCTURED = re.compile(r"""\s*[\[{].*["':].*[\]}]\s*$""", re.DOTALL)
#: What a person or a model says for the button that closes a window.
_TO_CLOSE = re.compile(
    r"\b(?:close|closes|closing|fecha\w*|feche\w*|cerrar|cierra|fermer|chiud\w*|schlie\w*|kapat|x)\b"
    r"|[×✕✖]",
    re.IGNORECASE,
)
#: The ring of Ydev Pilot covers a whole monitor and lets every click through. Its bar does not.
_RING_SIZE = 600_000


@dataclass(frozen=True)
class Spot:
    """A control that was found: where it is, what it is called and what found it."""

    place: Place
    name: str
    how: How
    element: Element | None = None

    @property
    def role(self) -> str:
        return self.element.role if self.element else ""

    @property
    def box(self) -> Box | None:
        return self.element.box if self.element else None


class Finder:
    def __init__(
        self,
        screen: Screen,
        elements: ElementSource,
        windows: WindowSource,
        eyes: Grounder,
        *,
        stop: KillSwitch,
        bus: EventBus,
        clear_ring: Callable[[], None],
        bar: Callable[[], Bar | None] = lambda: None,
        cache: RadixCache | None = None,
    ) -> None:
        self.screen = ledger.timed_screen(screen)
        self.elements = elements
        self.windows = windows
        self.eyes = eyes
        self.stop = stop
        self.bus = bus
        self.clear_ring = clear_ring
        self.bar = bar
        self.capture: Callable[[], Shot] = screen.capture
        self._seen = cache if cache is not None else RadixCache()
        self._snapshot: tuple[tuple[Any, ...] | None, Snapshot] | None = None
        self._read: tuple[Shot, float] | None = None
        #: Whether the caller has read the names, so that no control of another name will do.
        self.by_name = False
        self.recent_change: Box | None = None
        self._recent_meta: tuple[int, tuple[int, int], tuple[int, int], int | None] | None = None

    def record_change(self, before: Scene, after: Scene) -> Box | None:
        """Remember a compact dirty region after an action so the next grounding checks it first."""
        dirty = dirty_box(before, after, padding=32)
        if dirty is None:
            self.recent_change = None
            self._recent_meta = None
            return None
        full = desktop_box(after.shot)
        full_area = max(1, full[2] * full[3])
        if dirty[2] < 64 or dirty[3] < 64 or dirty[2] * dirty[3] >= 0.5 * full_area:
            self.recent_change = None
            self._recent_meta = None
            return None
        self.recent_change = dirty
        self._recent_meta = (
            after.shot.monitor,
            after.shot.origin,
            after.shot.image.size,
            after.window.id if after.window else None,
        )
        return dirty

    def _focus_for(self, scene: Scene) -> Box | None:
        if self.recent_change is None or self._recent_meta is None:
            return None
        meta = (
            scene.shot.monitor,
            scene.shot.origin,
            scene.shot.image.size,
            scene.window.id if scene.window else None,
        )
        if meta != self._recent_meta:
            self.recent_change = None
            self._recent_meta = None
            return None
        focus = self.recent_change
        self.recent_change = None
        self._recent_meta = None
        return focus

    # Looking

    def presses_directly(self, window: Window | None) -> bool:
        """Whether the buttons of this window are pressed without the mouse."""
        direct = getattr(self.elements, "presses_directly", None)
        return window is not None and callable(direct) and bool(direct(window))

    def types_directly(self, window: Window | None) -> bool:
        """Whether the fields of this window take a text without the keyboard."""
        direct = getattr(self.elements, "types_directly", None)
        return window is not None and callable(direct) and bool(direct(window))

    def may_stay_behind(self, window: Window | None) -> bool:
        """Whether the person can keep another window in front while this one is worked in.

        It comes to the front only when the place of an action itself is covered, because the
        person has to see what happens there.
        """
        return self.presses_directly(window)

    def look(
        self, *, to_act: bool = True, to_press: bool = False, to_type: bool = False
    ) -> Scene:
        """Read the window the user means, and bring it to the front to act in it.

        to_press says that a button is pressed next, to_type that a text is entered. Where that
        needs no mouse and no keyboard, the window stays where it is, and the person keeps the
        window they work in.
        """
        self.stop.check()
        self.clear_ring()
        window = self.windows.target()
        in_place = to_act and (
            (to_press and self.presses_directly(window))
            or (to_type and self.types_directly(window))
        )
        if (
            window is not None
            and not window.focused
            and not in_place
            and (to_act or self._covered(window))
            # Under approve_all the window comes up with the yes to the action, not before it.
            and not getattr(self.windows, "asks", False)
            and self.windows.activate(window)
        ):
            wait_until_still(self.screen.capture, timeout_s=0.6, still_s=0.1, check=self.stop.check)
            window = self.windows.target() or window
        return self.read(window, self._aim(center(window.box) if window else None))

    def look_at(self, place: Place) -> Scene:
        """Read the window at a place, whatever it is."""
        self.stop.check()
        self.clear_ring()
        return self.read(self.window_at(place), self._aim(place))

    def now(self) -> Scene:
        """The window that is in front at this moment, whatever it is."""
        return self.read(self.windows.target(), self.capture())

    def read(self, window: Window | None, shot: Shot) -> Scene:
        self._read = shot, time.monotonic()
        listed = tuple(self.windows.windows())
        if window is not None:
            # The title may be a new one by now.
            window = next((other for other in listed if other.id == window.id), window)
        return Scene(window, listed, self.snapshot(window, shot), shot)

    def snapshot(self, window: Window | None, shot: Shot | None = None) -> Snapshot:
        """The controls of this window, reused only while its view is the same."""
        view = (shot.monitor, shot.origin, shot.scale, _view_tag(shot)) if shot is not None else ()
        key = (window.id, window.box, window.title, view) if window is not None else None
        if self._snapshot is not None and self._snapshot[0] == key:
            return self._snapshot[1]
        with ledger.span("a11y_read"):
            snapshot = self.elements.snapshot(window=window)
        self._snapshot = (key, snapshot)
        return snapshot

    def out_of_sight(self, window: Window | None, shot: Shot) -> str:
        """The controls above and below the visible part, for a model that only sees a picture."""
        if window is None:
            return ""
        elements = self.snapshot(window, shot).elements
        parts = []
        for where, above in (("above", True), ("below", False)):
            if names := names_beyond(elements, window.box, 24, above=above):
                parts.append(f"{where}: {'; '.join(short(name) for name in names)}")
        return ". ".join(parts)

    def invalidate(self) -> None:
        """Forget a snapshot; call before reading the screen after an action."""
        self._snapshot = None

    def settle(self, scene: Scene) -> Scene:
        """The scene right before an action: hover colors are there, what moves alone is known.

        This has to be quick. A tooltip that comes up later would look like a change.
        """
        with ledger.span("settle_wait"):
            if (still := self._still_the_same(scene)) is not None:
                return replace(scene, shot=still, moving=None)
            shot = wait_until_still(
                self.capture, timeout_s=0.5, still_s=0.15, check=self.stop.check, box=scene.box
            )
            if difference(scene.shot, shot, scene.box):
                scene = self.read(scene.window, shot)
            moving = None
            for _ in range(4):
                later = self.capture()
                if not difference(shot, later, scene.box):
                    break
                moving = moving_area(shot, later, moving)
                time.sleep(0.05)
        return replace(scene, shot=shot, moving=moving)

    def _still_the_same(self, scene: Scene) -> Shot | None:
        """A new picture, when nothing moved since the scene was read, before the pointer came."""
        if self._read is None or self._read[0] is not scene.shot:
            return None
        if time.monotonic() - self._read[1] < _OLD_ENOUGH_S:
            return None
        for wait in (0.0, 0.04):
            time.sleep(wait)
            self.stop.check()
            shot = self.capture()
            if difference(scene.shot, shot, scene.box):
                return None
        return shot

    def rest(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.stop.check()
            time.sleep(min(0.05, left))

    def window_at(self, place: Place) -> Window | None:
        """The window that a click at this place would hit."""
        listed = self.windows.windows()
        hit = getattr(getattr(self.windows, "source", self.windows), "hit", None)
        if callable(hit):
            with suppress(Exception):
                # A menu is not in the list. Then the list decides, as without such a system.
                if (number := hit(place)) and (
                    found := next((one for one in listed if one.id == number), None)
                ) is not None:
                    return found
        for window in listed:
            ring = window.own and window.box[2] * window.box[3] > _RING_SIZE
            if ring or not holds(window.box, place) or self._see_through(window, place):
                continue
            return window
        return None

    def _see_through(self, window: Window, place: Place) -> bool:
        """Whether this is the window of the bar at a place where it shows nothing.

        The bar lets such a click through. Other windows of Ydev Pilot take every click.
        """
        bar = self.bar() if window.own else None
        if bar is None or any(holds(part, place) for part in bar.parts):
            return False
        return all(abs(a - b) <= 2 for a, b in zip(window.box, bar.window, strict=True))

    def _covered(self, window: Window) -> bool:
        """Whether a window of another program lies on top of this one."""
        x, y, width, height = window.box
        for other in self.windows.windows():
            if other.id == window.id:
                return False
            left, top, wide, high = other.box
            apart = left >= x + width or x >= left + wide or top >= y + height or y >= top + high
            if not other.own and not apart:
                return True
        return False

    def _aim(self, place: Place | None) -> Shot:
        """Take this picture and the next ones on the monitor that shows the place."""
        shot = capture_place(self.screen, place)
        self.capture = partial(self.screen.capture, shot.monitor)
        return shot

    # Finding

    def find(self, description: str, scene: Scene, wording: str = "{}") -> tuple[Scene, Spot]:
        """Find one control, with a second look when the screen is still changing.

        wording asks the eyes for the kind of control that is needed. With the bare name they point
        at the label, and a click there does nothing.
        """
        scene, target = self._in_its_window(clean(description), scene)
        if not target.strip():
            raise CommandFailed(
                "No control name was given, so I did not click.",
                "not_found",
                "The action had an empty target.",
                "Name the control to use.",
            )
        if _STRUCTURED.match(target):
            # A model made up a code. The eyes would take it for whatever looks like it.
            raise CommandFailed(
                "That is not the name of a control, so I did not click.",
                "not_found",
                "The target was a piece of code.",
                "Use the name of the control as the screen shows it.",
            )
        for _ in range(_LOOKS):
            spot, elsewhere = self.named(target, scene), ""
            if spot is None:
                try:
                    spot, elsewhere = self.seen(target, scene, wording)
                except ModelError:
                    # Without the eyes a close name is better than nothing.
                    spot = self._similar(target, scene)
                    if spot is None:
                        raise
            spot = spot or self._similar(target, scene)
            if spot is not None:
                closes = spot.element is not None and spot.element.closes_window
                if closes and spot.how == "eyes" and not _TO_CLOSE.search(target):
                    raise CommandFailed(
                        "I only found the button that closes the window, so I did not click.",
                        "not_found",
                        "Nobody asked to close anything.",
                        "Use the name of the control as the screen shows it.",
                    )
                return scene, usable(spot)
            self.rest(_AGAIN_S)
            before, scene = scene, self.look()
            if not changed(before, scene):
                break
        raise self.missing(target, scene, elsewhere)

    def named(self, target: str, scene: Scene) -> Spot | None:
        """Find a control by its exact name, in the words of the app or of another language."""
        for reading in readings(target):
            if not self._means(reading, scene):
                continue
            candidates = [
                element for element in exact(reading, scene.elements) if element.role in CONTROLS
            ]
            found = innermost(candidates)
            # Offscreen copies are safe to ignore for harmless names; a destructive name still asks.
            if (
                len(found) > 1
                and any(not element.visible for element in found)
                and not any(press_risk(element.name, element.role) for element in found)
            ):
                shown = [element for element in found if element.visible]
                found = innermost(shown) if shown else found
            if len(found) == 1:
                return spot_of(found[0])
            if found and reading.name:
                return self._chosen(found, reading, target, scene)
        return None

    def _seen_path(self, question: str, scene: Scene) -> tuple[str, ...]:
        """The shared screen prefix and the branch for this target."""
        window = scene.window
        where = f"{window.id}:{window.title}:{window.box}" if window else "no-window"
        shot = scene.shot
        where = f"{where}@{shot.monitor}:{shot.origin}:{shot.scale}"
        stack = ",".join(f"{other.id}:{other.box}" for other in scene.windows if not other.own)
        tree = tuple(
            (
                element.id,
                element.role,
                element.name,
                element.box,
                element.value,
                element.enabled,
                element.checked,
                element.selected,
                element.expanded,
            )
            for element in scene.elements
        )
        tree_tag = hashlib.sha1(repr(tree).encode()).hexdigest()
        return (where, stack, tree_tag, _view_tag(scene.shot), question)

    def seen(self, target: str, scene: Scene, wording: str = "{}") -> tuple[Spot | None, str]:
        """Ask the eyes. The second value is the title of another window where they saw it."""
        kind = split_kind(readings(target)[0].name)[1]
        question = target if kind else wording.format(target)
        cached = self._seen.get(self._seen_path(question, scene))
        if cached is not None:
            return cached, ""
        focus = self._focus_for(scene)
        with ledger.span("ground"):
            if focus is not None and isinstance(self.eyes, (VLMLocator, EnsembleGrounder)):
                point = self.stop.during(
                    lambda: self.eyes.locate(scene.shot, question, scene.window, focus=focus)
                )
            else:
                point = self.stop.during(
                    lambda: self.eyes.locate(scene.shot, question, scene.window)
                )
        place = (point.x, point.y)
        top = self.window_at(place) if point.found else None
        if point.found and (top is None or same_app(top, scene.window)):
            controls = tuple(element for element in scene.elements if element.role in CONTROLS)
            element = control_at(place, controls)
            name = element.name if element and element.name else short(target)
            spot = Spot(place, name, "eyes", element)
            self._seen.put(self._seen_path(question, scene), spot)
            return spot, ""
        self.bus.emit("point", point=replace(point, found=False), target=target, note=point.note)
        return None, title(top) if top and not top.own else ""

    def _means(self, reading: Reading, scene: Scene) -> bool:
        """Whether a caller who has read the names can mean this.

        "Voice of Ana" is no Voice when nothing here is called Ana.
        """
        if not self.by_name or not reading.place:
            return True
        place = place_of(reading)
        return bool(sides(place)) or any(
            anchor.name and exact(anchor, scene.elements) for anchor in readings(place)
        )

    def missing(self, target: str, scene: Scene, elsewhere: str = "") -> CommandFailed:
        name = short(target)
        error = f"I could not find {name} in {title(scene.window)}."
        if elsewhere:
            return CommandFailed(
                error,
                "not_found",
                f"Something like it is in {elsewhere}, which is another window.",
                f'Say "{name} in {elsewhere}" if you mean that one.',
            )
        names = nearest_names(target, scene.elements)
        seen = (
            f"I can see these there: {', '.join(names)}."
            if names
            else "Nothing on the screen looks like it."
        )
        # "The button at the end of the page" is no name, so tell what the end has.
        below = names_beyond(scene.elements, scene.window.box) if scene.window else []
        rest = f"Out of sight further down: {', '.join(below)}." if below else ""
        return CommandFailed(
            error,
            "not_found",
            " ".join(filter(None, (seen, rest))),
            "Use the name that is on the screen, or open the page with it first.",
        )

    def _in_its_window(self, target: str, scene: Scene) -> tuple[Scene, str]:
        """ "7 on the calculator" is the 7 in that window, so that window has to be in front."""
        if any(
            element.role in CONTROLS
            for reading in readings(target)
            if reading.name and not reading.place
            for element in exact(reading, scene.elements)
        ):
            # The field "Nome de teste" is no "Nome" in a window called Teste.
            return scene, target
        for reading in readings(target):
            window = window_named(place_of(reading), scene.windows) if reading.place else None
            if window is None:
                continue
            if scene.window is None or window.id != scene.window.id:
                self.windows.activate(window)
                scene = self.look()
            return scene, target[: target.rindex(reading.place)].strip()
        return scene, target

    def _similar(self, target: str, scene: Scene) -> Spot | None:
        found = innermost(close(target, scene.elements))
        if len(found) != 1 or self.by_name and not any(
            # One word more or less is another control: Message is not Voice message.
            likeness(reading.name, found[0].name) >= 0.8
            for reading in readings(target)
            if self._means(reading, scene)
        ):
            return None
        return spot_of(found[0])

    def _chosen(self, found: list[Element], reading: Reading, target: str, scene: Scene) -> Spot:
        """One of several controls with the same name."""
        if not reading.ordinal and not reading.place:
            usable = [element for element in found if element.enabled]
            if len(usable) == 1:
                return spot_of(usable[0])
            if usable:
                found = usable
        if reading.ordinal:
            rows = sorted(found, key=lambda e: (round(e.center[1] / 12), e.center[0]))
            index = reading.ordinal - 1 if reading.ordinal > 0 else len(rows) - 1
            if index < len(rows):
                return spot_of(rows[index])
            raise CommandFailed(
                f"There are only {len(rows)} controls named {reading.name}.",
                "not_found",
                f"You asked for number {reading.ordinal}.",
                "Say which one you mean.",
            )
        near = self._near(found, reading, scene)
        if near is not None:
            return spot_of(near)
        if {e.role for e in found} <= {"link"} or {e.role for e in found} <= {"tab"}:
            # Pages repeat a link in the header and the footer. Both lead to the same place.
            return spot_of(found[0])
        if reading.place:
            point = self.stop.during(lambda: self.eyes.locate(scene.shot, target, scene.window))
            closest = min(found, key=lambda e: distance(e.box, (point.x, point.y)))
            if point.found and distance(closest.box, (point.x, point.y)) < 40:
                return spot_of(closest)
        name = found[0].name or short(target)
        raise CommandFailed(
            f"There are {len(found)} controls named {name}, so I did not choose one.",
            "needs_user",
            "The request does not say which one.",
            f'Say it more exactly, for example "the second {name}" or "{name} at the top".',
        )

    def _near(self, found: list[Element], reading: Reading, scene: Scene) -> Element | None:
        """Use the words for the place: a side of the window, or another control beside it."""
        place = place_of(reading)
        if not place or scene.box is None:
            return None
        x, y, width, height = scene.box
        if wanted := sides(place):
            across = {"left": x, "right": x + width}
            down = {"top": y, "bottom": y + height}
            return min(
                found,
                key=lambda e: sum(
                    abs(edges[side] - e.center[axis])
                    for axis, edges in enumerate((across, down))
                    for side in wanted & edges.keys()
                ),
            )
        for anchor in readings(place):
            beside = exact(anchor, scene.elements) if anchor.name else []
            if beside:
                # Things that belong together usually stand in one row.
                ax, ay = beside[0].center
                return min(found, key=lambda e: 3 * abs(e.center[1] - ay) + abs(e.center[0] - ax))
        return None


def _view_tag(shot: Shot) -> str:
    image = shot.image.convert("RGB")
    digest = hashlib.sha1(image.tobytes()).hexdigest()
    return f"{image.width}x{image.height}:{digest}"


def spot_of(element: Element) -> Spot:
    return Spot(element.center, element.name, "accessibility", element)


def usable(spot: Spot) -> Spot:
    if spot.element is not None and not spot.element.enabled:
        raise CommandFailed(
            f"{spot.name} is greyed out, so it cannot be used right now.",
            "not_found",
            "The app has switched it off.",
            "Do what the app needs first, then try again.",
        )
    return spot


def innermost(found: list[Element]) -> list[Element]:
    """Leave out a control around another one with the same name, like a row around its link."""
    return [
        outer
        for outer in found
        if not any(inner.id > outer.id and holds(outer.box, inner.center) for inner in found)
    ]


def same_app(window: Window, other: Window | None) -> bool:
    """Whether two windows belong together, like an app and its menu or its dialog."""
    return other is not None and (
        window.id == other.id or (window.pid == other.pid and window.pid > 0)
    )


def title(window: Window | None) -> str:
    return _cut(window.title or window.app) if window else "the window"


def short(target: str) -> str:
    """What the user called a control, without "the" and "button"."""
    whole = readings(target)[0].name
    name, kind = split_kind(whole)
    return _cut(name if name and kind in ROLES else whole)


def _cut(text: str) -> str:
    return text if len(text) <= 60 else f"{text[:57]}..."
