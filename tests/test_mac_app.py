"""The icon in Applications starts the Ydev Pilot of this project and nothing else."""

import plistlib
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from ydev_pilot import mac_app, mcp_bridge

needs_mac = pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("swiftc") is None, reason="needs a Mac with Xcode"
)


def write_plist(app: Path, bundle: str) -> None:
    (app / "Contents").mkdir(parents=True)
    with (app / "Contents" / "Info.plist").open("wb") as handle:
        plistlib.dump({"CFBundleIdentifier": bundle}, handle)


@pytest.fixture
def python(tmp_path: Path) -> Path:
    """A pretend Python that notes how it was started."""
    program = tmp_path / "python"
    program.write_text(f'#!/bin/sh\necho "$@ $LANG" >> "{tmp_path}/started"\nsleep 0.2\n')
    program.chmod(0o700)
    return program


@needs_mac
def test_it_starts_the_program_and_ends_with_it(tmp_path: Path, python: Path) -> None:
    app = mac_app.build(tmp_path / "Programas", python)
    subprocess.run(["/usr/bin/codesign", "--verify", "--strict", str(app)], check=True)
    assert (app / "Contents" / "Resources" / "icon.icns").stat().st_size > 10_000
    home = tmp_path / "home"
    (home / "Library" / "Logs").mkdir(parents=True)
    done = subprocess.run(
        [str(app / "Contents" / "MacOS" / "ydev-pilot")],
        env={"CFFIXED_USER_HOME": str(home), "HOME": str(home)}, timeout=20,
    )  # fmt: skip
    assert done.returncode == 0
    said = (tmp_path / "started").read_text()
    assert said.startswith("-m ydev_pilot up ") and said.strip().endswith(".UTF-8")


@needs_mac
def test_closing_the_icon_closes_the_program(tmp_path: Path, python: Path) -> None:
    python.write_text(
        f'#!/bin/sh\ntrap "echo ended >> \'{tmp_path}/ended\'; exit 0" TERM\n'
        f'echo x > "{tmp_path}/started"\nwhile true; do sleep 0.05; done\n'
    )
    app = mac_app.build(tmp_path / "Programas", python)
    home = tmp_path / "home"
    (home / "Library" / "Logs").mkdir(parents=True)
    program = subprocess.Popen(
        [str(app / "Contents" / "MacOS" / "ydev-pilot")],
        env={"CFFIXED_USER_HOME": str(home), "HOME": str(home)},
    )
    try:
        end = time.time() + 15
        while not (tmp_path / "started").exists() and time.time() < end:
            time.sleep(0.05)
        time.sleep(0.3)
        from AppKit import NSRunningApplication

        NSRunningApplication.runningApplicationWithProcessIdentifier_(program.pid).terminate()
        assert program.wait(10) == 0
        assert (tmp_path / "ended").exists()
    finally:
        program.kill()


@needs_mac
def test_another_program_of_that_name_is_left_alone(tmp_path: Path) -> None:
    write_plist(tmp_path / "Ydev Pilot.app", "com.example.other")
    with pytest.raises(mac_app.AppError, match="left alone"):
        mac_app.build(tmp_path)


def test_claude_opens_the_icon_when_there_is_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(mac_app, "_FOLDERS", (tmp_path / "Applications",))
    monkeypatch.setattr(mcp_bridge, "user_data_dir", lambda name: str(tmp_path / "data"))
    ran: list[list[str]] = []
    monkeypatch.setattr(mcp_bridge.subprocess, "run", lambda command, **_: ran.append(command))

    mcp_bridge.open_program()
    assert ran[-1][:3] == ["/usr/bin/open", "-a", "Terminal"]
    app = tmp_path / "Applications" / "Ydev Pilot.app"
    write_plist(app, "com.example.other")
    mcp_bridge.open_program()
    assert ran[-1][:3] == ["/usr/bin/open", "-a", "Terminal"]
    shutil.rmtree(app)
    write_plist(app, mac_app.BUNDLE)
    mcp_bridge.open_program()
    assert ran[-1] == ["/usr/bin/open", "-a", str(app)]
