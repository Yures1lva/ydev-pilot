"""Which key types which character on the Mac, read in a way that cannot end the process.

macOS answers this on the main thread only. Asked from any other thread, it stops the whole program
at once. So the main thread reads the layout when its event loop runs, and where there is none, a
small helper process does.
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from concurrent.futures import Future
from concurrent.futures import TimeoutError as TooLate

import Quartz
from AppKit import NSEvent

_PATIENCE = 2.0


def read_characters(flags: int = 0) -> list[str]:
    """What the keys 0 to 50 type with these modifier flags. Main thread only."""
    typed = []
    for code in range(51):
        event = Quartz.CGEventCreateKeyboardEvent(None, code, True)
        Quartz.CGEventSetFlags(event, flags)
        typed.append(str(NSEvent.eventWithCGEvent_(event).characters() or ""))
    return typed


def characters(*flags: int) -> list[list[str]]:
    """The same from any thread, one list for each of the flags."""
    if threading.current_thread() is threading.main_thread():
        return [read_characters(one) for one in flags]
    if Quartz.CFRunLoopCopyCurrentMode(Quartz.CFRunLoopGetMain()) is not None:
        from PyObjCTools import AppHelper

        done: Future[list[list[str]]] = Future()

        def read() -> None:
            if done.set_running_or_notify_cancel():
                try:
                    done.set_result([read_characters(one) for one in flags])
                except Exception as error:
                    done.set_exception(error)

        AppHelper.callAfter(read)
        try:
            return done.result(_PATIENCE)
        except TooLate:
            done.cancel()
    answer = subprocess.run(
        [sys.executable, "-m", __name__, *map(str, flags)],
        capture_output=True, text=True, timeout=15, check=True,
    )  # fmt: skip
    found: list[list[str]] = json.loads(answer.stdout)
    return found


if __name__ == "__main__":
    print(json.dumps([read_characters(int(one)) for one in sys.argv[1:]]))
