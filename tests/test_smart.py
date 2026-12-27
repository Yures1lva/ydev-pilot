"""By default Ydev Pilot works alone and asks only where it matters."""

import pytest

from test_only_window import Remote, ask, nothing_leaked, start  # noqa: F401, I001
from ydev_pilot.agent.targets import same_name
from ydev_pilot.questions import localized


@pytest.fixture
def alone(start):  # noqa: F811
    return lambda brain: start(brain, approve_all=False)


def test_one_card_for_a_program_and_none_for_its_buttons(alone) -> None:
    clicks = [("click", {"target": "Seven"})] * 3
    brain = Remote(*clicks, ("done", {"summary": "ok"}), *clicks, ("done", {"summary": "ok"}))
    desk = alone(brain)
    result, asked = ask("type three sevens in Calculator")
    assert result["ok"], result
    assert desk.pane(1).typed == "777"
    assert asked == ["Show Calculator to Google until Ydev Pilot closes?"]
    result, asked = ask("type three sevens in Calculator again")
    assert result["ok"] and asked == []
    nothing_leaked(brain)


def test_deleting_still_asks(alone) -> None:
    desk = alone(Remote(("click", {"target": "Delete all"})))
    pressed: list[int] = []
    desk.pane(1).button("Delete all", lambda: pressed.append(1))
    result, asked = ask("clean up Calculator", lambda prompt: "Delete" not in prompt)
    assert not result["ok"] and not pressed
    assert len(asked) == 2 and "Delete all" in asked[1]


def test_a_password_manager_is_asked_for_every_time(alone) -> None:
    done = ("done", {"summary": "ok"})
    desk = alone(Remote(done, done))
    desk.pane(1).app = "1Password"
    for _ in range(2):
        _, asked = ask("look at 1Password")
        assert asked[:1] and "until" not in asked[0]


def test_the_cards_are_in_portuguese() -> None:
    assert localized("Show Calculadora to Google until Ydev Pilot closes?", "pt-BR") == (
        "Mostrar Calculadora para Google até fechar o Ydev Pilot?"
    )
    assert localized("Let Claude use this computer until Ydev Pilot closes?", "pt-BR") == (
        "Deixar Claude usar este computador até fechar o Ydev Pilot?"
    )


@pytest.mark.parametrize(
    ("sign", "name"),
    [("+", "Adicionar"), ("-", "Subtrair"), ("×", "Multiplicar"), ("*", "Multiplicar"),
     ("÷", "Dividir"), ("/", "Dividir"), ("=", "Igual a"), ("%", "Por cento"),
     ("C", "Limpar"), ("AC", "Limpar Tudo")],
)  # fmt: skip
def test_the_signs_find_the_buttons_of_the_portuguese_calculator(sign: str, name: str) -> None:
    assert same_name(sign, name)


def test_c_is_not_ac() -> None:
    assert not same_name("C", "Limpar Tudo")
    assert not same_name("AC", "Limpar")
