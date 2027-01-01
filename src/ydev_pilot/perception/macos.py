"""Windows on a macOS desktop, read from the window server.

NSWorkspace and NSRunningApplication learn about other apps from the main run loop. A process
without one sees the same front app for ever, so nothing here asks them which app is in front.
"""

from __future__ import annotations

import ctypes
import os
import struct
import time
from pathlib import PurePath
from typing import Any

import ApplicationServices as ax
import objc
import Quartz
from AppKit import NSRunningApplication, NSWindow

from ydev_pilot.perception.windows import DesktopWindows, Window, only_floats

_libproc = ctypes.CDLL("/usr/lib/libproc.dylib")
_services = ctypes.CDLL(
    "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
)
#: Normal, floating, torn off and modal windows. The menu bar, the Dock and menus are above.
_LAYERS = range(0, 20)
#: Where macOS opens menus, also the list of a choice on a web page.
_MENU_LAYER = 101
AX_TIMEOUT = 1.0
_DIALOGS = {"AXDialog", "AXSystemDialog"}
_FILE_PANELS = {"open-panel", "save-panel", "GoToWindow"}


def _is_picker(size: tuple[int, int], sizes: list[tuple[int, int]]) -> bool:
    """Whether a window without a title is as small as the calendar that Safari opens for a date.

    The smallest alert of macOS has twice that area.
    """
    area = size[0] * size[1]
    return area < 22_000 and any(area * 8 < wide * high for wide, high in sizes)


