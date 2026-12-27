"""A clear order starts at once. Everything that could be a question still goes to the model."""

from types import SimpleNamespace
from typing import Any

import pytest

from ydev_pilot.agent.commands import parse
from ydev_pilot.agent.route import clear_order, route
from ydev_pilot.events import EventBus


class Decider:
    def __init__(self, says: str) -> None:
        self.says, self.asked = says, 0

    def decide(self, *_: Any) -> Any:
        self.asked += 1
        field = SimpleNamespace(value=self.says, probs={}, confidence=1.0)
        return SimpleNamespace(fields={"intent": field}, calibrated=False)


@pytest.mark.parametrize(
    "request_text",
    [
        "Calcula 15 + 25 na calculadora",
        "Calcule 50 + 30 aí na calculadora agora pai",
        "Faça 15 + 20 na calculadora",
        "Por favor, abre o Notas",
        "Abra o Finder e depois a pasta Downloads",
        "clica no botão Salvar",
        "Feche a janela",
        "Escreve bom dia no Notas",
        "Pesquisa previsão do tempo no Safari",
    ],
)
def test_a_clear_order_asks_no_model(request_text: str) -> None:
    decider = Decider("answer")
    assert route(request_text, "", decider, EventBus()) == "act"
    assert decider.asked == 0


@pytest.mark.parametrize(
    "request_text",
    [
        "Como abre a calculadora?",
        "como abre a calculadora",
        "Abre a calculadora?",
        "Onde eu clico para salvar",
        "Quanto é 15 + 25",
        "Calcula 15 + 25",
        "Calcula quanto dá 15 + 25 na calculadora",
        "Escreve um poema sobre o mar",
        "Escreve um e-mail pedindo férias",
        "Faz um resumo do que está no Chrome",
        "Faz um resumo da tela",
        "Não abre o Notas",
        "Abre o Notas mas não apaga nada",
        "Mostra onde fica o botão Salvar",
        "Abre",
        "Procura um presente para minha mãe",
        "",
    ],
)
def test_a_doubtful_request_goes_to_the_model(request_text: str) -> None:
    assert not clear_order(request_text)
    decider = Decider("answer")
    if request_text and not parse(request_text):  # the older parser reads some of them itself
        assert route(request_text, "", decider, EventBus()) == "answer"
        assert decider.asked == 1
