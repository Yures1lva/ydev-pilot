"""The place of Ydev Pilot in the Dock of macOS.

The icon in Applications starts Python, and the Dock shows a program by the name of its file, which
is python3.13. So Python runs from a small bundle of its own with the right name and icon. The icon
in Applications stays the parent, and with it the permissions, which macOS gives in its name.
"""

from __future__ import annotations

import hashlib
import logging
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir

from ydev_pilot import __version__, mac_app

log = logging.getLogger(__name__)
BUNDLE = f"{mac_app.BUNDLE}.dock"
_INSIDE = "YDEV_PILOT_IN_DOCK"
#: With this, Python in the bundle finds the environment of the project.
_LAUNCHER = "__PYVENV_LAUNCHER__"


def _folder() -> Path:
    return Path(user_data_dir("ydev-pilot")) / "dock"


def _program() -> Path:
    return _folder() / f"{mac_app.NAME}.app" / "Contents" / "MacOS" / mac_app.NAME


def _plist() -> dict[str, Any]:
    why = "O Ydev Pilot usa isto para ouvir seus pedidos. O som não sai do seu Mac."
    return {
        "CFBundleIdentifier": BUNDLE,
        "CFBundleName": mac_app.NAME,
        "CFBundleDisplayName": mac_app.NAME,
        "CFBundleExecutable": mac_app.NAME,
        "CFBundleIconFile": "icon",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": __version__,
        "LSMinimumSystemVersion": "13.0",
        "NSHighResolutionCapable": True,
        "NSMicrophoneUsageDescription": why,
    }


def build(icon: Path) -> Path:
    """The program in the bundle. It is made again only after a change of Python or the icon."""
    python = Path(sys.executable).resolve()
    file = python.stat()
    parts = (str(python), str(file.st_size), str(file.st_mtime_ns), sys.prefix, repr(_plist()))
    version = hashlib.sha256("\n".join(parts).encode() + icon.read_bytes()).hexdigest()
    program, stamp = _program(), _folder() / "version"
    if program.exists() and stamp.exists() and stamp.read_text() == version:
        return program
    _folder().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=_folder()) as scratch:
        fresh = Path(scratch) / f"{mac_app.NAME}.app"
        inside, resources = fresh / "Contents" / "MacOS", fresh / "Contents" / "Resources"
        inside.mkdir(parents=True)
        resources.mkdir()
        shutil.copy(python, inside / mac_app.NAME)
        shutil.copy(icon, resources / "icon.icns")
        with (fresh / "Contents" / "Info.plist").open("wb") as handle:
            plistlib.dump(_plist(), handle)
        _run(["/usr/bin/codesign", "--force", "--sign", "-", str(fresh)])
        # Try it before anything depends on it.
        found = _run(
            [str(inside / mac_app.NAME), "-c", "import sys, ydev_pilot; print(sys.prefix)"],
            env=_environment(),
        )
        if found.strip() != sys.prefix:
            raise OSError(f"Python in the bundle uses another environment: {found.strip()}")
        app = _folder() / f"{mac_app.NAME}.app"
        shutil.rmtree(app, ignore_errors=True)
        fresh.rename(app)
    stamp.write_text(version)
    return program


def _environment() -> dict[str, str]:
    return {**os.environ, _LAUNCHER: sys.executable, _INSIDE: "1"}


def _run(command: list[str], env: dict[str, str] | None = None) -> str:
    done = subprocess.run(command, capture_output=True, text=True, timeout=30, env=env)
    if done.returncode:
        raise OSError(f"{Path(command[0]).name} failed: {done.stderr[-400:]}")
    return done.stdout


def move_in() -> None:
    """Go on as the program in the bundle, when the icon in Applications started this one.

    The process stays the same one, so its parent still ends together with it. When anything goes
    wrong, Ydev Pilot starts as before, and only the Dock has the other name.
    """
    if os.environ.pop(_INSIDE, None):
        os.environ.pop(_LAUNCHER, None)  # not for the programs that this one starts
        return
    started_by = os.environ.get("__CFBundleIdentifier")  # noqa: SIM112
    app = mac_app.installed() if started_by == mac_app.BUNDLE else None
    if app is None:
        return
    try:
        program = build(app / "Contents" / "Resources" / "icon.icns")
        os.execve(program, [str(program), *sys.orig_argv[1:]], _environment())
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("the Dock shows Python instead of Ydev Pilot", exc_info=error)


def on_click(show: Callable[[], None]) -> Any:
    """Call this when the person clicks the icon in the Dock. Keep what it returns."""
    if sys.platform != "darwin":
        return None
    import objc
    from Foundation import NSAppleEventManager, NSObject

    global _Click
    if _Click is None:

        class YdevPilotDockClick(NSObject):  # type: ignore[misc]
            show: Callable[[], None]

            @objc.typedSelector(b"v@:@@")  # type: ignore[untyped-decorator]
            def clicked_reply_(self, _event: Any, _reply: Any) -> None:
                self.show()

        _Click = YdevPilotDockClick
    click = _Click.alloc().init()
    click.show = show
    codes = (int.from_bytes(name, "big") for name in (b"aevt", b"rapp"))
    NSAppleEventManager.sharedAppleEventManager().setEventHandler_andSelector_forEventClass_andEventID_(
        click, b"clicked:reply:", *codes
    )
    return click


_Click: Any = None