class MacWindows(DesktopWindows):
    shells = frozenset({"Finder", "launchd"})

    def read(self) -> list[tuple[Window, bool]]:
        options = (
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        )
        # Apps keep invisible zero-size helpers, and one listed first would pass for the front app.
        listed = [
            entry
            for entry in Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
            if all(round(entry["kCGWindowBounds"][side]) > 0 for side in ("Width", "Height"))
        ]
        front = next(
            (int(entry["kCGWindowOwnerPID"]) for entry in listed if not entry["kCGWindowLayer"]), 0
        )
        sizes: dict[int, list[tuple[int, int]]] = {}
        for entry in listed:
            sizes.setdefault(int(entry["kCGWindowOwnerPID"]), []).append(_size(entry))
        found = []
        for entry in listed:
            layer, pid = int(entry["kCGWindowLayer"]), int(entry["kCGWindowOwnerPID"])
            if layer not in _LAYERS and pid != os.getpid():
                continue
            if not entry.get("kCGWindowAlpha", 1):
                continue
            bounds = entry["kCGWindowBounds"]
            floats = only_floats(_size(entry), sizes[pid]) or (
                not entry.get("kCGWindowName") and _is_picker(_size(entry), sizes[pid])
            )
            focused = pid == front and layer in _LAYERS and not floats
            if focused:
                front = 0
            window = Window(
                id=int(entry["kCGWindowNumber"]),
                title=str(entry.get("kCGWindowName") or ""),
                app=str(entry.get("kCGWindowOwnerName") or ""),
                pid=pid,
                box=tuple(round(bounds[side]) for side in ("X", "Y", "Width", "Height")),
                focused=focused,
            )
            found.append((window, layer > 0 or floats))
        return found

    def menus(self, program: Window) -> list[Window]:
        """The open menus of the program of this window, the one in front first.

        They are no windows to work in, so windows() leaves them out.
        """
        options = Quartz.kCGWindowListOptionOnScreenOnly
        return [
            Window(
                id=int(entry["kCGWindowNumber"]),
                app=program.app,
                pid=program.pid,
                box=tuple(
                    round(entry["kCGWindowBounds"][side]) for side in ("X", "Y", "Width", "Height")
                ),
            )
            for entry in Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
            if int(entry["kCGWindowLayer"]) == _MENU_LAYER
            and int(entry["kCGWindowOwnerPID"]) == program.pid
            and entry.get("kCGWindowAlpha", 1)
        ]

    def hit(self, place: tuple[int, int]) -> int:
        """The id of the window that would get a click here, 0 when the system does not tell.

        The list of windows also has layers that let every click through, such as the frame that an
        assistant draws around the screen. Only the system knows which ones do.
        """
        # AppKit counts from the bottom of the first screen.
        height = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()).size.height
        point = (place[0] + 0.5, height - place[1] - 0.5)
        return int(NSWindow.windowNumberAtPoint_belowWindowWithWindowNumber_(point, 0))

    def activate(self, window: Window) -> bool:
        if window.pid == os.getpid():
            # The agent runs on a thread of its own, and macOS ends a program that raises its
            # own window from there.
            return window.focused
        application, element = self._element(window)
        if element is not None:
            ax.AXUIElementPerformAction(element, "AXRaise")
            ax.AXUIElementSetAttributeValue(element, "AXMain", True)
        ax.AXUIElementSetAttributeValue(application, "AXFrontmost", True)
        # That has no effect while a system alert is in front, and this alone raises other windows.
        running = NSRunningApplication.runningApplicationWithProcessIdentifier_(window.pid)
        if running is not None:
            running.activateWithOptions_(2)
        # The keyboard moves at once, the stacking order a little later.
        deadline = time.monotonic() + 1
        while True:
            found = self.read()
            front = next((w for w, on_top in found if not on_top or w.id == window.id), window)
            if front.focused and front.id == window.id and self.awake(window):
                return True
            if any(on_top and w.id == window.id for w, on_top in found) and any(
                w.focused and w.pid == window.pid for w, _ in found
            ):
                # A tip or a palette is on top as soon as its program is in front.
                return True
            if time.monotonic() >= deadline:
                # A sheet or dialog of the same app may be in front of its window.
                return front.focused and front.pid == window.pid
            time.sleep(0.02)

    def awake(self, window: Window) -> bool:
        """Whether the program of this window is the active one.

        Its window can be the first in the list while the bar of Ydev Pilot is active. The first
        click on such a web page only activates the program, and the page never gets it.
        """
        if window.pid == os.getpid():
            return True
        running = NSRunningApplication.runningApplicationWithProcessIdentifier_(window.pid)
        if running is None or running.activationPolicy():
            # A helper, such as the one that shows the window for a file, is never active.
            return True
        application = ax.AXUIElementCreateApplication(window.pid)
        ax.AXUIElementSetMessagingTimeout(application, AX_TIMEOUT)
        active = attribute(application, "AXFrontmost")
        return active is None or bool(active)

    def has_keyboard(self, window: Window) -> bool:
        """Whether keys go into this window, also when a list of its program lies in front of it."""
        application = ax.AXUIElementCreateApplication(window.pid)
        ax.AXUIElementSetMessagingTimeout(application, AX_TIMEOUT)
        element = attribute(application, "AXFocusedWindow")
        return (
            bool(attribute(application, "AXFrontmost"))
            and element is not None
            and window_id(element) == window.id
            and not sheets_of(element)
        )

    def file_panel(self, window: Window) -> Any:
        """The window for a file to open, when this is it or its field for a path, else None."""
        application = ax.AXUIElementCreateApplication(window.pid)
        ax.AXUIElementSetMessagingTimeout(application, AX_TIMEOUT)
        element = attribute(application, "AXFocusedWindow")
        for candidate in (element, *sheets_of(element)) if element is not None else ():
            if (
                window_id(candidate) == window.id
                and attribute(candidate, "AXIdentifier") in _FILE_PANELS - {"save-panel"}
            ):
                from ydev_pilot.perception.file_panel import FilePanel

                panel = FilePanel(window)
                return panel if panel.shown() else None
        return None

    def is_popover(self, window: Window) -> bool:
        """Whether this is a menu or a list of its program, which the program calls no window."""
        application = ax.AXUIElementCreateApplication(window.pid)
        ax.AXUIElementSetMessagingTimeout(application, AX_TIMEOUT)
        known = attribute(application, "AXWindows")
        if known is None:
            return False
        left = list(known)
        while left:
            one = left.pop()
            if window_id(one) == window.id:
                return False
            left.extend(sheets_of(one))
        return True

    def is_dialog(self, window: Window) -> bool:
        """Whether this window has the keyboard of its program and asks something."""
        application = ax.AXUIElementCreateApplication(window.pid)
        ax.AXUIElementSetMessagingTimeout(application, AX_TIMEOUT)
        element = attribute(application, "AXFocusedWindow")
        if element is None:
            return False
        for candidate in (element, *sheets_of(element)):
            if window_id(candidate) == window.id and (
                attribute(candidate, "AXRole") == "AXSheet"
                or attribute(candidate, "AXSubrole") in _DIALOGS
                or attribute(candidate, "AXIdentifier") in _FILE_PANELS
                or bool(attribute(candidate, "AXModal"))
            ):
                return True
        return False

    def close(self, window: Window) -> bool:
        _, element = self._element(window)
        button = attribute(element, "AXCloseButton") if element is not None else None
        if button is None or ax.AXUIElementPerformAction(button, "AXPress"):
            return False
        return self._wait_gone(window)

    def minimize(self, window: Window) -> bool:
        _, element = self._element(window)
        if element is None or ax.AXUIElementSetAttributeValue(element, "AXMinimized", True):
            return False
        return self._wait_gone(window)

    def _element(self, window: Window) -> tuple[Any, Any | None]:
        application = ax.AXUIElementCreateApplication(window.pid)
        ax.AXUIElementSetMessagingTimeout(application, AX_TIMEOUT)
        element = next(
            (
                candidate
                for candidate in attribute(application, "AXWindows") or []
                if window_id(candidate) == window.id
            ),
            None,
        )
        return application, element

    def _wait_gone(self, window: Window) -> bool:
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            if window.id not in {found.id for found, _ in self.read()}:
                return True
            time.sleep(0.02)
        return window.id not in {found.id for found, _ in self.read()}

    def parent(self, pid: int) -> int:
        info = _process_info(pid)
        return struct.unpack_from("I", info, 4)[0] if info else 0

    def program(self, pid: int) -> str:
        path = ctypes.create_string_buffer(4096)
        _libproc.proc_pidpath(pid, path, len(path))
        return PurePath(os.fsdecode(path.value)).name

    def extra_launchers(self) -> list[int]:
        # macOS names the app in the environment, also when its helper started the shell.
        bundle = os.environ.get("__CFBundleIdentifier", "")  # noqa: SIM112
        running = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle) or []
        return [int(app.processIdentifier()) for app in running] if bundle else []


