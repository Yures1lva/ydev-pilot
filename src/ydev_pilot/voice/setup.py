"""Finds, downloads and loads the voice parts of Ydev Pilot.

Nothing here imports sherpa-onnx or opens a device before a part is asked for, so Ydev Pilot works
without the voice packages, without models, without a microphone and without a speaker.
"""

from __future__ import annotations

import importlib.util
import queue
import sys
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any, Literal, TypeVar

from ydev_pilot.config import clamp_input_gain_db, clamp_vad_threshold, config_path, resolve_voice
from ydev_pilot.report import INSTALL, describe_error
from ydev_pilot.voice import apple, models
from ydev_pilot.voice.apple import AppleVoice
from ydev_pilot.voice.commands import fixed_request
from ydev_pilot.voice.echo import EchoFilter
from ydev_pilot.voice.macos import MacVoicePlayer, echo_path

Part = Literal["listen", "reply"]
OnModel = Callable[[dict[str, Any]], None]
OnEvent = Callable[[str, Any], None]
Loaded = TypeVar("Loaded")

PULL = "Run 'ydev-pilot models pull voice' to get them."


class VoiceUnavailable(RuntimeError):
    """A voice part cannot work. The message says why and what the user can do.

    code is voice_package, voice_models (missing), voice_download (failed), voice_broken,
    wake_word, microphone or speaker. values holds the parts of the message that a translation
    needs.
    """

    def __init__(self, code: str, message: str, **values: object) -> None:
        super().__init__(message)
        self.code = code
        self.values = values


def _ignore(event: dict[str, Any]) -> None:
    pass


