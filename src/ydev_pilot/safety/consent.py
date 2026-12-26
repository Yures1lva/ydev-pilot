"""The last lock before the computer: with approve_all, nothing goes out without a yes.

The executor asks. This lock does not trust it: every way to act on the computer passes here, and
one that comes without a yes is refused instead of sent. So an action that somebody forgets to ask
about, now or in a later change, fails loudly and does nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from ydev_pilot.agent.result import CommandFailed
from ydev_pilot.perception.windows import Window, WindowSource

_INPUT = frozenset(
    {"move", "click", "double_click", "right_click", "drag", "type_text", "press_keys", "scroll"}
)
_DIRECT = frozenset({"invoke", "set_text", "set_value"})


class Consent:
    """Holds whether the person said yes to the command that runs now.

    A yes ends with its command. It lives in the context of the thread that asked, so another
    thread never acts on it.
    """

    def __init__(self, required: Callable[[], bool] = lambda: False) -> None:
        self._required = required
        self._granted: ContextVar[bool] = ContextVar("consent_granted", default=False)

    @property
    def required(self) -> bool:
        return self._required()

    @property
    def missing(self) -> bool:
        return self.required and not self._granted.get()

    def grant(self) -> None:
        self._granted.set(True)

    def revoke(self) -> None:
        self._granted.set(False)

    @contextmanager
    def command(self) -> Iterator[None]:
        """Whatever is allowed inside the block ends with it."""
        token = self._granted.set(False)
        try:
            yield
        finally:
            self._granted.reset(token)

    def check(self, what: str) -> None:
        if self.missing:
            raise CommandFailed(
                f"Blocked before it was sent: {what} came without your yes.",
                "needs_user",
                "With approve_all on, every action needs a yes first.",
            )


class _Guarded:
    """Passes everything on, and checks the consent before each name in guarded."""

    def __init__(self, source: Any, consent: Consent, guarded: frozenset[str]) -> None:
        self.ungated = source
        self._consent = consent
        self._guarded = guarded

    def __getattr__(self, name: str) -> Any:
        found = getattr(self.ungated, name)
        if name not in self._guarded or not callable(found):
            return found

        def checked(*args: Any, **kwargs: Any) -> Any:
            self._consent.check(name)
            return found(*args, **kwargs)

        return checked


def guard_actuator(actuator: Any, consent: Consent) -> Any:
    return _Guarded(actuator, consent, _INPUT)


def guard_elements(elements: Any, consent: Consent) -> Any:
    return _Guarded(elements, consent, _DIRECT)


class GuardedWindows:
    """A window source that asks before it raises a window, and never closes one without a yes."""

    def __init__(
        self, source: WindowSource, consent: Consent, ask: Callable[[str], bool]
    ) -> None:
        self.source = source
        self._consent = consent
        self._ask = ask

    def __getattr__(self, name: str) -> Any:
        return getattr(self.source, name)

    @property
    def asks(self) -> bool:
        """Whether raising a window would bring up a question now."""
        return self._consent.missing

    def windows(self) -> list[Window]:
        return self.source.windows()

    def target(self) -> Window | None:
        return self.source.target()

    def activate(self, window: Window) -> bool:
        if self._consent.missing:
            name = window.title or window.app or "the window"
            if not self._ask(f"Bring {name} to the front?"):
                raise CommandFailed("You said no, so nothing was done.", "declined")
        return self.source.activate(window)

    def close(self, window: Window) -> bool:
        self._consent.check("closing a window")
        return self.source.close(window)

    def minimize(self, window: Window) -> bool:
        self._consent.check("minimizing a window")
        return self.source.minimize(window)