def _size(entry: Any) -> tuple[int, int]:
    bounds = entry["kCGWindowBounds"]
    return round(bounds["Width"]), round(bounds["Height"])


def attribute(element: Any, name: str) -> Any:
    error, value = ax.AXUIElementCopyAttributeValue(element, name, None)
    return None if error else value


def sheets_of(element: Any) -> list[Any]:
    """The dialogs that hang on a window. Programs made for the iPad, such as WhatsApp, only have
    them among the children."""
    found = attribute(element, "AXSheets")
    if found:
        return list(found)
    children = attribute(element, "AXChildren") or []
    return [one for one in children if attribute(one, "AXRole") == "AXSheet"]


def window_id(element: Any) -> int:
    """Return the window server's number of an accessibility window, or 0."""
    number = ctypes.c_uint32()
    pointer = ctypes.c_void_p(objc.pyobjc_id(element))
    error = _services._AXUIElementGetWindow(pointer, ctypes.byref(number))
    return 0 if error else number.value


def _process_info(pid: int) -> bytes:
    """Return proc_bsdshortinfo, the one record macOS gives about processes of other users."""
    info = ctypes.create_string_buffer(64)
    size = _libproc.proc_pidinfo(pid, 13, ctypes.c_uint64(0), info, len(info))
    return info.raw if size == len(info) else b""
