"""Why a step stopped and what helps, in the language of the person.

The assistants get English texts. A cause that is not known here keeps its own text, never a guess.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from ydev_pilot.agent import result
from ydev_pilot.notices import localized

#: For each cause or code: a short name, what happened, and what helps.
_KNOWN = {
    "en": {
        result.COVERED: (
            "window covered", "Another window lay on the place.", "Move that window away."
        ),
        result.DIALOG: (
            "dialog open", "The program had opened a dialog.", "Answer or close the dialog."
        ),
        result.MENU: (
            "menu open",
            "A menu was open, and the click would only have closed it.",
            "Choose an entry of the menu, or press Esc.",
        ),
        result.FOCUS: (
            "another program in front",
            "Another program took the keyboard.",
            "Leave the program in front while I type.",
        ),
        result.OUTSIDE_INPUT: (
            "mouse or keyboard in use",
            "The mouse or keyboard was used during the step.",
            "Leave them alone for a moment.",
        ),
        result.LAYOUT: (
            "key missing", "Your keyboard layout does not have this key.", "Use a menu or a button."
        ),
        result.APPROVAL: (
            "waited for your yes", "I needed your yes and got none.", "Answer the card."
        ),
        result.PERMISSION: (
            "permission missing",
            "The system does not allow it.",
            "Open System Settings, Privacy & Security.",
        ),
        result.UNCONFIRMED: (
            "effect not confirmed", "I could not see whether it worked.", "Check the window."
        ),
        result.DRAFT: (
            "draft in the field",
            "The message field already held a text.",
            "Send or delete the draft first.",
        ),
        result.RECIPIENT: (
            "other conversation",
            "The expected person or place was not on the screen.",
            "Open the right conversation.",
        ),
        result.HELD: ("paused by you", "You had paused me.", "Press Resume."),
        "not_found": (
            "not found", "I did not find it in the window.", "Check that it is on the screen."
        ),
        "model_error": ("model problem", "The model did not answer.", "Check the model settings."),
        "limit": ("limit reached", "The task got too long.", "Ask for it in smaller parts."),
    },
    "pt-BR": {
        result.COVERED: (
            "janela coberta",
            "Outra janela estava por cima do lugar.",
            "Tire essa janela da frente.",
        ),
        result.DIALOG: (
            "janela de aviso aberta",
            "O programa tinha aberto uma janela de aviso.",
            "Responda ou feche essa janela.",
        ),
        result.MENU: (
            "menu aberto",
            "Havia um menu aberto, e o clique só fecharia o menu.",
            "Escolha uma opção do menu ou aperte Esc.",
        ),
        result.FOCUS: (
            "outro programa na frente",
            "Outro programa tomou o teclado.",
            "Deixe o programa na frente enquanto eu digito.",
        ),
        result.OUTSIDE_INPUT: (
            "mouse ou teclado em uso",
            "O mouse ou o teclado foi usado durante o passo.",
            "Deixe os dois parados por um momento.",
        ),
        result.LAYOUT: (
            "tecla inexistente", "Seu teclado não tem essa tecla.", "Use um menu ou um botão."
        ),
        result.APPROVAL: (
            "faltou seu sim", "Eu precisava do seu sim e não recebi.", "Responda ao cartão."
        ),
        result.PERMISSION: (
            "falta permissão",
            "O sistema não permite isso.",
            "Abra Ajustes do Sistema, Privacidade e Segurança.",
        ),
        result.UNCONFIRMED: (
            "resultado não confirmado", "Não consegui ver se funcionou.", "Confira na janela."
        ),
        result.DRAFT: (
            "rascunho no campo",
            "O campo de mensagem já tinha um texto.",
            "Envie ou apague o rascunho antes.",
        ),
        result.RECIPIENT: (
            "outra conversa",
            "A pessoa ou o lugar esperado não estava na tela.",
            "Abra a conversa certa.",
        ),
        result.HELD: ("pausado por você", "Você tinha me pausado.", "Aperte Retomar."),
        "not_found": ("não encontrado", "Não achei isso na janela.", "Veja se está na tela."),
        "model_error": (
            "problema no modelo", "O modelo não respondeu.", "Confira as configurações de modelos."
        ),
        "limit": ("limite atingido", "A tarefa ficou longa demais.", "Peça em partes menores."),
    },
}
_STATES = {
    "en": {
        result.NOTHING: "Nothing was done.",
        result.PARTIAL: "Only a part was done.",
        result.UNCERTAIN: "It may have been done. Check before you repeat it.",
    },
    "pt-BR": {
        result.NOTHING: "Nada foi feito.",
        result.PARTIAL: "Só uma parte foi feita.",
        result.UNCERTAIN: "Pode ter sido feito. Confira antes de repetir.",
    },
}
_WEEK = {
    "en": ("Claude and ChatGPT, last {days} days: {ok} of {steps} steps worked.",
           "Most stops: {causes}.", "other reason"),
    "pt-BR": ("Claude e ChatGPT, últimos {days} dias: {ok} de {steps} passos deram certo.",
              "O que mais parou: {causes}.", "outro motivo"),
}  # fmt: skip


def _known(data: dict[str, Any], locale: str) -> tuple[str, str, str] | None:
    names = _KNOWN.get(locale, _KNOWN["en"])
    return names.get(str(data.get("cause") or "")) or names.get(str(data.get("code") or ""))


def explained(data: dict[str, Any], locale: str) -> list[str]:
    """What stopped a step, what it left behind and what helps, one line each."""
    known, said = _known(data, locale), str(data.get("error") or "").strip()
    # The English text names the control. In another language the translated one is told.
    own_words = locale in _KNOWN and locale != "en"
    why = known[1] if known and (own_words or not said) else localized(said, locale)
    state = _STATES.get(locale, _STATES["en"]).get(str(data.get("state") or ""), "")
    return [line for line in (why, state, known[2] if known else "") if line]


def is_named(cause: object) -> bool:
    """Whether something stopped the step, rather than a question that waits for an answer."""
    return cause not in {"", None, result.UNKNOWN, result.APPROVAL}


def week(steps: list[dict[str, Any]], days: int, locale: str) -> str:
    """The kept steps of Claude and ChatGPT in two sentences, "" when there are none."""
    if not steps:
        return ""
    whole, most, other = _WEEK.get(locale, _WEEK["en"])
    stopped = [one for one in steps if not one.get("ok")]
    text = whole.format(days=days, ok=len(steps) - len(stopped), steps=len(steps))
    if stopped:
        counts = Counter((_known(one, locale) or (other,))[0] for one in stopped)
        told = ", ".join(f"{name} ({count})" for name, count in counts.most_common(3))
        text += f" {most.format(causes=told)}"
    return text
