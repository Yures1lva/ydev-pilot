from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import tomllib
from typer.testing import CliRunner

from ydev_pilot import cli, report
from ydev_pilot import config as config_module
from ydev_pilot.config import hosted_config, redact_secrets, require_hosted_consent
from ydev_pilot.providers import OpenAICompatBrain, ProviderError, make_brain, openai_compat


def test_hosted_setup_writes_variable_name_without_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "config.toml"
    secret = "hf-test-secret-value"
    monkeypatch.setattr(config_module, "config_path", lambda: path)
    monkeypatch.setenv("HF_TOKEN", secret)

    result = CliRunner().invoke(cli.app, ["setup", "--hosted", "hf", "--yes"])

    assert result.exit_code == 0, result.output
    stored = tomllib.loads(path.read_text(encoding="utf-8"))
    assert stored["hosted"] == "hf"
    assert stored["hosted_consent"] is True
    assert stored["brain"]["api_key_env"] == "HF_TOKEN"
    assert stored["eyes"]["api_key_env"] == "HF_TOKEN"
    assert stored["decider"]["api_key_env"] == "HF_TOKEN"
    assert secret not in path.read_text(encoding="utf-8")
    assert secret not in result.output


def test_hosted_setup_requires_yes_or_interactive_consent(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_module, "config_path", lambda: path)

    refused = CliRunner().invoke(cli.app, ["setup", "--hosted", "ollama"], input="n\n")
    assert refused.exit_code == 1
    assert not path.exists()

    accepted = CliRunner().invoke(cli.app, ["setup", "--hosted", "ollama"], input="y\n")
    assert accepted.exit_code == 0, accepted.output
    assert tomllib.loads(path.read_text(encoding="utf-8"))["hosted"] == "ollama"


def test_hosted_presets_cover_all_model_roles() -> None:
    hf = hosted_config("hf")
    ollama = hosted_config("ollama")

    for role in ("brain", "eyes", "decider"):
        assert hf[role]["base_url"] == "https://router.huggingface.co/v1"
        assert hf[role]["api_key_env"] == "HF_TOKEN"
        assert ollama[role]["base_url"] == "https://ollama.com/v1"
        assert ollama[role]["api_key_env"] == "OLLAMA_API_KEY"
    assert hf["eyes"]["adapter"] == "generic-json"
    assert ollama["eyes"]["adapter"] == "generic-json"
    assert {ollama[role]["model"] for role in ("brain", "eyes", "decider")} == {"gemma4:31b"}


def test_make_brain_resolves_env_key_without_exposing_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    secret = "hosted-test-key-123"
    monkeypatch.setenv("TEST_HOSTED_KEY", secret)
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("authorization"))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    brain = make_brain(
        {
            "runtime": "openai",
            "base_url": "https://api.example.test/v1",
            "api_key_env": "TEST_HOSTED_KEY",
            "model": "test-model",
        },
        transport=httpx.MockTransport(handler),
    )
    assert isinstance(brain, OpenAICompatBrain)
    assert brain.step([{"role": "user", "content": "Hi"}], []).content == "ok"
    assert seen == [f"Bearer {secret}", f"Bearer {secret}"]


def test_missing_env_names_variable_in_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MISSING_HOSTED_KEY", raising=False)

    with pytest.raises(ProviderError) as error:
        make_brain(
            {
                "runtime": "openai",
                "base_url": "https://api.example.test/v1",
                "api_key_env": "MISSING_HOSTED_KEY",
                "model": "test-model",
            }
        )

    assert "MISSING_HOSTED_KEY" in str(error.value)
    assert "\n" not in str(error.value)


