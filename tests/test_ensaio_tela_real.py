"""The rehearsal sends one window after a yes, and has no way to click."""

import json
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from PIL import Image

from ydev_pilot.config import hosted_config
from ydev_pilot.interfaces import Shot
from ydev_pilot.perception.windows import Window
from ydev_pilot.providers import make_brain

SCRIPTS = Path(__file__).parents[1] / "scripts"


@pytest.fixture
def rehearsal(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    import ensaio_tela_real

    yield ensaio_tela_real
    for name in ("ensaio_tela_real", "teste_gemini"):
        sys.modules.pop(name, None)


def test_it_never_loads_the_mouse_or_the_keyboard() -> None:
    code = (
        f"import sys; sys.path.insert(0, {str(SCRIPTS)!r}); import ensaio_tela_real; "
        "print([m for m in sys.modules if m.startswith('pynput') or m == "
        "'ydev_pilot.actions.input'])"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert done.stdout.strip() == "[]"


def test_it_finds_only_the_chosen_app(rehearsal) -> None:
    windows = [Window(1, app="Mail"), Window(2, app="Calculator", own=True),
               Window(3, app="Calculadora")]  # fmt: skip
    assert rehearsal.achar(windows, "Calculadora").id == 3
    assert rehearsal.achar(windows[:2], "Calculadora") is None


def test_the_plan_is_marked_and_the_places_are_on_the_desktop(
    rehearsal, tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "rehearsal-secret-key")

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body.get("tools"):
            call = {"name": "plan", "arguments": '{"clicks": ["7 button", "+ button"]}'}
            message = {"tool_calls": [{"id": "1", "function": call}]}
        else:
            text = json.dumps(body["messages"])
            message = {"content": '{"x": 500, "y": 250}' if "7 button" in text
                       else '{"not_found": true}'}  # fmt: skip
        return httpx.Response(200, json={"choices": [{"message": message}]})

    ia = make_brain(
        hosted_config("gemini")["eyes"], role="eyes", transport=httpx.MockTransport(handler)
    )
    # A window at 100,200 that is 200x400 points, on a Retina screen.
    shot = Shot(Image.new("RGB", (400, 800), "white"), 1, (200, 400), 2.0)
    assert rehearsal.ensaiar(ia, shot, "Some 7 mais 8", tmp_path, lambda _: None) is False
    said = (tmp_path / "ensaio.txt").read_text(encoding="utf-8")
    assert "1. 7 button: na posição 200,300" in said and "2. + button: não achou" in said
    assert "Nada foi clicado" in said
    marked = Image.open(tmp_path / "ensaio-marcado.png")
    assert marked.getpixel((200, 200)) == (220, 38, 38)
    assert "rehearsal-secret-key" not in said + capsys.readouterr().out


@pytest.mark.parametrize("answer", ["", "n", "s"])
def test_nothing_is_sent_before_a_yes(rehearsal, tmp_path, monkeypatch, answer: str) -> None:
    answers, sent = iter(["", answer]), []
    source = type("Windows", (), {"windows": lambda self: [Window(3, app="Calculadora")]})
    shot = Shot(Image.new("RGB", (40, 80)), 1, (0, 0), 1.0)
    monkeypatch.setattr("builtins.input", lambda _="": next(answers))
    monkeypatch.setattr(sys, "argv", ["ensaio"])
    monkeypatch.setattr(rehearsal, "pode_ver_a_tela", lambda: True)
    monkeypatch.setattr(rehearsal, "make_windows", source)
    monkeypatch.setattr(rehearsal, "fotografar", lambda _window: shot)
    monkeypatch.setattr(rehearsal, "PASTA", tmp_path)
    monkeypatch.setattr(rehearsal.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(rehearsal, "rodar", lambda *a: sent.append(1) or True)
    with pytest.raises(SystemExit):
        rehearsal.main()
    assert bool(sent) is (answer == "s")
    assert (tmp_path / "ensaio-foto.png").exists() is (answer == "s")
