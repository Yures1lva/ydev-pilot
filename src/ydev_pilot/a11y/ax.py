"""macOS accessibility elements from ApplicationServices."""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Callable, Iterable
from typing import Any

from ydev_pilot.a11y.base import (
    AX_ROLES,
    TraversalBudget,
    clean_name,
    clip,
    keep_element,
    map_box,
    normalize_role,
)
from ydev_pilot.a11y.types import Element, Snapshot
from ydev_pilot.perception.windows import Window, WindowSource, make_windows

_FILE_PANELS = {"open-panel", "save-panel"}
_CHECKED_ROLES = {"checkbox", "radio", "switch"}
_SELECTED_ROLES = {"tab", "listitem", "treeitem"}
#: What the parts of a date or a time are called, in the languages of the system.
_PARTS = {
    "day": {"day", "dia", "día", "jour", "tag", "giorno"},
    "month": {"month", "mês", "mes", "mois", "monat", "mese"},
    "year": {"year", "ano", "año", "année", "jahr", "anno"},
    "hour": {"hour", "hours", "hora", "horas", "heure", "heures", "stunde", "stunden", "ora"},
    "minute": {"minute", "minutes", "minuto", "minutos", "minuten", "minuti"},
    "second": {"second", "seconds", "segundo", "segundos", "seconde", "sekunden", "secondi"},
    "half": {"am/pm", "ante meridiem/post meridiem"},
}
_VALUE_ROLES = {"combobox", "slider", "textbox"}
#: Programs whose buttons are pressed without the mouse, so the person can go on using it.
_CALCULATOR = "com.apple.calculator"
_DIRECT_APPS = {_CALCULATOR, "com.apple.Notes"}
#: Programs whose fields take a text without the keyboard.
_DIRECT_TEXT = {"com.apple.Notes"}
_KEPT_HANDLES = 1000
_CANNOT_COMPLETE = -25204
#: So many entries of an open menu are read besides the controls of the window.
_MENU_ENTRIES = 400
_PERMISSION_NOTE = (
    "Accessibility permission is required. Enable Ydev Pilot in "
    "System Settings > Privacy & Security > Accessibility."
)


def _load_ax() -> Any:
    import ApplicationServices

    return ApplicationServices


def _window_id(element: Any) -> int:
    from ydev_pilot.perception.macos import window_id

    return window_id(element)


def _bundle_id(pid: int) -> str:
    from AppKit import NSRunningApplication

    program = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return str(program.bundleIdentifier() or "") if program is not None else ""


