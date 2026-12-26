"""Full-duplex desktop sessions and their public event contract."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ydev_pilot.session.duplex import DuplexSession
    from ydev_pilot.session.events import Event, EventBus

__all__ = ["DuplexSession", "Event", "EventBus"]


def __getattr__(name: str) -> Any:
    if name == "DuplexSession":
        from ydev_pilot.session.duplex import DuplexSession

        return DuplexSession
    if name in {"Event", "EventBus"}:
        from ydev_pilot.session.events import Event, EventBus

        return Event if name == "Event" else EventBus
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
