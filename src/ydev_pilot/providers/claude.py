"""Claude through the official SDK of Anthropic.

The rest of Ydev Pilot speaks the message format of OpenAI, so this turns it into the one of
Anthropic and the answer back. The SDK is an extra: without it only this provider is missing.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any

from ydev_pilot import ledger
from ydev_pilot.config import redact_text
from ydev_pilot.interfaces import BrainReply
from ydev_pilot.providers.openai_compat import (
    CONNECT_TIMEOUT,
    IDLE_SECONDS,
    ModelEvent,
    ProviderError,
    json_text,
)

INSTALL = "pip install 'ydev-pilot[claude]'"
#: Claude always thinks and that counts as output, so every answer needs this much more room.
THINKING_ROOM = 4096
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _sdk() -> Any:
    try:
        import anthropic
    except ImportError as exc:
        raise ProviderError(
            "Claude needs the package of Anthropic, which is not installed.",
            "missing",
            f"Run {INSTALL} and start Ydev Pilot again.",
        ) from exc
    return anthropic


def to_claude(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Split messages in the format of OpenAI into the system text and the turns of Claude."""
    system: list[str] = []
    turns: list[dict[str, Any]] = []
    for message in messages:
        role, content = message["role"], message["content"]
        if role == "system":
            system.append(content)
        elif role in ("user", "assistant"):
            parts = content if isinstance(content, str) else [_part(part) for part in content]
            turns.append({"role": role, "content": parts})
        else:
            raise ValueError(f"Claude takes no message with the role {role}")
    return "\n\n".join(system), turns


def _part(part: dict[str, Any]) -> dict[str, Any]:
    if part["type"] == "text":
        return {"type": "text", "text": part["text"]}
    head, _, data = part["image_url"]["url"].partition(";base64,")
    source = {"type": "base64", "media_type": head.removeprefix("data:"), "data": data}
    return {"type": "image", "source": source}


def tool_to_claude(tool: dict[str, Any]) -> dict[str, Any]:
    function = tool["function"]
    return {
        "name": function["name"],
        "description": function.get("description", ""),
        "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
    }


