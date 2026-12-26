from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ydev_pilot.safety.killswitch import KillSwitch, PausedError, StoppedError
    from ydev_pilot.safety.policy import PolicyDecision, SafetyPolicy
    from ydev_pilot.safety.takeover import TakeoverWatcher

__all__ = [
    "KillSwitch",
    "PausedError",
    "PolicyDecision",
    "SafetyPolicy",
    "StoppedError",
    "TakeoverWatcher",
]

_EXPORTS: dict[str, tuple[str, str]] = {
    "KillSwitch": ("ydev_pilot.safety.killswitch", "KillSwitch"),
    "PausedError": ("ydev_pilot.safety.killswitch", "PausedError"),
    "StoppedError": ("ydev_pilot.safety.killswitch", "StoppedError"),
    "PolicyDecision": ("ydev_pilot.safety.policy", "PolicyDecision"),
    "SafetyPolicy": ("ydev_pilot.safety.policy", "SafetyPolicy"),
    "TakeoverWatcher": ("ydev_pilot.safety.takeover", "TakeoverWatcher"),
}


def __getattr__(name: str) -> Any:
    target = _EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    module_name, attr_name = target
    return getattr(importlib.import_module(module_name), attr_name)


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
