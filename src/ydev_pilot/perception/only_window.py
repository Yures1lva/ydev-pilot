"""One window and nothing else, for models that run on somebody else's computer.

A remote model never gets the screen. The person allows one window for one request, and everything
the task sees after that comes from here: the picture of that window alone, even where another one
covers it, and its controls. Other windows keep their place, so that a click never lands on one of
them by mistake, but they have no name.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from PIL import Image

from ydev_pilot.a11y.types import ElementSource, Snapshot
from ydev_pilot.agent.result import CommandFailed, WindowGone
from ydev_pilot.agent.scope import ScopedWindows
from ydev_pilot.interfaces import Shot
from ydev_pilot.perception.windows import Window, WindowSource

#: How often a window without a picture is looked at again before that counts.
_FADES = 10
#: So much of the window becomes one dot, in points. Normal text is no longer readable then.
_DOT = 8


def photograph(window: Window) -> Shot:
    """A picture of this window alone. No part of another program can be in it."""
    if sys.platform != "darwin":
        raise CommandFailed(
            "Only the Mac can photograph one window alone so far, so nothing was sent.",
            "unavailable",
            fix="Use a local model on this computer.",
        )
    import Quartz

    picture = Quartz.CGWindowListCreateImage(
        Quartz.CGRectNull,
        Quartz.kCGWindowListOptionIncludingWindow,
        window.id,
        Quartz.kCGWindowImageBoundsIgnoreFraming,
    )
    width = Quartz.CGImageGetWidth(picture) if picture else 0
    height = Quartz.CGImageGetHeight(picture) if picture else 0
    if width < 2 or height < 2 or window.box[2] < 1:
        raise CommandFailed(
            "The window could not be photographed, so nothing was sent.",
            "unavailable",
            fix="Allow screen recording for this program in the privacy settings of macOS.",
        )
    data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(picture))
    image = Image.frombuffer(
        "RGB", (width, height), bytes(data), "raw", "BGRX", Quartz.CGImageGetBytesPerRow(picture), 1
    )
    scale = width / window.box[2]
    origin = (round(window.box[0] * scale), round(window.box[1] * scale))
    return Shot(image, 1, origin, scale, display_scale=max(1.0, scale))


def _meet(one: Window, other: Window) -> bool:
    """Whether a part of one window lies on the other."""
    left, top, width, height = one.box
    x, y, wide, high = other.box
    return left < x + wide and x < left + width and top < y + high and y < top + height


def blurred(image: Image.Image, width: int, height: int) -> Image.Image:
    """The picture with one dot for 8 points of the window. What is gone cannot be brought back.

    Runs on the thread of the agent, so the sharp picture never gets to the overlay.
    """
    size = (max(1, round(width / _DOT)), max(1, round(height / _DOT)))
    return image.convert("RGB").resize(size, Image.Resampling.BOX)


class ChosenWindow(ScopedWindows):
    """A window source that knows one window by its id. The others are there without a name."""

    def __init__(self, source: WindowSource, window: Window) -> None:
        super().__init__(source, window.app or window.title or "the window")
        self.id = window.id
        self._pid = window.pid

    def choose(self, window: Window) -> None:
        """Go on in another window that the person allowed."""
        self.app = window.app or window.title or "the window"
        self.id = window.id
        self._pid = window.pid

    def matches(self, window: Window) -> bool:
        return window.id == self.id and not window.own

    def windows(self) -> list[Window]:
        return [
            window if self.matches(window) else replace(window, title="", app="")
            for window in self.source.windows()
        ]

    def chosen(self) -> Window:
        window = self.target()
        if window is None:
            raise self._gone()
        return window

    def bring_forward(self) -> Window:
        self.chosen()
        return super().bring_forward()

    def popovers(self) -> list[Window]:
        """Menus and lists of the same program on top of the window, the one in front last.

        They belong to what the person allowed, and without them the picture shows an old state.
        """
        asks = getattr(self.source, "is_popover", None)
        menus = getattr(self.source, "menus", None)
        above: list[Window] = []
        for one in self.source.windows():
            if self.matches(one):
                floating = [w for w in above if _meet(w, one) and asks(w)] if callable(asks) else []
                # macOS keeps menus apart from the windows. They are always in front.
                opened = menus(one) if callable(menus) else []
                return [w for w in (*reversed(floating), *reversed(opened)) if _meet(w, one)]
            if not one.own and one.pid > 0 and one.pid == self._pid:
                above.append(one)
        return []

    def _gone(self) -> CommandFailed:
        return WindowGone(
            "The window you allowed is not there any more, so I stopped.",
            "not_found",
            fix="Open it again and repeat the request.",
        )

    def _open_apps_fix(self) -> str:
        return "Open the window again and repeat the request."


class WindowScreen:
    """A screen that shows the chosen window, whatever monitor or place is asked for."""

    pinned_monitor: int | None = None

    def __init__(
        self, windows: ChosenWindow, take: Callable[[Window], Shot] | None = None
    ) -> None:
        self._windows = windows
        self._take = take or photograph

    def capture(self, monitor: int | None = None) -> Shot:
        # A window that is fading away is still listed, but has no picture any more.
        for _ in range(_FADES):
            try:
                window = self._windows.chosen()
                return self._with_popovers(self._take(window), window)
            except WindowGone:
                raise
            except CommandFailed as error:
                failed = error
                time.sleep(0.05)
        raise failed

    def _with_popovers(self, shot: Shot, window: Window) -> Shot:
        for one in self._windows.popovers():
            try:
                picture = self._take(one).image
            except CommandFailed:
                continue  # It is fading away.
            place = (
                round((one.box[0] - window.box[0]) * shot.scale),
                round((one.box[1] - window.box[1]) * shot.scale),
            )
            shot.image.paste(picture, place)
        return shot

    def capture_at(self, place: tuple[int, int]) -> Shot:
        return self.capture()


class WindowElements:
    """The controls of the chosen window, never those of another one."""

    def __init__(self, source: ElementSource, windows: ChosenWindow) -> None:
        self._source = source
        self._windows = windows

    def __getattr__(self, name: str) -> Any:
        return getattr(self._source, name)

    def snapshot(
        self, max_elements: int = 200, timeout_s: float = 1.5, window: Window | None = None
    ) -> Snapshot:
        chosen = self._windows.chosen()
        if window is not None and window.id != chosen.id:
            return Snapshot("", "", (), "none", "Another window is there.")
        return self._source.snapshot(max_elements, timeout_s, window=chosen)
