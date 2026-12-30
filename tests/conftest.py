import os
import socket
from collections.abc import Iterator
from functools import partial
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import mss
import pytest

collect_ignore = []

if find_spec("sherpa_onnx") is None or find_spec("sounddevice") is None:
    collect_ignore.append("voice")

if find_spec("PySide6") is None:
    collect_ignore.append("overlay")


@pytest.fixture(autouse=True, scope="session")
def _run_log_outside_the_home_folder(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Every task writes a log of its run. A test must not overwrite the one of the user."""
    path = tmp_path_factory.mktemp("log") / "last-run.log"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("ydev_pilot.report.log_path", lambda: path)
        yield


_USER_FOLDERS = (
    ("ydev_pilot.api", "user_data_dir", "data", str),
    ("ydev_pilot.config", "user_config_dir", "config", str),
    ("ydev_pilot.diagnostics", "user_data_dir", "data", str),
    ("ydev_pilot.history", "user_data_dir", "data", str),
    ("ydev_pilot.hotkeys", "user_data_dir", "data", str),
    ("ydev_pilot.report", "user_data_dir", "data", str),
    ("ydev_pilot.safety.question", "user_runtime_dir", "runtime", str),
    ("ydev_pilot.session.instance", "user_state_path", "state", Path),
    ("ydev_pilot.voice.models", "user_cache_dir", "cache", str),
)


@pytest.fixture(autouse=True)
def _user_folders_of_the_test(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every folder Ydev Pilot keeps for the user lies in the folder of the test, on every system.

    The environment does not reach platformdirs on Windows, so this replaces the functions that
    Ydev Pilot imported from it, each with the kind of result it gives. A test that sets its own
    path replaces one of them once more.
    """
    home = tmp_path / "home"

    def folder(
        kind: str, result: type[str] | type[Path], appname: str, *_: object, **__: object
    ) -> str | Path:
        return result(home / kind / appname)

    for module, name, kind, result in _USER_FOLDERS:
        monkeypatch.setattr(f"{module}.{name}", partial(folder, kind, result))


_REAL_DESKTOP_NOTE = (
    "This test reached the real desktop of this machine. Give it a fake screen and a fake "
    "window source instead. The desktop tests opt in with YDEV_PILOT_DESKTOP=1, and the "
    "integration job runs tests/integration against a real X server."
)


class _BlockedWindows:
    """Stands in for the platform window source. Using it fails with the reason."""

    def _blocked(self, *_: object, **__: object) -> None:
        raise RuntimeError(_REAL_DESKTOP_NOTE)

    windows = _blocked
    target = _blocked
    activate = _blocked
    close = _blocked
    minimize = _blocked


def _blocked_screen(*_: object, **__: object) -> None:
    raise RuntimeError(_REAL_DESKTOP_NOTE)


def _blocked_input(*_: object, **__: object) -> None:
    # Not a RuntimeError: a task reports those as a failed step, and the test would still pass.
    pytest.fail(f"The real mouse or keyboard. {_REAL_DESKTOP_NOTE}")


@pytest.fixture(autouse=True)
def _no_real_desktop(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that reaches the real windows, screen capture, mouse or keyboard fails at once.

    Only the desktop tests may do that, and they are selected instead: with YDEV_PILOT_DESKTOP=1,
    or under tests/integration where the x11 job runs them against a real X server.
    """
    if os.environ.get("YDEV_PILOT_DESKTOP") == "1" or "integration" in request.node.path.parts:
        return
    monkeypatch.setattr("ydev_pilot.perception.windows._platform_windows", _BlockedWindows)
    monkeypatch.setattr(mss, "mss", _blocked_screen)
    monkeypatch.setattr(mss, "MSS", _blocked_screen)
    monkeypatch.setattr("ydev_pilot.actions.input.make_backend", _blocked_input)


@pytest.fixture(autouse=True)
def _no_real_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No test reads the API keys of the user, or writes one into their keychain."""
    monkeypatch.setattr("ydev_pilot.keychain._SECURITY", str(tmp_path / "no-security"))
    monkeypatch.setattr("ydev_pilot.keychain._known", {})


def _is_here(host: object) -> bool:
    name = host.decode() if isinstance(host, bytes) else str(host or "localhost")
    return name in {"localhost", "::1", "0.0.0.0", "::"} or name.startswith("127.")


@pytest.fixture(autouse=True)
def _no_internet(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A test that tries to reach another computer gets no connection, and then it fails.

    The code under test may swallow the refusal, also in a thread, so the end of the test tells.
    """
    tried: list[str] = []
    look_up, connect = socket.getaddrinfo, socket.socket.connect

    def refuse(host: object) -> None:
        if not _is_here(host):
            tried.append(str(host))
            raise ConnectionRefusedError(f"A test may not reach {host}.")

    def guarded_look_up(host: Any, *args: Any, **options: Any) -> Any:
        refuse(host)
        return look_up(host, *args, **options)

    def guarded_connect(self: socket.socket, address: Any) -> Any:
        if self.family in {socket.AF_INET, socket.AF_INET6}:
            refuse(address[0])
        return connect(self, address)

    monkeypatch.setattr(socket, "getaddrinfo", guarded_look_up)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    yield
    if tried:
        pytest.fail(f"The test tried to reach the internet: {sorted(set(tried))}")
