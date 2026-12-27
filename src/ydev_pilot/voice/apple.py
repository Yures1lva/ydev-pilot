"""Voice with what the Mac already has: it hears and speaks on this computer, without a download.

The work happens in a small program of its own (apple.swift), which is built here once. macOS asks
for the microphone in the name of that program, whatever Ydev Pilot itself was started from.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from contextlib import suppress
from importlib.resources import files
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir

NAME = "Ydev Pilot Voz"
_BUNDLE = "br.com.ydev.pilot.voz"
_REGIONS = {
    "pt": "pt-BR",
    "en": "en-US",
    "es": "es-ES",
    "fr": "fr-FR",
    "de": "de-DE",
    "it": "it-IT",
}
#: Seconds in which a sentence without the wake word still counts, after the word stood alone.
_AWAKE = 8.0
REASONS = {
    "microphone_denied": "macOS did not allow the microphone for Ydev Pilot Voz",
    "speech_denied": "macOS did not allow speech recognition for Ydev Pilot Voz",
    "language_missing": "this Mac has no offline speech recognition for the language",
    "no_microphone": "no microphone was found",
    "gone": "the voice program ended",
}

OnEvent = Callable[[str, Any], None]


class AppleVoiceError(RuntimeError):
    pass


def available() -> bool:
    return sys.platform == "darwin" and (_program().exists() or shutil.which("swiftc") is not None)


def locale_of(language: str) -> str:
    """pt becomes pt-BR, and pt-PT stays what it is."""
    cleaned = language.strip().replace("_", "-").split(".", 1)[0]
    short, _, region = cleaned.partition("-")
    if region:
        return f"{short.lower()}-{region.upper()}"
    return _REGIONS.get(short.lower(), "pt-BR")


def _folder() -> Path:
    return Path(user_data_dir("ydev-pilot")) / "voz"


def _program() -> Path:
    return _folder() / f"{NAME}.app" / "Contents" / "MacOS" / "voz"


def _source() -> str:
    return files("ydev_pilot.voice").joinpath("apple.swift").read_text(encoding="utf-8")


def build() -> Path:
    """Build the program once for each version of its source. Returns the .app."""
    source = _source()
    version = hashlib.sha256(source.encode()).hexdigest()
    app, stamp = _folder() / f"{NAME}.app", _folder() / "version"
    if _program().exists() and stamp.exists() and stamp.read_text() == version:
        return app
    compiler = shutil.which("swiftc")
    if compiler is None:
        raise AppleVoiceError(
            "the voice program cannot be built, because the command line tools of Xcode are missing"
        )
    _folder().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=_folder()) as scratch:
        fresh = Path(scratch) / f"{NAME}.app"
        inside = fresh / "Contents" / "MacOS"
        inside.mkdir(parents=True)
        code = Path(scratch) / "main.swift"
        code.write_text(source, encoding="utf-8")
        why = "O Ydev Pilot usa isto para ouvir seus pedidos. O som não sai do seu Mac."
        with (fresh / "Contents" / "Info.plist").open("wb") as handle:
            plistlib.dump(
                {
                    "CFBundleIdentifier": _BUNDLE,
                    "CFBundleName": NAME,
                    "CFBundleExecutable": "voz",
                    "CFBundlePackageType": "APPL",
                    "CFBundleShortVersionString": "1.0",
                    "LSMinimumSystemVersion": "13.0",
                    "LSUIElement": True,
                    "NSMicrophoneUsageDescription": why,
                    "NSSpeechRecognitionUsageDescription": why,
                },
                handle,
            )
        for command in (
            [compiler, "-O", "-swift-version", "5", str(code), "-o", str(inside / "voz")],
            ["/usr/bin/codesign", "--force", "--sign", "-", str(fresh)],
        ):
            made = subprocess.run(command, capture_output=True, text=True, timeout=180)
            if made.returncode:
                raise AppleVoiceError(f"the voice program could not be built: {made.stderr[-400:]}")
        shutil.rmtree(app, ignore_errors=True)
        fresh.rename(app)
    stamp.write_text(version)
    return app


def hears_here(locale: str) -> bool:
    """Whether this Mac understands the language without the internet. Opens no microphone."""
    build()
    asked = subprocess.run(
        [str(_program()), "--check", locale], capture_output=True, text=True, timeout=20
    )
    return asked.stdout.strip() == "yes"


def _open(app: Path, path: str, locale: str) -> None:
    subprocess.run(
        ["/usr/bin/open", "-g", "-n", "-a", str(app), "--args", path, locale],
        check=True, capture_output=True, timeout=20,
    )  # fmt: skip


class AppleVoice:
    """The running voice program. It starts with the first use and ends with Ydev Pilot."""

    def __init__(
        self, locale: str = "pt-BR", launch: Callable[[str, str], None] | None = None
    ) -> None:
        self.locale = locale
        self._launch = launch or (lambda path, locale: _open(build(), path, locale))
        self._lock = threading.Lock()
        self._socket: socket.socket | None = None
        self._folder: tempfile.TemporaryDirectory[str] | None = None
        self._spoken: dict[int, threading.Event] = {}
        self._ids = itertools.count(1)
        self.on_event: OnEvent = lambda kind, value: None

    def connect(self) -> None:
        with self._lock:
            if self._socket is not None:
                return
            # A folder of its own, readable for this user only. Its path has to stay short.
            self._folder = tempfile.TemporaryDirectory(prefix="ydev-voz-")
            path = os.path.join(self._folder.name, "s")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
                server.bind(path)
                os.chmod(path, 0o600)
                server.listen(1)
                server.settimeout(20)
                try:
                    self._launch(path, self.locale)
                    connection, _ = server.accept()
                except (OSError, subprocess.SubprocessError) as error:
                    raise AppleVoiceError(f"the voice program did not start: {error}") from error
            connection.settimeout(None)
            self._socket = connection
        threading.Thread(
            target=self._read, args=(connection,), name="ydev-pilot-voz", daemon=True
        ).start()

    def send(self, **message: Any) -> None:
        self.connect()
        connection = self._socket
        if connection is None:
            raise AppleVoiceError(REASONS["gone"])
        try:
            connection.sendall(json.dumps(message).encode() + b"\n")
        except OSError as error:
            raise AppleVoiceError(REASONS["gone"]) from error

    def say(self, text: str) -> threading.Event:
        """Start to say something. The event is set when it is over."""
        number, over = next(self._ids), threading.Event()
        self._spoken[number] = over
        self.send(do="speak", text=text, id=number)
        return over

    def close(self) -> None:
        connection, self._socket = self._socket, None
        if connection is not None:
            with suppress(OSError):
                connection.sendall(b'{"do": "quit"}\n')
                connection.shutdown(socket.SHUT_RDWR)
            connection.close()
        if self._folder is not None:
            self._folder.cleanup()
            self._folder = None

    def _read(self, connection: socket.socket) -> None:
        with suppress(OSError, ValueError), connection.makefile("rb") as lines:
            for line in lines:
                message = json.loads(line)
                kind = str(message.get("kind"))
                if kind == "spoken":
                    if over := self._spoken.pop(int(message.get("id", 0)), None):
                        over.set()
                else:
                    self.on_event(kind, message.get("text", message.get("value")))
        for over in list(self._spoken.values()):
            over.set()
        self._spoken.clear()
        if self._socket is connection:
            self._socket = None
            self.on_event("error", "gone")


def _words(text: str) -> list[tuple[str, int]]:
    """Every word without case and accents, with the place where it ends in the text."""
    found = []
    for match in re.finditer(r"\w+", text):
        bare = unicodedata.normalize("NFKD", match[0].casefold())
        found.append(("".join(c for c in bare if not unicodedata.combining(c)), match.end()))
    return found


def after_wake_word(text: str, phrase: str) -> str | None:
    """What was said after the phrase, or None when it was not said."""
    wanted = [word for word, _ in _words(phrase)]
    heard = _words(text)
    for start in range(len(heard) - len(wanted) + 1):
        if [word for word, _ in heard[start : start + len(wanted)]] == wanted:
            return text[heard[start + len(wanted) - 1][1] :].lstrip(" ,.!?;:-")
    return None


class AppleListener:
    """The microphone, with the same events as Listener in listener.py."""

    silent_mic = False

    def __init__(
        self, voice: AppleVoice, on_event: OnEvent, hands_free: bool, wake: str = ""
    ) -> None:
        self._voice, self._on_event = voice, on_event
        self._hands_free, self._wake = hands_free, wake.strip()
        self._muted = self._begun = self._closed = False
        self._awake_until = 0.0
        self._lock = threading.RLock()
        voice.on_event = self._heard
        voice.connect()
        if hands_free:
            voice.send(do="listen", hands_free=True)

    def hold(self, active: bool) -> None:
        if self._muted or self._closed:
            return
        if active:
            self._begin()
            self._send(do="listen", hands_free=False)
        else:
            self._send(do="finish")

    def mute(self, muted: bool) -> None:
        self._muted, self._begun, self._awake_until = muted, False, 0.0
        if muted:
            self._send(do="cancel")
        elif self._hands_free:
            self._send(do="listen", hands_free=True)

    def close(self) -> None:
        self._closed = True
        with suppress(AppleVoiceError):
            self._voice.send(do="cancel")

    def _send(self, **message: Any) -> None:
        try:
            self._voice.send(**message)
        except AppleVoiceError as error:
            self._on_event("microphone", str(error))

    def _begin(self) -> None:
        if not self._begun:
            self._begun = True
            self._on_event("start", 0.0)

    def _request(self, text: str) -> str:
        """The part of a sentence that is meant for Ydev Pilot."""
        if not self._hands_free or not self._wake or time.monotonic() < self._awake_until:
            return text
        return after_wake_word(text, self._wake) or ""

    def _heard(self, kind: str, value: Any) -> None:
        with self._lock:
            if self._closed or self._muted:
                return
            if kind == "level":
                self._on_event("level", float(value or 0.0))
            elif kind == "open":
                self._on_event("microphone", "")
            elif kind == "error":
                self._begun = False
                self._on_event("microphone", REASONS.get(str(value), str(value)))
            elif kind == "partial":
                if text := self._request(str(value)):
                    self._begin()
                    self._on_event("partial", text)
            elif kind == "final":
                self._final(str(value or ""))

    def _final(self, heard: str) -> None:
        text = self._request(heard)
        called = bool(self._wake) and after_wake_word(heard, self._wake) == ""
        # The word alone means "listen": the next sentence needs no wake word.
        self._awake_until = time.monotonic() + _AWAKE if called else 0.0
        if called and self._hands_free:
            text = ""
            self._on_event("wake", self._wake)
        if text:
            self._begin()
        if self._begun:
            self._begun = False
            self._on_event("final", text)


class AppleSpeaker:
    """Speaks with the voice of the Mac."""

    def __init__(self, voice: AppleVoice) -> None:
        self._voice = voice
        self._stop = threading.Event()

    def speak(self, text: str | Iterable[str]) -> None:
        """Block until everything was said or stop() was called."""
        self._stop.clear()
        for sentence in [text] if isinstance(text, str) else text:
            if self._stop.is_set():
                return
            if not sentence.strip():
                continue
            over = self._voice.say(sentence.strip())
            # A voice that never reports back must not hold the session for ever.
            over.wait(5 + len(sentence) / 5)

    def stop(self) -> None:
        self._stop.set()
        self._voice.send(do="hush")