class ClaudeBrain:
    """One Claude model. It offers what the other clients offer."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        role: str = "brain",
        api_key: str | None = None,
        secrets: Iterable[str] = (),
        vision: bool = True,
        context: int = 8192,
        timeout: float = 60.0,
        load_timeout: float = 600.0,
        on_event: ModelEvent | None = None,
        transport: Any = None,
        effort: str = "low",
    ) -> None:
        """transport is one of httpx2, which the SDK is built on. Only tests give it."""
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.role = role
        self.vision = vision
        self.context = context
        self.timeout = timeout
        self.load_timeout = load_timeout
        self.effort = effort
        self._on_event = on_event
        self._last_answer = float("-inf")
        self._secrets = sorted({s for s in (api_key, *secrets) if s}, key=len, reverse=True)
        self._anthropic = sdk = _sdk()
        if not api_key:
            # Otherwise the SDK would look for a login of another program and use that.
            raise ProviderError(
                f"The {role} needs an API key of Anthropic.",
                "missing",
                "Add it in the settings, or set ANTHROPIC_API_KEY.",
            )
        options: dict[str, Any] = {}
        if transport is not None:
            options["http_client"] = sdk.DefaultHttpxClient(transport=transport)
        self._client = sdk.Anthropic(
            api_key=api_key,
            base_url=self.base_url,
            timeout=sdk.Timeout(timeout, connect=CONNECT_TIMEOUT),
            open_telemetry=False,  # pictures of a window must not reach a tracing service
            **options,
        )

    def runs_here(self) -> bool:
        return False

    def load(self) -> float:
        """Prove that the key and the model work. Asking for the model costs nothing."""
        if time.monotonic() - self._last_answer < IDLE_SECONDS:
            return 0.0
        self._emit("loading")
        started = time.monotonic()
        with self._errors(f"looking for {self.model}"):
            self._client.models.retrieve(self.model)
        self._last_answer = time.monotonic()
        seconds = self._last_answer - started
        self._emit("ready", seconds)
        return seconds

    def step(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        schema: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> BrainReply:
        self.load()
        system, turns = to_claude(messages)
        output: dict[str, Any] = {"effort": self.effort}
        if schema is not None:
            clean = self._anthropic.transform_schema(schema)
            output["format"] = {"type": "json_schema", "schema": clean}
        request: dict[str, Any] = {
            "model": self.model,
            "messages": turns,
            "max_tokens": (max_tokens or 1024) + THINKING_ROOM,
            "output_config": output,
        }
        if system:
            request["system"] = system
        if tools:
            request["tools"] = [tool_to_claude(tool) for tool in tools]
        if "haiku" not in self.model:
            # When a safety check stops the answer, another model of Anthropic gives it.
            request.update(betas=[_FALLBACK_BETA], fallbacks="default")
        started = time.monotonic()
        with self._errors(f"waiting for {self.model} to answer"):
            answer = self._client.beta.messages.create(**request)
            reply = self._read(answer, schema is not None)
        self._last_answer = time.monotonic()
        self._emit("call", self._last_answer - started)
        return reply

    def _read(self, answer: Any, wants_json: bool) -> BrainReply:
        """Only a finished answer counts: a tool call that was cut off must never run."""
        usage = answer.usage
        ledger.note_usage(
            {
                "usage": {
                    "prompt_tokens": usage.input_tokens,
                    "completion_tokens": usage.output_tokens,
                }
            }
        )
        reason = answer.stop_reason
        if reason == "refusal":
            raise ProviderError(
                f"{self.model} declined this request.",
                "unsupported",
                "Say it in another way, or choose another provider in the settings.",
            )
        if reason not in ("end_turn", "tool_use", "stop_sequence"):
            raise ValueError(f"the answer stopped early ({reason})")
        texts = [block.text for block in answer.content if block.type == "text"]
        content = "".join(texts).strip()
        if wants_json:
            content = json_text(texts[-1])
        calls = [
            {
                "id": block.id,
                "type": "function",
                "function": {"name": block.name, "arguments": json.dumps(block.input)},
            }
            for block in answer.content
            if block.type == "tool_use" and reason == "tool_use"
        ]
        return BrainReply(content=content or None, tool_calls=calls, raw=answer.to_dict())

    def first_token(self, prompt: list[dict[str, Any]] | str) -> dict[str, float]:
        """Claude gives no shares for its answers."""
        return {}

    def _emit(self, phase: str, seconds: float = 0.0) -> None:
        if self._on_event is not None:
            self._on_event(
                {"role": self.role, "model": self.model, "phase": phase, "seconds": seconds}
            )

    @contextmanager
    def _errors(self, doing: str) -> Iterator[None]:
        """Turn what went wrong into what to do. The SDK has already tried again by itself."""
        sdk = self._anthropic
        try:
            yield
        except sdk.APITimeoutError as exc:
            raise ProviderError(
                f"Waited longer than {self.timeout:g} seconds for Anthropic while {doing}.",
                "timeout",
                "Try again, or choose a faster model in the settings.",
            ) from exc
        except sdk.APIConnectionError as exc:
            raise ProviderError(
                "Cannot connect to Anthropic.", "unreachable", "Check the internet connection."
            ) from exc
        except sdk.APIStatusError as exc:
            raise self._status_error(exc) from exc
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderError(
                f"Got an unusable answer from Anthropic while {doing}: {exc}",
                "invalid",
                "Try again.",
            ) from exc

    def _status_error(self, exc: Any) -> ProviderError:
        detail = redact_text(str(exc.message), self._secrets)
        status = exc.status_code
        if status == 401:
            return ProviderError(
                "Anthropic rejected the API key.", "error", "Enter the key again in the settings."
            )
        if status == 402 or "credit balance" in detail.lower():
            return ProviderError(
                "The Anthropic account has no credit for the API.",
                "error",
                "Add credit in the Claude Console. A Claude subscription does not cover the API.",
            )
        if status == 404:
            return ProviderError(
                f"Anthropic does not offer {self.model} to this key.",
                "missing",
                "Choose another model in the settings.",
            )
        if status == 429:
            return ProviderError(
                f"The limit of the Anthropic key is used up for now: {detail}",
                "error",
                "Wait a minute and try again, or check the limits in the Claude Console.",
            )
        if status >= 500:
            return ProviderError(
                f"Anthropic is overloaded or down for now: {detail}",
                "error",
                "Wait a little and try again.",
            )
        return ProviderError(
            f"Anthropic refused the request (HTTP {status}): {detail}",
            "error",
            "Check the permissions of the key, or choose another model in the settings.",
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ClaudeBrain:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()
