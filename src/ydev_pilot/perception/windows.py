"""Desktop windows, front to back."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable, Iterable
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import cache, cached_property
from typing import Protocol

OWN_TITLE = "ydev-pilot"
#: The largest tip or floating button, in square points. The smallest alerts are larger.
_FLOATS = 20_000


@dataclass(frozen=True)
class Window:
    """One visible window. box is x, y, width, height in the units the mouse uses.

    elevated is True when its app runs as administrator and Ydev Pilot does not, so Windows
    drops the input Ydev Pilot sends it.
    """

    id: int
    title: str = ""
    app: str = ""
    pid: int = 0
    box: tuple[int, int, int, int] = (0, 0, 0, 0)
    focused: bool = False
    own: bool = False
    launcher: bool = False
    elevated: bool = False


class WindowSource(Protocol):
    def windows(self) -> list[Window]:
        """Return the visible windows, front to back."""
        ...

    def target(self) -> Window | None:
        """Return the front window the user means.

        Windows of Ydev Pilot and the terminal that started it are skipped.
        """
        ...

    def activate(self, window: Window) -> bool:
        """Bring a window to the front and report whether it got there."""
        ...

    def close(self, window: Window) -> bool:
        """Ask the system to close a window and report whether it left the screen."""
        ...

    def minimize(self, window: Window) -> bool:
        """Ask the system to minimize a window and report whether it left the screen."""
        ...


class NoWindows:
    """Stands in where windows cannot be listed. note says why."""

    def __init__(self, note: str) -> None:
        self.note = note

    def windows(self) -> list[Window]:
        return []

    def target(self) -> Window | None:
        return None

    def activate(self, window: Window) -> bool:
        return False

    def close(self, window: Window) -> bool:
        return False

    def minimize(self, window: Window) -> bool:
        return False


def only_floats(size: tuple[int, int], sizes: Iterable[tuple[int, int]]) -> bool:
    """Whether a window of this size is only a tip or a floating button of its program.

    sizes are those of the windows of the program. An alert is small too, but not that small.
    """
    area = size[0] * size[1]
    return area < _FLOATS and any(area * 30 < wide * high for wide, high in sizes)


def dialog_over(window: Window, source: WindowSource) -> Window | None:
    """The dialog that the program of this window has open on top of it, if there is one.

    A second main window is no dialog, and neither is a tip or a list of suggestions. Where the
    source can ask the system, that decides. Otherwise the place and the size do.
    """
    listed = source.windows()
    sizes = [one.box[2:] for one in listed if one.pid == window.pid]
    left, top, width, height = window.box
    for one in listed:
        if one.id == window.id:
            return None
        if one.own or one.pid != window.pid or window.pid <= 0:
            continue
        x, y = one.box[0] + one.box[2] // 2, one.box[1] + one.box[3] // 2
        inside = left <= x < left + width and top <= y < top + height
        smaller = one.box[2] * one.box[3] < width * height
        if not (inside and smaller) or only_floats(one.box[2:], sizes):
            continue
        asks = getattr(source, "is_dialog", None)
        if not callable(asks) or asks(one):
            return one
    return None


def make_windows() -> WindowSource:
    """Create the window source for this platform. Never raises."""
    try:
        return _platform_windows()
    except Exception as exc:
        return NoWindows(f"The open windows cannot be listed: {exc}")


@cache
def _platform_windows() -> WindowSource:
    if sys.platform == "win32":
        from ydev_pilot.perception.win32 import Win32Windows

        return Win32Windows()
    if sys.platform == "darwin":
        from ydev_pilot.perception.macos import MacWindows

        return MacWindows()
    from ydev_pilot.perception.x11 import X11Windows

    return X11Windows()


class DesktopWindows:
    """What the platform sources share: whose window is it, and which one is meant."""

    #: Processes whose windows are the desktop itself. They start terminals and are never skipped.
    shells: frozenset[str] = frozenset()

    def read(self) -> list[tuple[Window, bool]]:
        """Return each visible window, front to back, and whether it always stays on top."""
        raise NotImplementedError

    def parent(self, pid: int) -> int:
        """Return the parent process, or 0."""
        raise NotImplementedError

    def program(self, pid: int) -> str:
        """Return the file name of the program."""
        raise NotImplementedError

    def extra_launchers(self) -> list[int]:
        """Return processes that show this terminal without being its parent."""
        return []

    def close(self, window: Window) -> bool:
        return False

    def minimize(self, window: Window) -> bool:
        return False

    def windows(self) -> list[Window]:
        return [window for window, _ in self._marked()]

    def target(self) -> Window | None:
        found = [pair for pair in self._marked() if not pair[0].own and not pair[0].launcher]
        # A window that always stays on top is in front without being the one in use.
        best = min(found, key=lambda pair: (not pair[0].focused, pair[1]), default=None)
        return None if best is None else best[0]

    def _marked(self) -> list[tuple[Window, bool]]:
        found = self.read()
        pids = {window.pid for window, _ in found}
        launchers: set[int] = set()
        for chain in self._chains:
            launchers.update([pid for pid in chain if pid in pids][:1])
        marked = []
        for window, on_top in found:
            own = self._is_own(window)
            launcher = not own and window.pid in launchers
            marked.append((replace(window, own=own, launcher=launcher), on_top))
        return marked

    def _is_own(self, window: Window) -> bool:
        if window.pid == os.getpid():
            return True
        return window.title == OWN_TITLE and self.program(window.pid).lower().startswith(
            ("python", "ydev-pilot")
        )

    @cached_property
    def _chains(self) -> list[list[int]]:
        """Process chains above Ydev Pilot. The nearest process with a window is the terminal."""
        starts = [os.getpid(), *_tmux_clients()]
        chains = [ancestors(self.parent, pid) for pid in starts]
        chains.extend([pid] for pid in self.extra_launchers())
        return [[pid for pid in chain if self.program(pid) not in self.shells] for chain in chains]


def ancestors(parent: Callable[[int], int], pid: int) -> list[int]:
    """Return the processes above pid, nearest first."""
    found: list[int] = []
    while (pid := parent(pid)) > 1 and pid not in found:
        found.append(pid)
    return found


def _tmux_clients() -> list[int]:
    """Inside tmux the parent is the tmux server, so ask which terminals show the session."""
    if not os.environ.get("TMUX"):
        return []
    with suppress(OSError, subprocess.SubprocessError, ValueError):
        listed = subprocess.run(
            ["tmux", "list-clients", "-t", os.environ.get("TMUX_PANE", ""), "-F", "#{client_pid}"],
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        return [int(line) for line in listed.stdout.split()]
    return []
