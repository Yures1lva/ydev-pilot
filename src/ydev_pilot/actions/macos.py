"""Mouse and keyboard on macOS, sent as Quartz events.

pynput reads the keyboard layout with a call that macOS allows on the main thread only. Anywhere
else that call ends the whole process, so everything here works without it and from any thread.
"""

from __future__ import annotations

import os
import time

import ApplicationServices as ax
import Quartz

from ydev_pilot.keyboard_macos import characters

_MODIFIERS = {
    "shift": Quartz.kCGEventFlagMaskShift,
    "ctrl": Quartz.kCGEventFlagMaskControl,
    "alt": Quartz.kCGEventFlagMaskAlternate,
    "cmd": Quartz.kCGEventFlagMaskCommand,
    "fn": Quartz.kCGEventFlagMaskSecondaryFn,
}
#: System flags that describe a special key rather than inherited process state.
_SYSTEM_FLAGS = Quartz.kCGEventFlagMaskSecondaryFn | Quartz.kCGEventFlagMaskNumericPad
_KEYS = {
    "shift": 56, "ctrl": 59, "alt": 58, "cmd": 55, "fn": 63, "caps_lock": 57,
    "enter": 36, "tab": 48, "space": 49, "backspace": 51, "delete": 117, "esc": 53,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "home": 115, "end": 119, "page_up": 116, "page_down": 121,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113,
    "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90,
}  # fmt: skip
#: Letters on a US keyboard. macOS itself uses them for shortcuts when the layout has no Latin.
_US_LETTERS = dict(zip("asdfhgzxcv", range(10), strict=True)) | {
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "o": 31, "u": 32, "i": 34,
    "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
}  # fmt: skip
#: Panels to open or save a file, and the box for a path that Cmd+Shift+G opens in them.
_FILE_PANELS = {"open-panel", "save-panel", "GoToWindow"}
#: Seconds for which the way of the keys holds while a text is typed.
_WAY_S = 0.5
#: Button number, event for down, up and for moving while it is held.
_BUTTONS = {
    "left": (
        Quartz.kCGMouseButtonLeft,
        Quartz.kCGEventLeftMouseDown,
        Quartz.kCGEventLeftMouseUp,
        Quartz.kCGEventLeftMouseDragged,
    ),
    "right": (
        Quartz.kCGMouseButtonRight,
        Quartz.kCGEventRightMouseDown,
        Quartz.kCGEventRightMouseUp,
        Quartz.kCGEventRightMouseDragged,
    ),
    "middle": (
        Quartz.kCGMouseButtonCenter,
        Quartz.kCGEventOtherMouseDown,
        Quartz.kCGEventOtherMouseUp,
        Quartz.kCGEventOtherMouseDragged,
    ),
}


def _front_pid() -> int:
    options = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    listed = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
    return next(
        (
            int(entry["kCGWindowOwnerPID"])
            for entry in listed
            if not entry["kCGWindowLayer"] and int(entry["kCGWindowOwnerPID"]) != os.getpid()
        ),
        0,
    )


def _file_panel(pid: int) -> bool:
    """Whether the keyboard of this program is in a panel to open or save a file.

    A service of macOS draws these panels. It hears the keyboard, but not the events that are
    sent to the program.
    """
    application = ax.AXUIElementCreateApplication(pid)
    ax.AXUIElementSetMessagingTimeout(application, 0.3)
    error, window = ax.AXUIElementCopyAttributeValue(application, "AXFocusedWindow", None)
    if error or window is None:
        return False
    error, name = ax.AXUIElementCopyAttributeValue(window, "AXIdentifier", None)
    return not error and name in _FILE_PANELS


