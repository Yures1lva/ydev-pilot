"""One Ydev Pilot per user, and a way to reach it from a second start or from the command line."""

from __future__ import annotations

import json
import os
import secrets
import select
import socket
import sys
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import IO, Any

from platformdirs import user_state_path

_COMMANDS = frozenset({"show", "stop"})
_MAX_MESSAGE_BYTES = 256 * 1024
_CALLS = 4
"""How many calls of other assistants may wait at once."""
_PATIENCE = 3.0
"""Seconds to wait for a running instance that is just starting, busy or ending."""


def instance_directory() -> Path:
    """Return the private per-user directory used for instance coordination."""
    return user_state_path("ydev-pilot", "Ydev") / "run"


@dataclass(frozen=True, slots=True)
class _InstanceState:
    """How to reach the running instance."""

    pid: int
    port: int
    token: str

    @classmethod
    def read(cls, directory: Path) -> _InstanceState | None:
        try:
            raw = json.loads((directory / "instance.json").read_text(encoding="utf-8"))
            return cls(pid=int(raw["pid"]), port=int(raw["port"]), token=str(raw["token"]))
        except (OSError, KeyError, TypeError, ValueError):
            return None

    def write(self, directory: Path) -> None:
        path = directory / "instance.json"
        path.unlink(missing_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(asdict(self), handle)


class InstanceControl:
    """Own or notify the one Ydev Pilot process allowed for the current user.

    The owner holds a lock on a file. The operating system releases it when the process ends, also
    after a crash, so nothing that an earlier run left behind can block a start.
    """

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or instance_directory()
        self._lock: IO[bytes] | None = None
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._token = ""
        self._on_show: Callable[[], None] = lambda: None
        self._on_stop: Callable[[], None] = lambda: None
        self._calls = threading.BoundedSemaphore(_CALLS)

    def start(self, *, on_show: Callable[[], None], on_stop: Callable[[], None]) -> bool:
        """Become the one instance, or ask the running one to show itself and return False."""
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with suppress(OSError):
            self.directory.chmod(0o700)
        lock = (self.directory / "instance.lock").open("ab")
        deadline = time.monotonic() + _PATIENCE
        while not _take(lock):
            if notify_instance("show", directory=self.directory):
                lock.close()
                return False
            if time.monotonic() > deadline:
                lock.close()
                state = _InstanceState.read(self.directory)
                process = f" (process {state.pid})" if state else ""
                raise OSError(
                    f"Ydev Pilot is already running{process} but does not answer. End that "
                    "process, "
                    "then start Ydev Pilot again."
                )
            time.sleep(0.1)

        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.bind(("127.0.0.1", 0))
        server.listen(4)
        server.settimeout(0.2)
        self._lock = lock
        self._server = server
        self._token = secrets.token_urlsafe(32)
        self._on_show = on_show
        self._on_stop = on_stop
        self._stop.clear()
        _InstanceState(os.getpid(), int(server.getsockname()[1]), self._token).write(self.directory)
        self._thread = threading.Thread(
            target=self._serve, name="ydev-pilot-instance-control", daemon=True
        )
        self._thread.start()
        return True

    def close(self) -> None:
        self._stop.set()
        server, self._server = self._server, None
        if server is not None:
            with suppress(OSError):
                server.close()
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(1.0)
        lock, self._lock = self._lock, None
        if lock is not None:
            with suppress(OSError):
                (self.directory / "instance.json").unlink()
            lock.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            server = self._server
            if server is None:
                return
            try:
                connection, _ = server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            with connection:
                connection.settimeout(0.5)
                try:
                    payload = _receive_message(connection)
                except OSError:
                    continue
                if self._is_call(payload) and self._calls.acquire(blocking=False):
                    # A call can take minutes, so it gets a thread and a connection of its own.
                    threading.Thread(
                        target=self._call,
                        args=(connection.dup(), payload),
                        name="ydev-pilot-call",
                        daemon=True,
                    ).start()
                    continue
                reply = self._handle(payload)
                with suppress(OSError):
                    connection.sendall(json.dumps(reply).encode("utf-8") + b"\n")

    def _is_call(self, payload: dict[str, object] | None) -> bool:
        return (
            payload is not None
            and payload.get("command") == "call"
            and secrets.compare_digest(str(payload.get("token", "")).encode(), self._token.encode())
        )

    def _call(self, connection: socket.socket, payload: dict[str, Any]) -> None:
        """Let another assistant do something. Lines with progress, then one with the result."""
        from ydev_pilot import outside

        def send(message: dict[str, Any]) -> None:
            with suppress(OSError):
                connection.sendall(json.dumps(message).encode("utf-8") + b"\n")

        def gone() -> bool:
            try:
                readable, _, _ = select.select([connection], [], [], 0)
                return bool(readable) and not connection.recv(1, socket.MSG_PEEK)
            except (OSError, ValueError):
                return True

        with connection:
            connection.settimeout(30)
            try:
                send({"result": outside.answer(payload, send, gone)})
            except Exception as error:
                send({"result": {"ok": False, "error": str(error), "code": "error"}})
            finally:
                self._calls.release()

    def _handle(self, payload: dict[str, object] | None) -> dict[str, object]:
        if payload is None:
            return {"ok": False}
        token = str(payload.get("token", ""))
        command = str(payload.get("command", ""))
        if not secrets.compare_digest(token, self._token) or command not in _COMMANDS:
            return {"ok": False}
        callback = self._on_show if command == "show" else self._on_stop
        try:
            callback()
        except Exception:
            return {"ok": False}
        return {"ok": True}


def notify_instance(command: str, *, directory: Path | None = None) -> bool:
    """Send a supported command to the current user's primary instance."""
    if command not in _COMMANDS:
        return False
    state = _InstanceState.read(directory or instance_directory())
    if state is None:
        return False
    payload = json.dumps({"command": command, "token": state.token}).encode("utf-8") + b"\n"
    try:
        with socket.create_connection(("127.0.0.1", state.port), timeout=0.5) as connection:
            connection.settimeout(0.5)
            connection.sendall(payload)
            reply = _receive_message(connection)
    except OSError:
        return False
    return reply is not None and reply.get("ok") is True


class NotRunning(RuntimeError):
    """No Ydev Pilot is open on this computer."""


class Call:
    """One call to the running Ydev Pilot. close() from another thread stops the work."""

    def __init__(
        self, client: str, tool: str, arguments: dict[str, Any], directory: Path | None = None
    ) -> None:
        state = _InstanceState.read(directory or instance_directory())
        if state is None:
            raise NotRunning
        try:
            self._connection = socket.create_connection(("127.0.0.1", state.port), timeout=2)
        except OSError:
            raise NotRunning from None
        self._connection.settimeout(None)
        self._payload = {
            "command": "call", "token": state.token, "client": client, "tool": tool,
            "arguments": arguments,
        }  # fmt: skip

    def run(self, on_progress: Callable[[str], None] = lambda text: None) -> dict[str, Any]:
        """Wait for the result."""
        lost = {
            "ok": False,
            "error": "Ydev Pilot closed or dropped the call before it was finished.",
            "code": "stopped",
        }
        try:
            with self._connection, self._connection.makefile("rb") as lines:
                self._connection.sendall(json.dumps(self._payload).encode("utf-8") + b"\n")
                for line in lines:
                    message = json.loads(line)
                    if "result" in message:
                        return dict(message["result"])
                    if "progress" in message:
                        on_progress(str(message["progress"]))
        except (OSError, ValueError):
            pass
        return lost

    def close(self) -> None:
        with suppress(OSError):
            self._connection.shutdown(socket.SHUT_RDWR)


def _take(lock: IO[bytes]) -> bool:
    """Lock the file for this process, unless another one has it."""
    try:
        if sys.platform == "win32":
            import msvcrt

            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        return False
    return True


def _receive_message(connection: socket.socket) -> dict[str, object] | None:
    chunks = bytearray()
    while len(chunks) <= _MAX_MESSAGE_BYTES:
        block = connection.recv(min(65536, _MAX_MESSAGE_BYTES + 1 - len(chunks)))
        if not block:
            break
        chunks.extend(block)
        if b"\n" in block:
            break
    if len(chunks) > _MAX_MESSAGE_BYTES:
        return None
    line = bytes(chunks).partition(b"\n")[0]
    try:
        payload = json.loads(line)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None
