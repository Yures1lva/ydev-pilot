"""Foreground-window accessibility sources."""

from __future__ import annotations

import sys
from collections.abc import Iterable

from ydev_pilot.a11y.base import NullSource
from ydev_pilot.a11y.types import Element, ElementSource, Snapshot

__all__ = ["Element", "ElementSource", "NullSource", "Snapshot", "make_source"]


def make_source(
    mouse_free_apps: Iterable[str] = (), electron_apps: Iterable[str] = ()
) -> ElementSource:
    """Create the platform source. Never raises: without one, the snapshot note says why.

    mouse_free_apps names more programs of the Mac whose buttons are pressed without the mouse.
    electron_apps names those that are asked to show their controls.
    """
    try:
        if sys.platform == "win32":
            from ydev_pilot.a11y.uia import UiaSource

            return UiaSource()
        if sys.platform == "darwin":
            from ydev_pilot.a11y.ax import AxSource

            if not (mouse_free_apps or electron_apps):
                return AxSource()
            return AxSource(
                mouse_free_apps=tuple(mouse_free_apps), electron_apps=tuple(electron_apps)
            )
        if sys.platform.startswith("linux"):
            from ydev_pilot.a11y.atspi import AtspiSource

            return AtspiSource()
    except Exception as exc:
        return NullSource(f"Accessibility backend is unavailable: {exc}")
    return NullSource(f"No accessibility backend is available for {sys.platform}")
