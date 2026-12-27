"""The voice of the Mac, with a pretend voice program. No microphone, no sound."""

import json
import socket
import subprocess
import sys
import threading
import time
from typing import Any

import pytest

from ydev_pilot.voice import apple
from ydev_pilot.voice.setup import VoiceSetup

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs unix sockets")


class Program:
    def __init__(self, path: str, locale: str) -> None:
        self.locale, self.got = locale, []  # type: ignore[var-annotated]
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.socket.connect(path)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.socket.makefile("rb"):
            message = json.loads(line)
            self.got.append(message)
            if message["do"] == "speak":
                self.tell(kind="spoken", id=message["id"])

    def tell(self, **message: Any) -> None:
        self.socket.sendall(json.dumps(message).encode() + b"\n")


@pytest.fixture
def program():
    made: list[Program] = []
    voice = apple.AppleVoice("pt-BR", lambda path, locale: made.append(Program(path, locale)))
    yield voice, made
    voice.close()


def until(check) -> bool:
    end = time.monotonic() + 3
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


def test_hold_the_key_and_talk(program) -> None:
    voice, made = program
    heard: list[Any] = []
    listener = apple.AppleListener(voice, lambda *event: heard.append(event), False, "")
    assert made[0].got == []  # the microphone stays closed
    listener.hold(True)
    made[0].tell(kind="partial", text="abre a")
    made[0].tell(kind="final", text="abre a Calculadora")
    listener.hold(False)
    assert until(lambda: ("final", "abre a Calculadora") in heard)
    assert heard[0] == ("start", 0.0) and heard.count(("start", 0.0)) == 1
    assert until(lambda: [m["do"] for m in made[0].got] == ["listen", "finish"])
    made[0].tell(kind="error", text="microphone_denied")
    assert until(lambda: heard[-1][0] == "microphone" and "microphone" in heard[-1][1])


def test_hands_free_needs_the_name_first(program) -> None:
    voice, made = program
    heard: list[Any] = []
    apple.AppleListener(voice, lambda *event: heard.append(event), True, "Ei Dev")
    made[0].tell(kind="final", text="vou sair agora")
    made[0].tell(kind="final", text="Éi, dev! Abre o Safari")
    assert until(lambda: ("final", "Abre o Safari") in heard)
    assert "vou sair agora" not in str(heard)
    made[0].tell(kind="final", text="ei dev")
    made[0].tell(kind="final", text="fecha isso")
    made[0].tell(kind="final", text="obrigado")
    assert until(lambda: ("final", "fecha isso") in heard)
    time.sleep(0.05)
    assert "obrigado" not in str(heard)


def test_it_speaks_and_a_lost_program_does_not_hang(program) -> None:
    voice, made = program
    apple.AppleSpeaker(voice).speak(["Pronto.", " ", "Feito."])
    assert [m["text"] for m in made[0].got] == ["Pronto.", "Feito."]
    lost: list[Any] = []
    voice.on_event = lambda *event: lost.append(event)
    made[0].socket.shutdown(socket.SHUT_RDWR)
    assert until(lambda: lost == [("error", "gone")])
    apple.AppleSpeaker(voice).speak("De novo.")
    assert len(made) == 2


def test_the_setup_needs_no_download(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(apple, "available", lambda: True)
    setup = VoiceSetup({"voice_engine": "apple", "language": "pt"})
    assert setup.missing(("listen", "reply")) == []
    assert isinstance(setup.speaker(), apple.AppleSpeaker)
    assert [apple.locale_of(x) for x in ("pt", "pt_BR.UTF-8", "en", "xx")] == [
        "pt-BR", "pt-BR", "en-US", "pt-BR"
    ]  # fmt: skip


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_the_keyboard_is_read_off_the_main_thread_without_ending_the_process() -> None:
    code = (
        "import threading\n"
        "from ydev_pilot.keyboard_macos import characters\n"
        "t = threading.Thread(target=lambda: print(len(characters(0)[0])))\n"
        "t.start(); t.join(20)\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert (done.returncode, done.stdout.strip()) == (0, "51"), done.stderr
