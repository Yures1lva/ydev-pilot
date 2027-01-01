"""Decide what kind of help a request wants, before anything on the screen is read."""

import re

from ydev_pilot import ledger
from ydev_pilot.agent.commands import parse
from ydev_pilot.agent.followup import follow_up
from ydev_pilot.agent.sums import spoken_sum
from ydev_pilot.decide.log import DecisionLog
from ydev_pilot.decide.types import Decider, Question
from ydev_pilot.events import EventBus
from ydev_pilot.voice.commands import QUESTION_MARKS, _words

INTENTS = {
    "act": "carry out the request on the screen",
    "show": "point at what to use without input",
    "answer": "answer with a short reply",
    "ask": "ask the user one clarifying question",
}


def _set(words: str) -> frozenset[str]:
    return frozenset(words.split())


# Portuguese orders that need no model to be told from a question. All without accents.
_BEFORE = _set("por favor ei oi ydev pilot agora entao ai olha")
#: These can only mean the computer.
_ORDERS = _set(
    "abre abra abrir clica clique clicar digita digite digitar aperta aperte apertar "
    "pressiona pressione fecha feche fechar minimiza minimize maximiza maximize "
    "rola role rolar arrasta arraste seleciona selecione"
)
#: These can want an answer as well, so the program has to be named.
_SUMS = _set("calcula calcule calcular soma some somar faz faca fazer")
_TEXTS = _set("escreve escreva escrever pesquisa pesquise pesquisar procura procure")
_PROGRAMS = _set("notas bloco navegador safari chrome firefox word excel finder google")
#: With one of these the request can be a question or can forbid something.
_DOUBT = _set(
    "como onde quando qual quais quanto quanta quantos quantas quem que porque nao nunca "
    "explica explique ensina ensine significa"
)


#: "Como eu pedi, abre o Notas" is an order, and "como salvo? me mostra" wants to be shown.
_NOT_HOW = _set(
    "pedi falei disse mandei combinado sempre antes ontem mostra mostre mostrar aponta aponte "
    "onde mim"
)


def asks_how(request: str) -> bool:
    """Whether the request only asks how something is done. In doubt it is False."""
    words = _after_greeting(request)
    # A comma or a second sentence can bring an order after the question.
    question = request.casefold().partition("como")[2].rstrip("?!. ")
    one = not any(mark in question for mark in ",;.?!")
    return len(words) > 1 and words[0] == "como" and one and not _NOT_HOW & set(words)


_ASKS = _set(
    "qual quais quanto quanta quantos quantas quem o tem ha esta what which who is are how"
)
_SCREEN = re.compile(
    r"\b(?:n?ess[ae]|n?est[ae]|d?ess[ae]|d?est[ae]|na|da|this|the|on) "
    r"(?:tela|pagina|janela|aba|screen|page|window|tab)\b"
    r"|\b(?:n?ess[ae]|n?est[ae]|d?ess[ae]|d?est[ae]|this) "
    r"(?:nota|texto|documento|planilha|pasta|conversa|note|text|document|sheet|folder|chat)\b"
    r"|\b(?:escrito|aberto|selecionado|marcado) aqui\b"
)


def about_screen(request: str) -> bool:
    """Whether this only asks what the screen shows, so it has to be seen. In doubt it is False."""
    words = _after_greeting(request)
    asks = any(mark in request for mark in QUESTION_MARKS) and words[:1] != ["como"]
    return asks and bool(words) and words[0] in _ASKS and bool(_SCREEN.search(" ".join(words)))


def forbids(request: str) -> bool:
    """Whether the request starts with a no, so that nothing may be done for it."""
    return _after_greeting(request)[:1] in (["nao"], ["nunca"])


def _after_greeting(request: str) -> list[str]:
    words = list(_words(request))
    while words and words[0] in _BEFORE:
        words.pop(0)
    return words


def clear_order(request: str) -> bool:
    """Whether the request starts with an order for the computer. In doubt it is False."""
    words = _after_greeting(request)
    if any(mark in request for mark in QUESTION_MARKS) or _DOUBT & set(words):
        return False
    if len(words) < 2:
        return False
    first, rest = words[0], words[1:]
    if first in _ORDERS:
        return True
    places = {
        after
        for before, after in zip(rest, rest[1:], strict=False)
        if before in {"no", "na", "nas", "nos"}
    }
    return (first in _SUMS and "calculadora" in places) or (
        first in _TEXTS and bool(places & _PROGRAMS)
    )


def route(
    request: str,
    context: str,
    decider: Decider,
    bus: EventBus,
    *,
    can_answer: bool = True,
    blind: bool = False,
    decision_log: DecisionLog | None = None,
) -> str:
    """Return act, show, answer or ask. The instant parser decides alone when it can.

    blind tells that a plain answer comes from a model that gets nothing of the screen.
    """
    with ledger.span("route"):
        return _route(request, context, decider, bus, can_answer, blind, decision_log)


def _route(
    request: str,
    context: str,
    decider: Decider,
    bus: EventBus,
    can_answer: bool,
    blind: bool,
    decision_log: DecisionLog | None,
) -> str:
    no = forbids(request)
    if no and set(_after_greeting(request)[1:2]) & (_ORDERS | _SUMS | _TEXTS):
        return "ask"
    if not no and (steps := follow_up(request) or parse(request)):
        return "show" if all(step.action == "point" for step in steps) else "act"
    if clear_order(request) or spoken_sum(request):
        return "act"
    if can_answer and asks_how(request):
        return "answer"
    if can_answer and blind and about_screen(request):
        # A plain answer comes from a model that sees nothing. This way it may see one window,
        # after the same permission as for a task, and it has no tool to change anything.
        return "show"
    intents = {
        name: text
        for name, text in INTENTS.items()
        if (can_answer or name != "answer") and not (no and name == "act")
    }
    state: dict[str, object] = {"request": request}
    if context:
        state["conversation"] = context
    question = Question(type="choice", criteria=intents, abstain=False)
    with ledger.span("decide", tag="route"):
        decision = decider.decide(state, {"intent": question})
    if decision_log is not None:
        decision_log.write("intent", "choice", decision, 0)
    field = decision.fields["intent"]
    bus.emit(
        "decision",
        question="intent",
        options=[
            {"value": name, "text": text, "probability": field.probs.get(name, 0.0)}
            for name, text in intents.items()
        ],
        chosen=field.value,
        confidence=field.confidence,
        calibrated=decision.calibrated,
    )
    return field.value
