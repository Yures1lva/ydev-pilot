"""The Gemini trial sends only its own drawing, checked against a server that acts like Gemini."""

import base64
import importlib.util
import io
import json
from pathlib import Path

import httpx
import pytest
from PIL import Image

from ydev_pilot.config import hosted_config
from ydev_pilot.providers import make_brain, openai_compat

SCRIPT = Path(__file__).parents[1] / "scripts" / "teste_gemini.py"


@pytest.fixture
def trial():
    spec = importlib.util.spec_from_file_location("teste_gemini", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("sees", [True, False])
def test_the_whole_trial(trial, tmp_path, monkeypatch, capsys, sees: bool) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "trial-secret-key")
    known = {"model", "messages", "temperature", "max_tokens", "reasoning_effort", "tools",
             "tool_choice", "response_format"}  # fmt: skip
    pictures, waits, limited = [], [], []

    def answer(message: dict) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": message}]})

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if unknown := body.keys() - known:
            text = f'Invalid JSON payload received. Unknown name "{unknown.pop()}"'
            return httpx.Response(400, json=[{"error": {"message": text}}])
        if body["reasoning_effort"] == "none" or body["max_tokens"] < 1000:
            return httpx.Response(400, json=[{"error": {"message": "invalid argument"}}])
        if body.get("tools"):
            call = {"name": "click", "arguments": '{"target": "Enviar"}'}
            return answer({"tool_calls": [{"id": "1", "function": call}]})
        content = body["messages"][-1]["content"]
        if isinstance(content, list):
            if not limited:  # the free tier says no once
                limited.append(1)
                return httpx.Response(429, json=[{"error": {"message": "quota"}}])
            data = content[0]["image_url"]["url"].partition(",")[2]
            pictures.append(Image.open(io.BytesIO(base64.b64decode(data))).convert("RGB"))
            wanted = content[1]["text"]
            name = next(n for ask, n in trial.PEDIDOS.items() if ask in wanted)
            x0, y0, x1, y1 = trial.BOTOES[name]
            point = {"x": round((x0 + x1) / 2 / 1.28), "y": round((y0 + y1) / 2 / 0.8)}
            return answer({"content": json.dumps(point if sees else {"x": 500, "y": 500})})
        if "response_format" in body:
            line = next(x for x in content.splitlines() if "Send the message now" in x)
            enum = body["response_format"]["json_schema"]["schema"]["properties"]["answer"]["enum"]
            symbol = next(s for s in enum if line.strip().lstrip("-( ").startswith(s))
            return answer({"content": json.dumps({"answer": symbol})})
        return answer({"content": "Hi"})

    ia = make_brain(
        hosted_config("gemini")["eyes"], role="eyes", transport=httpx.MockTransport(handler)
    )
    assert trial.testar(ia, tmp_path, waits.append) is sees
    assert waits == [trial.ESPERA]
    drawn = trial.desenhar()
    assert len(pictures) == 4
    for picture in pictures:
        assert picture.size == drawn.size and picture.tobytes() == drawn.tobytes()
    said = capsys.readouterr().out + (tmp_path / "teste-gemini.txt").read_text(encoding="utf-8")
    assert ("6 de 6 certos" if sees else "2 de 6 certos") in said
    assert "trial-secret-key" not in said


def test_an_overloaded_model_is_replaced_and_a_bad_key_is_not(trial, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "trial-secret-key")
    monkeypatch.setattr(openai_compat, "BUSY_WAITS", ())  # as in rodar
    settings = hosted_config("gemini")["eyes"]
    asked, waits, tested = [], [], []

    def create(model: str, status: int = 503, text: str = "high demand"):
        def handler(request: httpx.Request) -> httpx.Response:
            asked.append(model)
            return httpx.Response(status, json=[{"error": {"message": text}}])

        transport = httpx.MockTransport(handler)
        return make_brain({**settings, "model": model}, role="eyes", transport=transport)

    with pytest.raises(trial.ProviderError, match="overloaded"):
        trial.testar_modelos(create, ["a", "b"], tmp_path, waits.append)
    assert asked == ["a"] * 2 + ["b"] * 2 and waits == [10] * 2
    assert trial.cheio(trial.ProviderError("Waited longer than 40 seconds.", "timeout"))

    asked.clear()
    bad = lambda model: create(model, 400, "API key not valid.")  # noqa: E731
    with pytest.raises(trial.ProviderError, match="rejected the API key"):
        trial.testar_modelos(bad, ["a", "b"], tmp_path, waits.append)
    assert asked == ["a"]

    def fake(ia, _folder, _pause) -> bool:
        tested.append(ia.model)
        if ia.model == "a":
            raise trial.ProviderError(trial.CHEIO)
        return True

    monkeypatch.setattr(trial, "testar", fake)
    assert trial.testar_modelos(create, ["a", "b", "c"], tmp_path) and tested == ["a", "b"]