def test_config_provider_errors_and_logs_redact_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    secret = "hosted-secret-that-must-disappear"
    monkeypatch.setenv("TEST_REDACT_KEY", secret)
    raw = {
        "brain": {
            "runtime": "openai",
            "base_url": "https://api.example.test/v1",
            "api_key": secret,
            "api_key_env": "TEST_REDACT_KEY",
            "model": "test-model",
        }
    }
    assert redact_secrets(raw)["brain"]["api_key"] == "***"

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": f"upstream echoed {secret}"}})

    brain = make_brain(raw["brain"], transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as error:
        brain.step([{"role": "user", "content": "Hi"}], [])
    assert secret not in str(error.value)

    path = tmp_path / "last-run.log"
    log = report.RunLog(path, "test", raw)
    log.write(f"provider echoed {secret}")
    assert secret not in path.read_text(encoding="utf-8")


def test_config_show_and_do_banner_do_not_print_key(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "hosted-output-secret"
    config = hosted_config("hf")
    config["brain"]["api_key"] = secret
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setattr(cli, "_run_task", lambda *args, **kwargs: False)

    shown = CliRunner().invoke(cli.app, ["config", "show"])
    run = CliRunner().invoke(cli.app, ["do", "Click Save"])

    assert shown.exit_code == 0, shown.output
    assert secret not in shown.output
    assert 'api_key = "***"' in shown.output
    assert run.exit_code == 0, run.output
    assert run.output.splitlines()[0] == (
        "hosted test mode: only the window you allow goes to router.huggingface.co; "
        "the aim of Ydev Pilot is fully local"
    )
    assert secret not in run.output


def test_consent_gate_accepts_saved_or_environment_consent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = hosted_config("hf")
    config.pop("hosted_consent")
    monkeypatch.delenv("YDEV_PILOT_HOSTED_CONSENT", raising=False)

    with pytest.raises(ValueError, match="YDEV_PILOT_HOSTED_CONSENT=1") as error:
        require_hosted_consent(config)
    assert "\n" not in str(error.value)

    monkeypatch.setenv("YDEV_PILOT_HOSTED_CONSENT", "1")
    require_hosted_consent(config)
    require_hosted_consent({**config, "hosted_consent": True})


def test_doctor_reports_hosted_mode_and_host(monkeypatch: pytest.MonkeyPatch) -> None:
    config = hosted_config("ollama")
    monkeypatch.setattr(cli, "load_config", lambda: config)
    monkeypatch.setattr(cli, "_system_checks", lambda: iter(()))
    monkeypatch.setattr(cli, "_overlay_check", lambda: cli.Check("Overlay", "ok", "fake"))
    monkeypatch.setattr(cli, "_runtime_checks", lambda config, quick: iter(()))
    monkeypatch.setattr(cli, "prove", lambda runtime, models: iter(()))
    monkeypatch.setattr(cli.api, "Runtime", lambda config: SimpleNamespace(bus=SimpleNamespace()))
    monkeypatch.setattr(cli, "print_events", lambda *args, **kwargs: None)

    checks = list(cli.doctor_checks(quick=True))

    hosted = next(check for check in checks if check.name == "Hosted test mode")
    assert hosted.status == "note"
    assert hosted.detail == "ollama at ollama.com"


def gemini(handler, monkeypatch: pytest.MonkeyPatch) -> OpenAICompatBrain:
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-test-secret")
    settings = hosted_config("gemini")["eyes"]
    return make_brain(settings, role="eyes", transport=httpx.MockTransport(handler))


def test_gemini_gets_only_fields_it_knows_and_room_to_reason(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"x": 1}'}}]})

    brain = gemini(handler, monkeypatch)
    assert brain.first_token([{"role": "user", "content": "Hi"}]) == {}
    assert not seen  # it has no use for a request
    reply = brain.step([{"role": "user", "content": "Hi"}], [], schema={}, max_tokens=128)

    assert reply.content == '{"x": 1}'
    assert str(seen[-1].url) == (
        "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
    )
    body = json.loads(seen[-1].content)
    assert body["reasoning_effort"] == "low" and body["max_tokens"] == 128 + 2048
    assert not {"enable_thinking", "chat_template_kwargs"} & body.keys()


@pytest.mark.parametrize(
    ("status", "message", "said"),
    [
        (400, "API key not valid. Please pass a valid API key.", "rejected the API key"),
        (429, "You exceeded your current quota for this model.", "is used up for now"),
    ],
)
def test_gemini_errors_say_what_to_do(
    monkeypatch: pytest.MonkeyPatch, status: int, message: str, said: str
) -> None:
    body = [{"error": {"message": f"{message} gemini-test-secret"}}]
    brain = gemini(lambda _request: httpx.Response(status, json=body), monkeypatch)
    with pytest.raises(ProviderError, match=said) as error:
        brain.step([{"role": "user", "content": "Hi"}], [])
    assert "gemini-test-secret" not in str(error.value)


@pytest.mark.parametrize(("full", "works"), [(2, True), (9, False)])
def test_an_overloaded_service_gets_a_few_more_tries(
    monkeypatch: pytest.MonkeyPatch, full: int, works: bool
) -> None:
    slept: list[float] = []
    monkeypatch.setattr(openai_compat.time, "sleep", slept.append)
    answers = [503] * full + [200] * 9

    def handler(_request: httpx.Request) -> httpx.Response:
        if answers.pop(0) == 503:
            return httpx.Response(503, json=[{"error": {"message": "high demand"}}])
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    brain = gemini(handler, monkeypatch)
    if works:
        assert brain.step([{"role": "user", "content": "Hi"}], []).content == "ok"
        assert slept == [1.0, 3.0]
        return
    with pytest.raises(ProviderError, match="overloaded"):
        brain.step([{"role": "user", "content": "Hi"}], [])
    assert slept == [1.0, 3.0, 6.0]


@pytest.mark.parametrize(
    ("said", "waited"),
    [("Please retry in 7.6257s.", [8.1257]), ("Please retry in 4000s.", []), ("No quota.", [])],
)
def test_a_limit_per_minute_is_waited_out_and_a_long_one_is_told(
    monkeypatch: pytest.MonkeyPatch, said: str, waited: list[float]
) -> None:
    slept: list[float] = []
    monkeypatch.setattr(openai_compat.time, "sleep", slept.append)
    refused = iter([True])

    def handler(_request: httpx.Request) -> httpx.Response:
        if next(refused, not waited):
            return httpx.Response(429, json=[{"error": {"message": said}}])
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    brain = gemini(handler, monkeypatch)
    events: list[dict[str, object]] = []
    brain._on_event = events.append
    if waited:
        assert brain.step([{"role": "user", "content": "Hi"}], []).content == "ok"
    else:
        with pytest.raises(ProviderError, match="is used up for now"):
            brain.step([{"role": "user", "content": "Hi"}], [])
    assert slept == pytest.approx(waited)
    assert [event["phase"] for event in events if event["phase"] == "limit"] == ["limit"][
        : len(waited)
    ]


def test_openai_preset_turns_reasoning_off_so_tools_work() -> None:
    config = hosted_config("openai")
    assert config["planner"] == "llm"
    assert config["brain"]["reasoning_effort"] == "none"
    assert config["brain"]["api_key_keychain"] == "Ydev Pilot OpenAI"
    assert hosted_config("claude")["eyes"]["adapter"] == "pixels"


def test_newer_openai_models_get_the_fields_they_know(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-only-0123456789")
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        if "max_tokens" in body:
            text = "Unsupported parameter: 'max_tokens'. Use 'max_completion_tokens' instead."
        elif "temperature" in body:
            text = "Unsupported value: 'temperature' does not support 0 with this model."
        else:
            message = {"role": "assistant", "content": "ok"}
            return httpx.Response(200, json={"choices": [{"message": message}]})
        return httpx.Response(400, json={"error": {"message": text}})

    client = make_brain(hosted_config("openai")["brain"], transport=httpx.MockTransport(handler))
    assert client.step([{"role": "user", "content": "a"}], [], max_tokens=8).content == "ok"
    refused = len(seen)
    client.step([{"role": "user", "content": "b"}], [], max_tokens=8)
    assert len(seen) == refused + 1  # it asks right from then on
    assert seen[-1]["max_completion_tokens"] == 8
    assert seen[-1]["reasoning_effort"] == "none"
