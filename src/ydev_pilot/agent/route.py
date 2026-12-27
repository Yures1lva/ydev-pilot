"""Decide what kind of help a request wants, before anything on the screen is read."""

from ydev_pilot import ledger
from ydev_pilot.agent.commands import parse
from ydev_pilot.agent.followup import follow_up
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


def clear_order(request: str) -> bool:
    """Whether the request starts with an order for the computer. In doubt it is False."""
    words = list(_words(request))
    if any(mark in request for mark in QUESTION_MARKS) or _DOUBT & set(words):
        return False
    while words and words[0] in _BEFORE:
        words.pop(0)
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
    decision_log: DecisionLog | None = None,
) -> str:
    """Return act, show, answer or ask. The instant parser decides alone when it can."""
    with ledger.span("route"):
        return _route(request, context, decider, bus, can_answer, decision_log)


def _route(
    request: str,
    context: str,
    decider: Decider,
    bus: EventBus,
    can_answer: bool,
    decision_log: DecisionLog | None,
) -> str:
    if steps := follow_up(request) or parse(request):
        return "show" if all(step.action == "point" for step in steps) else "act"
    if clear_order(request):
        return "act"
    intents = {
        name: text for name, text in INTENTS.items() if can_answer or name != "answer"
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