class MacBackend:
    keys = frozenset(_KEYS)

    def __init__(self) -> None:
        if not Quartz.CGPreflightPostEventAccess():
            Quartz.CGRequestPostEventAccess()
            raise PermissionError(
                "macOS does not let Ydev Pilot use the mouse and keyboard. Open System Settings > "
                "Privacy & Security > Accessibility, switch on the app that started Ydev Pilot, "
                "then try again."
            )
        self._source = Quartz.CGEventSourceCreate(Quartz.kCGEventSourceStateHIDSystemState)
        # Otherwise macOS ignores the real mouse for a quarter second after every event.
        Quartz.CGEventSourceSetLocalEventsSuppressionInterval(self._source, 0)
        self._flags = 0
        self._to = 0
        self._to_read = float("-inf")
        self._held: str | None = None
        self._place: tuple[int, int] | None = None
        self._characters: dict[str, tuple[int, int]] = {}
        self._characters_read = float("-inf")
        self._characters_command = 0

    def position(self) -> tuple[int, int]:
        place = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return round(place.x), round(place.y)

    def move_to(self, x: int, y: int) -> None:
        self._place = (x, y)
        if self._held is None:
            self._mouse(Quartz.kCGEventMouseMoved, Quartz.kCGMouseButtonLeft)
        else:
            number, _, _, dragged = _BUTTONS[self._held]
            self._mouse(dragged, number)

    def mouse_down(self, button: str, clicks: int = 1) -> None:
        number, down, _, _ = _BUTTONS[button]
        self._mouse(down, number, clicks)
        self._held = button

    def mouse_up(self, button: str, clicks: int = 1) -> None:
        number, _, up, _ = _BUTTONS[button]
        self._held = None
        self._mouse(up, number, clicks)

    def scroll_by(self, dx: int, dy: int) -> None:
        event = Quartz.CGEventCreateScrollWheelEvent(
            self._source, Quartz.kCGScrollEventUnitLine, 2, dy * 3, -dx * 3
        )
        self._post(event, self._flags)

    def _find_way(self, still_good_s: float = 0.0) -> None:
        """Find the program that gets the next keys, 0 for the way of a real keyboard."""
        if time.monotonic() - self._to_read < still_good_s:
            return
        pid = _front_pid()
        self._to = 0 if pid and _file_panel(pid) else pid
        self._to_read = time.monotonic()

    def lacks(self, names: list[str]) -> str | None:
        """The first of these keys that the layout in use does not have."""
        held = self._flags
        self._flags = _MODIFIERS["cmd"] if "cmd" in names else 0
        try:
            return next(
                (
                    name
                    for name in names
                    if name not in _KEYS
                    and name not in _US_LETTERS
                    and name not in self._layout()
                ),
                None,
            )
        finally:
            self._flags = held

    def key_down(self, key: str) -> None:
        if not self._flags:
            # All keys of a shortcut go the same way, or one would stay down.
            self._find_way()
        self._flags |= _MODIFIERS.get(key, 0)
        self._press(key, True)

    def key_up(self, key: str) -> None:
        self._flags &= ~_MODIFIERS.get(key, 0)
        self._press(key, False)

    def type_character(self, character: str) -> None:
        self._find_way(_WAY_S)
        for down in (True, False):
            event = Quartz.CGEventCreateKeyboardEvent(self._source, 0, down)
            units = len(character.encode("utf-16-le")) // 2
            Quartz.CGEventKeyboardSetUnicodeString(event, units, character)
            self._post(event, 0, keyboard=True)

    def _press(self, key: str, down: bool) -> None:
        code, flags = _KEYS.get(key), 0
        if code is None:
            layout = self._layout()

            if key in layout:
                code, flags = layout[key]
            elif key in _US_LETTERS:
                code = _US_LETTERS[key]
            else:
                raise ValueError(f"The keyboard layout in use has no key for {key!r}.")
        event = Quartz.CGEventCreateKeyboardEvent(self._source, code, down)
        self._post(event, self._flags | flags, release=not down, keyboard=True)

    def _mouse(self, kind: int, button: int, clicks: int = 0) -> None:
        place = self._place or self.position()
        event = Quartz.CGEventCreateMouseEvent(self._source, kind, place, button)
        if clicks:
            Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, clicks)
        self._post(event, self._flags)

    def _post(
        self, event: object, modifiers: int, *, release: bool = False, keyboard: bool = False
    ) -> None:
        # A new event carries the keyboard state and private flags of this process. Only the
        # documented system flags and the modifiers set by Ydev Pilot may reach another app.
        kept = Quartz.CGEventGetFlags(event) & _SYSTEM_FLAGS
        if release:
            kept &= ~Quartz.kCGEventFlagMaskSecondaryFn
        Quartz.CGEventSetFlags(event, kept | modifiers)
        if keyboard and self._to:
            Quartz.CGEventPostToPid(self._to, event)
        else:
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def _layout(self) -> dict[str, tuple[int, int]]:
        """Return key code and modifiers for every character the layout in use can type."""
        command = self._flags & _MODIFIERS["cmd"]
        if self._characters_command == command and time.monotonic() - self._characters_read < 30:
            return self._characters
        found: dict[str, tuple[int, int]] = {}
        both = (0, _MODIFIERS["shift"])
        for flags, typed in zip(both, characters(*(command | one for one in both)), strict=True):
            for code, character in enumerate(typed):
                if character and character.isprintable():
                    found.setdefault(character, (code, flags))
        self._characters = found
        self._characters_read = time.monotonic()
        self._characters_command = command
        return found
