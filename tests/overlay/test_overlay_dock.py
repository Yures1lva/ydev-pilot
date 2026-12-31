"""Python runs from a bundle, so that the Dock of macOS shows Ydev Pilot."""

import os
import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from ydev_pilot import mac_app
from ydev_pilot.overlay import dock

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="only macOS has this Dock")


@pytest.fixture
def started(tmp_path: Path, monkeypatch) -> list[tuple]:
    """Started by the icon in Applications, with a folder of its own and without a real exec."""
    app = tmp_path / "Ydev Pilot.app"
    (app / "Contents" / "Resources").mkdir(parents=True)
    (app / "Contents" / "Resources" / "icon.icns").write_bytes(b"icns")
    monkeypatch.setattr(dock, "_folder", lambda: tmp_path / "dock")
    monkeypatch.setattr(mac_app, "installed", lambda: app)
    monkeypatch.setenv("__CFBundleIdentifier", mac_app.BUNDLE)
    monkeypatch.delenv(dock._INSIDE, raising=False)
    monkeypatch.setattr(sys, "orig_argv", ["python", "-m", "ydev_pilot", "up"])
    calls: list[tuple] = []
    monkeypatch.setattr(dock.os, "execve", lambda *call: calls.append(call))
    return calls


def test_it_goes_on_in_the_bundle_with_the_same_python(started) -> None:
    dock.move_in()
    [(program, arguments, environment)] = started
    assert arguments == [str(program), "-m", "ydev_pilot", "up"]
    assert program.name == "Ydev Pilot"
    contents = program.parent.parent
    facts = plistlib.loads((contents / "Info.plist").read_bytes())
    assert facts["CFBundleName"] == "Ydev Pilot" and "LSUIElement" not in facts
    assert facts["CFBundleIdentifier"] != mac_app.BUNDLE
    assert (contents / "Resources" / "icon.icns").read_bytes() == b"icns"
    said = subprocess.run(
        [str(program), "-c", "import sys; print(sys.prefix)"],
        env=environment, capture_output=True, text=True,
    )  # fmt: skip
    assert said.stdout.strip() == sys.prefix


def test_the_bundle_is_made_once(started, monkeypatch) -> None:
    dock.move_in()
    monkeypatch.setattr(dock, "_run", lambda *_a, **_k: pytest.fail("made again"))
    dock.move_in()
    assert len(started) == 2


def test_inside_it_stays_and_cleans_up(started, monkeypatch) -> None:
    monkeypatch.setenv(dock._INSIDE, "1")
    monkeypatch.setenv(dock._LAUNCHER, "x")
    dock.move_in()
    assert started == []
    assert dock._INSIDE not in os.environ and dock._LAUNCHER not in os.environ


def test_started_another_way_it_stays_as_it_is(started, monkeypatch) -> None:
    monkeypatch.setenv("__CFBundleIdentifier", "com.apple.Terminal")
    dock.move_in()
    assert started == []


@pytest.mark.parametrize("answer", ["/another/environment", OSError("no codesign")])
def test_a_bundle_that_does_not_work_is_not_used(started, monkeypatch, tmp_path, answer) -> None:
    def run(*_args, **_options) -> str:
        if isinstance(answer, OSError):
            raise answer
        return answer

    monkeypatch.setattr(dock, "_run", run)
    dock.move_in()
    assert started == [] and not dock._program().exists()
    assert not (tmp_path / "dock" / "version").exists()


def test_a_click_in_the_dock_opens_the_bar(monkeypatch) -> None:
    import Foundation

    registered: list[tuple] = []

    class Manager:
        def setEventHandler_andSelector_forEventClass_andEventID_(self, *call) -> None:  # noqa: N802
            registered.append(call)

    class Shared:
        @staticmethod
        def sharedAppleEventManager() -> Manager:  # noqa: N802
            return Manager()

    monkeypatch.setattr(Foundation, "NSAppleEventManager", Shared)
    shown: list[bool] = []
    click = dock.on_click(lambda: shown.append(True))
    assert registered == [(click, b"clicked:reply:", 0x61657674, 0x72617070)]
    click.clicked_reply_(None, None)
    assert shown == [True]
