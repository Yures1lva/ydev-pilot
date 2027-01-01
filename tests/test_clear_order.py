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
        self.choices: set[str] = set()

    def decide(self, _: Any, questions: Any) -> Any:
        self.asked += 1
        self.choices = set(questions["intent"].criteria)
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
        "Como eu pedi, abre o Notas",
        "como eu pedi abre o Notas",
        "Como salvo o arquivo? Me mostra",
        "Como abre a calculadora? Abre pra mim",
        "Abre a calculadora?",
        "Onde eu clico para salvar",
        "Quanto é 15 + 25",
        "Calcula 15 + 25",
        "Calcula quanto dá 15 + 25 na calculadora",
        "Escreve um poema sobre o mar",
        "Escreve um e-mail pedindo férias",
        "Faz um resumo do que está no Chrome",
        "Faz um resumo da tela",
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


@pytest.mark.parametrize(
    "request_text",
    ["Como abre a calculadora?", "como abre a calculadora", "Ei, como eu fecho a janela?"],
)
def test_asking_how_never_acts(request_text: str) -> None:
    decider = Decider("act")
    assert route(request_text, "", decider, EventBus()) == "answer"
    assert decider.asked == 0


def test_asking_how_without_a_model_for_answers_is_left_to_the_decider() -> None:
    decider = Decider("show")
    assert route("Como abre a calculadora?", "", decider, EventBus(), can_answer=False) == "show"


@pytest.mark.parametrize(
    "request_text",
    ["Não abre o Notas", "não clica em Salvar", "Por favor, não feche a janela", "Nunca abra isso"],
)
def test_a_forbidden_order_is_asked_about_and_never_done(request_text: str) -> None:
    decider = Decider("act")
    assert route(request_text, "", decider, EventBus()) == "ask"
    assert decider.asked == 0


def test_the_model_cannot_choose_to_act_after_a_no() -> None:
    decider = Decider("answer")
    assert route("Não consigo salvar o arquivo", "", decider, EventBus()) == "answer"
    assert decider.choices == {"show", "answer", "ask"}
    route("Arruma isso aqui", "", decider, EventBus())
    assert "act" in decider.choices


@pytest.mark.parametrize(
    ("request_text", "text"),
    [
        ("escreve na mensagem: oi", None),
        ("escreve embaixo do título: comprar pão", None),
        ("escreve logo abaixo da lista comprar pão", None),
        ("type below the title: buy milk", None),
        ("escreve depois eu vejo", "depois eu vejo"),
        ("escreve oi mas não envia", None),
        ("escreve oi. Não manda ainda", None),
        ("escreve oi sem enviar", None),
        ("escreve oi e envia", None),
        ("type hi but do not send it", None),
        ("escreve oi, tudo bem?", "oi, tudo bem?"),
        ("escreve Nota: comprar pão", "Nota: comprar pão"),
        ("escreve: compre pão. Mas não envia o pacote", "compre pão. Mas não envia o pacote"),
        ("escreve você manda", "você manda"),
    ],
)
def test_an_order_inside_a_text_is_not_typed(request_text: str, text: str | None) -> None:
    steps = parse(request_text)
    assert (steps[0].text if steps else None) == text


@pytest.mark.parametrize(
    ("request_text", "looks"),
    [
        ("qual cidade está escolhida nessa página?", True),
        ("O que tem na tela?", True),
        ("What is on this page?", True),
        ("o que está escrito nessa nota?", True),
        ("O que está escrito aqui?", True),
        ("Quanto custa a nota fiscal?", False),
        ("Tem farmácia por aqui?", False),
        ("Quem descobriu o Brasil?", False),
        ("Como salvo essa página?", False),
        ("Ela apaga essa página?", False),
        ("Qual a tela do iPhone 15?", False),
        ("o que tem nessa página", False),
    ],
)
def test_a_question_about_the_screen_gets_to_see_it(request_text: str, looks: bool) -> None:
    decider = Decider("answer")
    assert route(request_text, "", decider, EventBus(), blind=True) == (
        "show" if looks else "answer"
    )
    assert route(request_text, "", decider, EventBus()) == "answer"