class AxSource:
    """Read the accessibility tree of one window."""

    def __init__(
        self,
        windows: WindowSource | None = None,
        *,
        clock: Callable[[], float] | None = None,
        mouse_free_apps: Iterable[str] = (),
        electron_apps: Iterable[str] = (),
    ) -> None:
        self._direct_apps = _DIRECT_APPS | set(mouse_free_apps)
        self._electron_apps = set(electron_apps)
        self._opened_up: set[int] = set()
        self._services = _load_ax()
        self._windows = windows or make_windows()
        self._clock = clock or time.monotonic
        self._handles: dict[str, Any] = {}
        self._made = 0
        self._hidden: dict[str, Any] = {}
        #: Whether the window read last belongs to a program whose buttons need no mouse.
        self.direct = False
        self._text = False

    def presses_directly(self, window: Window) -> bool:
        """Whether the buttons of this window are pressed without the mouse."""
        try:
            return _bundle_id(window.pid) in self._direct_apps
        except Exception:
            return False

    def types_directly(self, window: Window) -> bool:
        """Whether the fields of this window take a text without the keyboard."""
        try:
            return _bundle_id(window.pid) in _DIRECT_TEXT
        except Exception:
            return False

    def display(self, window: Window) -> tuple[str, str] | None:
        """The last sum of the Calculator and what its display shows, or None elsewhere."""
        try:
            if _bundle_id(window.pid) != _CALCULATOR:
                return None
            left, shown = [self._root(window)], {}
            for _ in range(300):
                if not left:
                    break
                node = left.pop()
                children = self._attribute(node, "AXChildren") or []
                place = self._attribute(node, "AXIdentifier")
                if place in {"StandardResultView", "StandardInputView"}:
                    values = (self._attribute(child, "AXValue") for child in children)
                    said = "".join(str(value) for value in values if value is not None)
                    shown[place] = said.replace("\u200e", "").strip()
                else:
                    left.extend(children)
        except Exception:
            return None
        now = shown.get("StandardInputView")
        return (shown.get("StandardResultView", ""), now) if now else None

    def set_text(
        self, element: Element, text: str, *, replace: bool = True, timeout_s: float = 1.0
    ) -> bool:
        """Add a text to a field without the keyboard. False means that nothing was written.

        It never replaces anything: a text goes to the caret, or to the end when the field has no
        caret, and a selection stays as it is.
        """
        node = self._handles.get(element.ref)
        if replace or node is None or not element.enabled or element.role != "textbox":
            return False
        services = self._services
        services.AXUIElementSetMessagingTimeout(node, timeout_s)
        place = self._caret(node) if element.focused else self._attribute(
            node, "AXNumberOfCharacters"
        )
        if place is None:
            return False
        caret = services.AXValueCreate(services.kAXValueTypeCFRange, (int(place), 0))
        if services.AXUIElementSetAttributeValue(node, "AXSelectedTextRange", caret) != 0:
            return False
        error = services.AXUIElementSetAttributeValue(node, "AXSelectedText", text)
        return error in {0, _CANNOT_COMPLETE}

    def exchange(self, element: Element, old: str, new: str, *, timeout_s: float = 1.0) -> bool:
        """Put new words in the place of old ones that a field holds exactly once."""
        node = self._handles.get(element.ref)
        if node is None or not element.enabled or element.role != "textbox":
            return False
        services = self._services
        services.AXUIElementSetMessagingTimeout(node, timeout_s)
        value = self._attribute(node, "AXValue")
        if not old or not isinstance(value, str) or value.count(old) != 1:
            return False
        # macOS counts in UTF-16, where an emoji is two long.
        start, length = (
            len(part.encode("utf-16-le")) // 2 for part in (value[: value.index(old)], old)
        )
        place = services.AXValueCreate(services.kAXValueTypeCFRange, (start, length))
        if services.AXUIElementSetAttributeValue(node, "AXSelectedTextRange", place) != 0:
            return False
        if self._attribute(node, "AXSelectedText") != old:
            return False  # Something else is marked, and that must not be lost.
        error = services.AXUIElementSetAttributeValue(node, "AXSelectedText", new)
        return error in {0, _CANNOT_COMPLETE}

    def _writable(self, node: Any) -> bool:
        error, writable = self._services.AXUIElementIsAttributeSettable(node, "AXValue", None)
        return error == 0 and bool(writable)

    def _caret(self, node: Any) -> int | None:
        """The end of the selection, so that a text never takes the place of what is selected."""
        chosen = self._attribute(node, "AXSelectedTextRange")
        if chosen is None:
            return None
        found, area = self._services.AXValueGetValue(
            chosen, self._services.kAXValueTypeCFRange, None
        )
        return int(area[0]) + int(area[1]) if found else None

    def invoke(self, element: Element, *, timeout_s: float = 1.0) -> bool:
        """Press a button without the mouse. False means that nothing was pressed."""
        node = self._handles.get(element.ref)
        if node is None or not element.enabled or element.role != "button":
            return False
        self._services.AXUIElementSetMessagingTimeout(node, timeout_s)
        error = self._services.AXUIElementPerformAction(node, "AXPress")
        # Without an answer in time the press may have arrived. A second one could do harm, and
        # the screen shows whether it worked.
        return error in {0, _CANNOT_COMPLETE}

    def reveal(self, element: Element, *, timeout_s: float = 1.0) -> bool:
        """Ask the program to scroll until this control shows. It presses nothing."""
        node = self._hidden.get(element.hidden_ref)
        if node is None:
            return False
        self._services.AXUIElementSetMessagingTimeout(node, timeout_s)
        error = self._services.AXUIElementPerformAction(node, "AXScrollToVisible")
        return error in {0, _CANNOT_COMPLETE}

    def _hide(self, node: Any) -> str:
        self._made += 1
        ref = f"ax:{self._made}"
        self._hidden[ref] = node
        return ref

    def _handle(self, node: Any) -> str:
        self._made += 1
        ref = f"ax:{self._made}"
        self._handles[ref] = node
        while len(self._handles) > _KEPT_HANDLES:
            del self._handles[next(iter(self._handles))]
        return ref

    def snapshot(
        self,
        max_elements: int = 200,
        timeout_s: float = 1.5,
        window: Window | None = None,
    ) -> Snapshot:
        if not self._services.AXIsProcessTrusted():
            return Snapshot(app="", window="", elements=(), source="none", note=_PERMISSION_NOTE)
        window = window or self._windows.target()
        if window is None:
            return Snapshot(app="", window="", elements=(), source="ax", note="no window is open")
        self._hidden = {}
        self.direct = self.presses_directly(window)
        self._text = self.types_directly(window)
        try:
            budget = TraversalBudget(max_elements, timeout_s, self._clock)
            root = self._root(window)
            if root is None:
                elements, note = [], "the window has no accessibility information"
            else:
                elements, note = self._walk(root, budget, window.box, self._menus(window))
        except Exception as exc:
            elements, note = [], f"Accessibility snapshot failed: {exc}"
        if not elements and not note:
            note = "no actionable elements"
        return Snapshot(
            app=window.app,
            window=clean_name(window.title),
            elements=tuple(elements),
            source="ax",
            note=note,
        )

    def _date_parts(
        self, node: Any, when: Any
    ) -> tuple[tuple[tuple[str, tuple[int, int, int, int]], ...], str | None]:
        """The boxes of a date or a time and the text they show, "" while it is not filled in.

        The field itself tells the date of today as long as it is empty. Only its parts say 0.
        """
        leaves: list[Any] = []
        stack = [node]
        while stack and len(leaves) < 20:
            one = stack.pop()
            if self._attribute(one, "AXRole") in {"AXIncrementor", "AXStaticText"}:
                leaves.append(one)
            else:
                stack.extend(reversed(self._attribute(one, "AXChildren") or []))
        parts, text, empty = [], "", False
        for leaf in leaves:
            value = self._attribute(leaf, "AXValue")
            if self._attribute(leaf, "AXRole") == "AXStaticText":
                text += str(value or "")
                continue
            title = str(self._attribute(leaf, "AXTitle") or "").strip().casefold()
            kind = next((kind for kind, names in _PARTS.items() if title in names), None)
            box = self._box(leaf)
            if kind is None or box is None:
                return (), None
            parts.append((kind, box))
            number = round(value) if isinstance(value, (int, float)) else 0
            empty = empty or (number == 0 and kind in {"day", "month", "year"})
            digits = f"{number:0{4 if kind == 'year' else 2}}"
            text += str(value or "") if kind == "half" else digits
        if not parts:
            return (), None
        if "day" not in dict(parts) and not re.search("[1-9]", text):
            # Midnight and nothing look the same in the parts.
            empty = " 00:00:" not in str(when)
        return tuple(parts), "" if empty else text.strip()

    def selection(self, window: Window) -> tuple[str, str] | None:
        """The text of the field with the caret and the part of it that is marked."""
        try:
            application = self._services.AXUIElementCreateApplication(window.pid)
            field = self._attribute(application, "AXFocusedUIElement")
            value = self._attribute(field, "AXValue") if field is not None else None
            marked = self._attribute(field, "AXSelectedText") if value else None
        except Exception:
            return None
        return (value, marked) if isinstance(value, str) and isinstance(marked, str) else None

    def _menus(self, window: Window) -> list[tuple[int, int, int, int]]:
        """Where the program of this window has a menu open now."""
        menus = getattr(self._windows, "menus", None)
        return [menu.box for menu in menus(window)] if callable(menus) else []

    def _root(self, window: Window) -> Any:
        application = self._services.AXUIElementCreateApplication(window.pid)
        self._open_up(window.pid, application)
        for element in self._attribute(application, "AXWindows") or []:
            if _window_id(element) == window.id:
                return element
        return self._attribute(application, "AXFocusedWindow")

    def _open_up(self, pid: int, application: Any) -> None:
        """Ask a program made with Electron for its controls, which it hides otherwise.

        Only for programs the person named, and once for each run of them: it changes the program,
        which may then act as if a screen reader were there. It lasts until that program closes.
        """
        if not self._electron_apps or pid in self._opened_up:
            return
        try:
            if _bundle_id(pid) in self._electron_apps:
                self._services.AXUIElementSetAttributeValue(
                    application, "AXManualAccessibility", True
                )
        except Exception:
            return
        self._opened_up.add(pid)

    def _attribute(self, element: Any, name: str) -> Any:
        error, value = self._services.AXUIElementCopyAttributeValue(element, name, None)
        return value if error == 0 else None

    def _walk(
        self,
        window: Any,
        budget: TraversalBudget,
        area: tuple[int, int, int, int],
        menus: list[tuple[int, int, int, int]],
    ) -> tuple[list[Element], str]:
        elements: list[Element] = []
        stack = deque([(window, area)])
        # The rows of files come before the buttons, and alone they use up the budget.
        across = self._attribute(window, "AXIdentifier") in _FILE_PANELS
        partial = False
        while stack:
            node, area = stack.popleft() if across else stack.pop()
            if not budget.visit():
                break
            try:
                box = self._box(node)
            except Exception:
                box = None
                partial = True
            inside = clip(box, area) if box is not None else area
            children = self._attribute(node, "AXChildren") or []
            child_areas = self._child_areas(children, inside)
            if menus:
                # Safari puts an open list after the whole page, where the budget has run out.
                opened = [self._attribute(child, "AXRole") == "AXMenu" for child in children]
                order = sorted(range(len(children)), key=lambda index: not opened[index])
                children = [children[index] for index in order]
                child_areas = [
                    self._menu_area(children[place], menus, child_areas[index])
                    if opened[index]
                    else child_areas[index]
                    for place, index in enumerate(order)
                ]
                if self._attribute(node, "AXRole") == "AXMenu":
                    budget.max_nodes += min(len(children), _MENU_ENTRIES)
            below = list(zip(children, child_areas, strict=True))
            stack.extend(below if across else reversed(below))
            try:
                element = self._element(node, len(elements), box, area)
            except Exception:
                partial = True
                continue
            if element is not None:
                elements.append(element)
        note = budget.note or ("some accessibility nodes could not be read" if partial else "")
        return elements, note

    def _menu_area(
        self,
        menu: Any,
        menus: list[tuple[int, int, int, int]],
        area: tuple[int, int, int, int],
    ) -> tuple[int, int, int, int]:
        """The part of a menu that is on the screen. It can reach out of its window."""
        box = self._box(menu)
        if box is None:
            return area
        return next((one for one in menus if min(clip(box, one)[2:]) > 0), area)

    def _child_areas(
        self,
        children: list[Any],
        area: tuple[int, int, int, int],
    ) -> list[tuple[int, int, int, int]]:
        """Use a vertical scrollbar to find the viewport of its aligned sibling content."""
        boxes = []
        for child in children:
            try:
                boxes.append(self._box(child))
            except Exception:
                boxes.append(None)
        areas = [area] * len(children)
        for bar_index, (child, bar) in enumerate(zip(children, boxes, strict=True)):
            if (
                self._attribute(child, "AXRole") != "AXScrollBar"
                or bar is None
                or bar[3] <= bar[2]
            ):
                continue
            anchors = [
                box
                for index, box in enumerate(boxes)
                if index != bar_index
                and box is not None
                and box[0] + box[2] <= bar[0]
                and box[1] < bar[1] + bar[3]
                and bar[1] < box[1] + box[3]
            ]
            if not anchors:
                continue
            left = min(box[0] for box in anchors)
            right = max(box[0] + box[2] for box in anchors)
            viewport = clip(area, (area[0], bar[1], bar[0] + bar[2] - area[0], bar[3]))
            for index, box in enumerate(boxes):
                if (
                    box is not None
                    and box[0] < right
                    and left < box[0] + box[2]
                    and box[0] + box[2] <= bar[0]
                ):
                    areas[index] = viewport
        return areas

    def _box(self, node: Any) -> tuple[int, int, int, int] | None:
        position = self._value_ref(self._attribute(node, "AXPosition"), "kAXValueTypeCGPoint")
        size = self._value_ref(self._attribute(node, "AXSize"), "kAXValueTypeCGSize")
        return None if position is None or size is None else map_box((*position, *size))

    def _element(
        self,
        node: Any,
        element_id: int,
        box: tuple[int, int, int, int] | None,
        area: tuple[int, int, int, int],
    ) -> Element | None:
        subrole = self._attribute(node, "AXSubrole")
        role = normalize_role(
            self._attribute(node, "AXRole"),
            AX_ROLES,
            subrole,
        )
        enabled = bool(self._attribute(node, "AXEnabled"))
        native = self._attribute(node, "AXRole")
        file = self._attribute(node, "AXFilename") if native in {"AXImage", "AXTextField"} else None
        if file and not self._attribute(node, "AXFocused"):
            # A file in Finder, as an icon or in a list. Its name is a field only while it changes.
            role = "listitem"
        if self._text and role == "textbox" and self._attribute(node, "AXEnabled") is None:
            # The body of a note does not say whether it is enabled. A locked one is read-only.
            enabled = self._writable(node)
        if (role == "tab" or native == "AXRow") and self._attribute(node, "AXEnabled") is None:
            # Safari says nothing about its tabs, nor Finder about its rows. All can be chosen.
            enabled = True
        focused = bool(self._attribute(node, "AXFocused"))
        if box is None:
            return None
        visible = self._attribute(node, "AXVisible")
        shown = not bool(self._attribute(node, "AXHidden"))
        shown = shown and (visible is None or bool(visible))
        seen = clip(box, area)
        shown = shown and seen[2] >= min(4, box[2]) and seen[3] >= min(4, box[3])
        if not keep_element(
            role,
            box,
            enabled=True,
            focused=focused,
        ):
            return None
        name = clean_name(file) if file and role == "listitem" else self._name(node)
        raw_value = self._attribute(node, "AXValue")
        parts: tuple[tuple[str, tuple[int, int, int, int]], ...] = ()
        if self._attribute(node, "AXRole") == "AXDateTimeArea":
            parts, raw_value = self._date_parts(node, raw_value)
        value = str(raw_value) if role in _VALUE_ROLES and raw_value is not None else None
        if self._text and role == "textbox" and value is None and (
            self._attribute(node, "AXNumberOfCharacters") == 0
        ):
            value = ""  # An empty note gives no value at all.
        checked = self._checked(raw_value) if role in _CHECKED_ROLES else None
        selected = self._selected(node, role, raw_value)
        closes_window = role == "button" and clean_name(subrole) == "AXCloseButton"
        # Every button gets a handle: one that another window covers is out of reach for the mouse.
        direct = (role == "button" and enabled and not closes_window) or (
            self._text and role == "textbox" and clean_name(subrole) != "AXSecureTextField"
        )
        return Element(
            id=element_id,
            role=role,
            name=name,
            value=value,
            box=box,
            enabled=enabled,
            focused=focused,
            checked=checked,
            selected=selected,
            visible=shown,
            closes_window=closes_window,
            ref=self._handle(node) if direct else "",
            hidden_ref="" if shown else self._hide(node),
            parts=parts,
        )

    def _name(self, node: Any) -> str:
        title = clean_name(self._attribute(node, "AXTitle"))
        title_element = self._attribute(node, "AXTitleUIElement")
        label = ""
        if title_element is not None:
            label = clean_name(
                self._attribute(title_element, "AXValue")
                or self._attribute(title_element, "AXTitle")
            )
        for value in (
            title,
            label,
            clean_name(self._attribute(node, "AXDescription")),
            clean_name(self._attribute(node, "AXHelp")),
            clean_name(self._attribute(node, "AXPlaceholderValue")),
        ):
            if value:
                return value
        subrole = clean_name(self._attribute(node, "AXSubrole"))
        words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", subrole.removeprefix("AX"))
        return words.lower()

    def _value_ref(self, value: Any, value_type: str) -> tuple[float, float] | None:
        if value is None:
            return None
        if not isinstance(value, tuple | list):
            result = self._services.AXValueGetValue(
                value, getattr(self._services, value_type), None
            )
            if not isinstance(result, tuple) or len(result) != 2 or not result[0]:
                return None
            value = result[1]
        first = getattr(value, "x", None)
        if first is not None:
            return float(first), float(value.y)
        first = getattr(value, "width", None)
        if first is not None:
            return float(first), float(value.height)
        return float(value[0]), float(value[1])

    def _selected(self, node: Any, role: str, raw_value: Any) -> bool | None:
        if role not in _SELECTED_ROLES:
            return None
        raw_selected = self._attribute(node, "AXSelected")
        if raw_selected is not None:
            return self._checked(raw_selected)
        if role == "tab" and isinstance(raw_value, int) and raw_value in {0, 1}:
            return bool(raw_value)
        return None

    @staticmethod
    def _checked(value: Any) -> bool | None:
        if value is None or value == 2:
            return None
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"0", "false", "off", "no"}:
                return False
            if normalized in {"1", "true", "on", "yes"}:
                return True
            return None
        return bool(value)