class VoiceSetup:
    """The voice parts for one configuration. Each part is loaded once and then kept."""

    def __init__(self, config: dict[str, Any]) -> None:
        self._config = config
        self._listen: dict[str, Any] = config.get("listen", {})
        self._reply: dict[str, Any] = config.get("reply", {})
        self._engine: dict[str, Any] = config.get("tts", {})
        # "apple" hears and speaks with macOS itself and needs no model.
        self._apple: AppleVoice | None = None
        if config.get("voice_engine") == "apple" and apple.available():
            self._apple = AppleVoice(apple.locale_of(str(config.get("language") or "pt-BR")))
            self._listen = {**self._listen, "echo_cancellation": False}
        self._echo_enabled = bool(self._listen.get("echo_cancellation", True))
        self._echo: EchoFilter | None = EchoFilter() if self._echo_enabled else None
        native, self.echo_path = echo_path(config)
        self._native = (
            MacVoicePlayer(self._echo.played) if native and self._echo is not None else None
        )
        self._parts: dict[str, Any] = {}
        self._lock = threading.Lock()

    def missing(
        self, parts: Sequence[Part] = ("listen", "reply"), *, wake: bool = True
    ) -> list[models.ModelInfo]:
        """The models that have to be downloaded first. ``wake`` off leaves out the wake word."""
        if self._apple is not None:
            return []
        for package in self._packages(parts):
            if importlib.util.find_spec(package) is None:
                raise VoiceUnavailable(
                    "voice_package",
                    f"The voice package {package} is not installed. Install Ydev Pilot with the "
                    f"voice extra: {INSTALL}",
                    package=package,
                    link=INSTALL,
                )
        return models.missing(self._models(parts, wake))

    def require(self, parts: Sequence[Part], *, wake: bool = True) -> None:
        """Raise when something is missing, with the names and the command that gets it."""
        missing = self.missing(parts, wake=wake)
        if missing:
            names = ", ".join(info.name for info in missing)
            raise VoiceUnavailable(
                "voice_models", f"The speech models are missing: {names}. {PULL}", models=names
            )

    def download(
        self, parts: Sequence[Part] = ("listen", "reply"), on_model: OnModel = _ignore
    ) -> None:
        """Get the missing models. on_model reports the bytes of each one."""
        for info in self.missing(parts):
            role = "listen" if info.kind in {"stt", "vad", "kws"} else "reply"
            event = {"role": role, "model": info.name}

            def progress(
                key: str, done: int, total: int | None, event: dict[str, Any] = event
            ) -> None:
                on_model({**event, "phase": "download", "done": done, "total": total})
                if done == total:
                    on_model({**event, "phase": "unpacking"})

            try:
                models.ensure_model(info.key, progress=progress)
            except (models.ModelError, OSError) as error:
                on_model({**event, "phase": "failed"})
                raise VoiceUnavailable(
                    "voice_download",
                    f"{info.name} could not be downloaded: {describe_error(error)}. Check the "
                    "connection and the free disk space, then try again.",
                    models=info.name,
                    reason=describe_error(error),
                ) from error

    def listener(
        self,
        on_event: OnEvent,
        on_model: OnModel = _ignore,
        hands_free: bool = True,
        *,
        wake: bool = True,
    ):
        """Open the microphone. See voice/listener.py for the events.

        With ``wake`` off the configured wake word is not waited for.
        """
        wake = wake and hands_free and bool(self.wake_word)
        if self._apple is not None:
            try:
                return apple.AppleListener(
                    self._apple, on_event, hands_free, self.wake_word if wake else ""
                )
            except apple.AppleVoiceError as error:
                raise microphone_unavailable(str(error)) from error
        self.require(["listen"], wake=wake)
        from ydev_pilot.voice.audio import AudioError
        from ydev_pilot.voice.listener import Listener, Sentences

        gate = self._part("wake", self._load_wake, on_model) if wake else None
        recognizer, detector = self._part("listen", self._load_recognizer, on_model)
        detector.reset()
        sentences = Sentences(
            recognizer,
            detector,
            on_event,
            hands_free=hands_free,
            complete=lambda text: fixed_request(text) is not None,
            native_playing=(
                self._native.playing
                if self._native and self._listen.get("barge_in", "auto") == "auto"
                else None
            ),
            wake=gate,
        )
        try:
            return Listener(
                sentences,
                on_event,
                self._echo,
                device=self._configured_device(self._listen.get("input_device")),
                native=self._native,
                agc=self._make_agc(),
            )
        except AudioError as error:
            raise microphone_unavailable(describe_error(error)) from error

    def speaker(self, on_model: OnModel = _ignore):
        """The voice of Ydev Pilot, with speak(text) and stop()."""
        if self._apple is not None:
            return apple.AppleSpeaker(self._apple)
        self.require(["reply"])
        return self._part("reply", self._load_speaker, on_model)

    def close(self) -> None:
        """End the voice program of the Mac, if one runs."""
        if self._apple is not None:
            self._apple.close()

    def hear(self, seconds: float) -> str:
        """Wait up to ``seconds`` for the user to say something and return the whole sentence."""
        events: queue.SimpleQueue[tuple[str, Any]] = queue.SimpleQueue()
        listener = self.listener(lambda kind, value: events.put((kind, value)), wake=False)
        deadline = time.monotonic() + seconds
        speaking = False
        try:
            while speaking or time.monotonic() < deadline:
                try:
                    kind, value = events.get(timeout=0.2)
                except queue.Empty:
                    continue
                if kind == "start":
                    speaking = True
                elif kind == "microphone" and value:
                    raise microphone_unavailable(value)
                elif kind == "final":
                    if value:
                        return value
                    speaking = False
            return ""
        finally:
            listener.close()

    def _packages(self, parts: Sequence[Part]) -> list[str]:
        packages = ["sounddevice"]
        if "listen" in parts or not self._voxcpm:
            packages.append("sherpa_onnx")
        if "reply" in parts and self._voxcpm:
            packages.append("voxcpm")
        return packages

    @property
    def wake_word(self) -> str:
        """The phrase that always-listening mode waits for. Empty when none is wanted."""
        if self._listen.get("mode", "always") != "always":
            return ""
        return str(self._listen.get("wake_word") or "").strip()

    @property
    def _voxcpm(self) -> bool:
        return self._engine.get("engine") == "voxcpm"

    def _resolved_voice(self) -> dict[str, str]:
        return resolve_voice(self._config)

    def _models(self, parts: Sequence[Part], wake: bool = True) -> list[str]:
        resolved = self._resolved_voice()
        keys = []
        if "listen" in parts:
            keys += [resolved["stt"], models.DEFAULT_VAD]
            if wake and self.wake_word:
                keys.append(models.DEFAULT_KWS)
        if "reply" in parts and not self._voxcpm:
            keys.append(resolved["tts"])
        return keys

    def _part(
        self, part: Part | Literal["wake"], load: Callable[[], Loaded], on_model: OnModel
    ) -> Loaded:
        with self._lock:
            if part not in self._parts:
                keys = [models.DEFAULT_KWS] if part == "wake" else self._models([part])
                event = {
                    "role": "listen" if part == "wake" else part,
                    "model": models.get(keys[0]).name if keys else "VoxCPM",
                }
                on_model({**event, "phase": "loading"})
                started = time.monotonic()
                try:
                    self._parts[part] = load()
                except VoiceUnavailable:
                    on_model({**event, "phase": "failed"})
                    raise
                except Exception as error:
                    on_model({**event, "phase": "failed"})
                    raise VoiceUnavailable(
                        "voice_broken",
                        f"{event['model']} does not load: {describe_error(error)}. Delete "
                        f"{models.cache_root()} and get the speech models again with "
                        "'ydev-pilot models pull voice'.",
                        models=event["model"],
                        reason=describe_error(error),
                        folder=str(models.cache_root()),
                    ) from error
                seconds = round(time.monotonic() - started, 1)
                on_model({**event, "phase": "ready", "seconds": seconds})
            return self._parts[part]

    @staticmethod
    def _configured_device(value: object) -> int | str | None:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        cleaned = str(value).strip()
        return cleaned or None

    def _vad_threshold(self) -> float:
        return clamp_vad_threshold(self._listen.get("vad_threshold", 0.5))

    def _make_agc(self):
        enabled = bool(self._listen.get("agc", False))
        gain_db = clamp_input_gain_db(self._listen.get("input_gain_db", 0.0))
        if not enabled and gain_db == 0.0:
            return None
        from ydev_pilot.voice.agc import AutoGainControl

        return AutoGainControl(enabled=enabled, input_gain_db=gain_db)

    def _load_recognizer(self):
        from ydev_pilot.voice.stt import load_stt
        from ydev_pilot.voice.vad import SpeechDetector

        resolved = self._resolved_voice()
        return (
            load_stt(
                resolved["stt"],
                language=resolved["language"],
                partial_interval=float(self._listen.get("partial_interval", 0.6)),
            ),
            SpeechDetector(
                models.ensure_model(models.DEFAULT_VAD),
                threshold=self._vad_threshold(),
            ),
        )

    def _load_wake(self):
        from ydev_pilot.voice.wake import KeywordSpotter, PhraseError, WakeGate

        phrase = self.wake_word
        try:
            spotter = KeywordSpotter(models.ensure_model(models.DEFAULT_KWS), phrase)
        except PhraseError as error:
            raise VoiceUnavailable(
                "wake_word",
                f"The wake word {phrase!r} cannot be used: {error}. Set listen.wake_word in "
                f"{config_path()} to another phrase, or to an empty text to turn it off, and "
                "start Ydev Pilot again.",
                phrase=phrase,
                reason=str(error),
            ) from error
        return WakeGate(spotter, phrase)

    def _load_speaker(self):
        from ydev_pilot.voice.audio import AudioPlayer
        from ydev_pilot.voice.tts import make_tts

        resolved = self._resolved_voice()
        device = self._configured_device(self._reply.get("output_device"))
        if self._native is not None:
            player = self._native
        elif self._echo is not None:
            player = AudioPlayer(device, self._echo.played)
        else:
            player = AudioPlayer(device)
        return make_tts(
            self._engine,
            key=resolved["tts"],
            voice=self._reply.get("voice_name") or None,
            language=resolved["language"],
            player=player,
        )


def microphone_unavailable(reason: str) -> VoiceUnavailable:
    fix = "Connect a microphone and check it in the sound settings."
    if sys.platform == "darwin":
        fix = (
            "Connect a microphone, and allow it for the app that runs Ydev Pilot in System "
            "Settings > Privacy & Security > Microphone."
        )
    elif sys.platform == "win32":
        fix = (
            "Connect a microphone, and let desktop apps use it in Settings > Privacy & security > "
            "Microphone."
        )
    return VoiceUnavailable(
        "microphone", f"Ydev Pilot cannot use the microphone: {reason}. {fix}", reason=reason
    )


def microphone_silent() -> VoiceUnavailable:
    return VoiceUnavailable(
        "microphone_silent",
        "The selected microphone is delivering only silence. Check that it is not muted or "
        "choose another input device in settings.",
    )
