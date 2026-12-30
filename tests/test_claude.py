"""Claude through its real SDK, answered by a server that exists only in the test."""

import json
from typing import Any

import pytest
from PIL import Image

from ydev_pilot.config import hosted_config
from ydev_pilot.interfaces import Shot
from ydev_pilot.providers import ProviderError, make_brain, vision_message
from ydev_pilot.providers.claude import INSTALL, to_claude

KEY = "sk-ant-test-only-0123456789"
TOOL = {
    "type": "function",
    "function": {
        "name": "click",
        "description": "Click a control",
        "parameters": {"type": "object", "properties": {"target": {"type": "string"}}},
    },
}


def test_without_the_package_it_says_how_to_get_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(__import__("sys").modules, "anthropic", None)
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    with pytest.raises(ProviderError) as error:
        make_brain(hosted_config("claude")["brain"])
    assert error.value.kind == "missing"
    assert INSTALL in error.value.fix


def test_messages_become_those_of_claude() -> None:
    picture = vision_message("Where?", Image.new("RGB", (4, 4)), image_first=True)
    system, turns = to_claude(
        [
            {"role": "system", "content": "One."},
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
            picture,
            {"role": "system", "content": "Two."},
        ]
    )
    assert system == "One.\n\nTwo."
    assert [turn["role"] for turn in turns] == ["user", "assistant", "user"]
    image, text = turns[2]["content"]
    assert image["source"]["type"] == "base64"
    assert image["source"]["media_type"] == "image/png"
    assert picture["content"][0]["image_url"]["url"].endswith(image["source"]["data"])
    assert text == {"type": "text", "text": "Where?"}


class Server:
    """Answers like the API and keeps what it was sent."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any], dict[str, str]]] = []
        self.content: list[dict[str, Any]] = [{"type": "text", "text": "ok"}]
        self.stop = "end_turn"
        self.failure: tuple[int, str] | None = None

    def __call__(self, request: Any) -> Any:
        import httpx2

        body = json.loads(request.content) if request.content else {}
        self.sent.append((request.url.path, body, dict(request.headers)))
        if self.failure is not None:
            status, text = self.failure
            error = {"type": "error", "error": {"type": "x", "message": text}}
            return httpx2.Response(status, json=error, headers={"x-should-retry": "false"})
        if request.url.path.startswith("/v1/models/"):
            data = {
                "type": "model",
                "id": "m",
                "display_name": "M",
                "created_at": "2026-01-01T00:00:00Z",
            }
            return httpx2.Response(200, json=data)
        data = {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": body["model"],
            "content": self.content,
            "stop_reason": self.stop,
            "stop_sequence": None,
            "usage": {"input_tokens": 3, "output_tokens": 2},
        }
        return httpx2.Response(200, json=data)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    pytest.importorskip("anthropic")
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    return Server()


def brain(server: Server, role: str = "brain", **changes: Any) -> Any:
    import httpx2

    settings = {**hosted_config("claude")[role], **changes}
    return make_brain(settings, role=role, transport=httpx2.MockTransport(server))


def test_a_step_sends_tools_and_reads_the_call(server: Server) -> None:
    server.stop = "tool_use"
    server.content = [
        {"type": "thinking", "thinking": "", "signature": "s"},
        {"type": "tool_use", "id": "t1", "name": "click", "input": {"target": "Save"}},
    ]
    reply = brain(server).step(
        [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Save it"}], [TOOL]
    )
    assert reply.content is None
    call = reply.tool_calls[0]["function"]
    assert (call["name"], json.loads(call["arguments"])) == ("click", {"target": "Save"})
    path, body, headers = server.sent[-1]
    assert path == "/v1/messages"
    assert headers["authorization"] == f"Bearer {KEY}"
    assert body["system"] == "Be brief."
    assert body["tools"][0]["input_schema"] == TOOL["function"]["parameters"]
    assert body["output_config"] == {"effort": "low"}
    assert body["fallbacks"] == "default"
    # Claude refuses these.
    assert not {"temperature", "tool_choice", "thinking"} & body.keys()


def test_the_key_is_checked_once_without_a_paid_request(server: Server) -> None:
    client = brain(server)
    client.step([{"role": "user", "content": "a"}], [])
    client.step([{"role": "user", "content": "b"}], [])
    paths = [path for path, *_ in server.sent]
    assert paths == ["/v1/models/claude-opus-5-6", "/v1/messages", "/v1/messages"]


def test_haiku_is_asked_without_a_fallback(server: Server) -> None:
    brain(server, model="claude-haiku-5-5").step([{"role": "user", "content": "a"}], [])
    assert "fallbacks" not in server.sent[-1][1]


@pytest.mark.parametrize("stop", ["max_tokens", "schema_enforcement_failed"])
def test_a_call_that_was_cut_off_never_runs(server: Server, stop: str) -> None:
    server.stop = stop
    server.content = [{"type": "tool_use", "id": "t1", "name": "click", "input": {}}]
    with pytest.raises(ProviderError) as error:
        brain(server).step([{"role": "user", "content": "a"}], [TOOL])
    assert error.value.kind == "invalid"


def test_a_refusal_is_said(server: Server) -> None:
    server.stop, server.content = "refusal", []
    with pytest.raises(ProviderError, match="declined"):
        brain(server).step([{"role": "user", "content": "a"}], [])


@pytest.mark.parametrize(
    ("status", "text", "expected"),
    [
        (401, "invalid x-api-key", "rejected the API key"),
        (400, "Your credit balance is too low", "no credit"),
        (404, "model: x", "does not offer"),
        (429, f"slow down {KEY}", "limit"),
        (529, "Overloaded", "overloaded"),
        (403, "no", "HTTP 403"),
    ],
)
def test_errors_say_what_to_do_without_the_key(
    server: Server, status: int, text: str, expected: str
) -> None:
    server.failure = (status, text)
    with pytest.raises(ProviderError, match=expected) as error:
        brain(server).step([{"role": "user", "content": "a"}], [])
    assert error.value.fix
    assert KEY not in str(error.value) + error.value.fix


def test_eyes_answer_in_pixels_of_the_picture(server: Server) -> None:
    from ydev_pilot.grounding.grounder import VLMLocator, adapter_for

    settings = hosted_config("claude")["eyes"]
    server.content = [{"type": "text", "text": '{"x": 192, "y": 600}'}]
    locator = VLMLocator(brain(server, "eyes"), adapter_for(settings["adapter"]))
    # Twice as large as what is sent, so the place has to be scaled back.
    shot = Shot(Image.new("RGB", (3840, 2400)), 0, (100, 50), 1.0)
    point = locator.locate(shot, "Save")
    assert point.found
    assert (point.x, point.y) == (100 + 384, 50 + 1200)
    body = server.sent[-1][1]
    assert "1920 pixels wide and 1200 pixels high" in body["messages"][0]["content"][1]["text"]
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert "1000" not in json.dumps(body["output_config"])
