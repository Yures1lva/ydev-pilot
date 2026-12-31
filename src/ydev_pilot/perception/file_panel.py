"""The window of macOS that asks for a file, worked by the identifiers of its controls.

The same window belongs to every program, so its parts have the same identifiers in every language.
Nothing here presses a key: the executor does that, after it asked here whether the key would go to
the right place.
"""

from __future__ import annotations

from typing import Any

import ApplicationServices as ax

from ydev_pilot.perception.macos import AX_TIMEOUT, attribute
from ydev_pilot.perception.windows import Window

#: Lists of files and folders. They can hold thousands of rows, and no control of the window.
_LISTS = {"AXBrowser", "AXOutline", "AXTable", "AXScrollArea", "AXList", "AXGrid"}
_DEPTH = 6


class FilePanel:
    """The window for a file that a program shows right now."""

    def __init__(self, window: Window) -> None:
        self._application = ax.AXUIElementCreateApplication(window.pid)
        ax.AXUIElementSetMessagingTimeout(self._application, AX_TIMEOUT)

    def _panel(self) -> Any:
        """The window for a file. It hangs on a window of the program or stands for itself."""
        left = list(attribute(self._application, "AXWindows") or [])
        while left:
            node = left.pop(0)
            if attribute(node, "AXIdentifier") == "open-panel":
                return node
            left.extend(attribute(node, "AXSheets") or [])
        return None

    def _find(self, identifier: str) -> Any:
        panel = self._panel()
        left = [(panel, 0)] if panel is not None else []
        while left:
            node, depth = left.pop(0)
            if attribute(node, "AXIdentifier") == identifier:
                return node
            if depth < _DEPTH and attribute(node, "AXRole") not in _LISTS:
                left.extend((one, depth + 1) for one in attribute(node, "AXChildren") or [])
        return None

    def shown(self) -> bool:
        return self._panel() is not None

    def path_box(self) -> bool:
        """Whether the field for a path is open."""
        return self._find("PathTextField") is not None

    def path(self) -> str | None:
        """What the field for a path holds, None when the keyboard would not write into it."""
        if not attribute(self._application, "AXFrontmost"):
            return None
        focused = attribute(self._application, "AXFocusedUIElement")
        if focused is None or attribute(focused, "AXIdentifier") != "PathTextField":
            return None
        return str(attribute(focused, "AXValue") or "")

    def clear_path(self) -> None:
        field = self._find("PathTextField")
        if field is not None:
            ax.AXUIElementSetAttributeValue(field, "AXValue", "")

    def ready(self) -> bool:
        """Whether a file is chosen, so that Open can be pressed."""
        button = self._find("OKButton")
        return button is not None and bool(attribute(button, "AXEnabled"))

    def confirm(self) -> None:
        button = self._find("OKButton")
        if button is not None:
            ax.AXUIElementPerformAction(button, "AXPress")
