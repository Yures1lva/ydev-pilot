"""Questions in the language of the person.

The program asks in English, and its logs and approvals stay in it. Only what the person reads is
translated, at the last moment. What comes from the screen or gets typed stays word for word. A
question that no pattern knows is shown as it is, never guessed.
"""

import re

REASONS_PT = {
    "This can delete something for good.": "Isso pode apagar algo de vez.",
    "This sends something to other people.": "Isso envia algo para outras pessoas.",
    "This goes to everyone marked, and Ydev Pilot cannot read who. Check the list first.": (
        "Isso vai para todos os marcados, e o Ydev Pilot não lê quem são. Confira a lista antes."
    ),
    "This can cost money.": "Isso pode custar dinheiro.",
    "This installs or removes software.": "Isso instala ou remove programas.",
    "This can close programs with unsaved work.": (
        "Isso pode fechar programas com trabalho não salvo."
    ),
    "This can close work that is not saved.": "Isso pode fechar um trabalho não salvo.",
    "This clicks a place Ydev Pilot could not identify.": (
        "Isso clica em um lugar que o Ydev Pilot não conseguiu identificar."
    ),
    "Only you may answer a system window that asks for a permission or a password.": (
        "Só você pode responder a uma janela do sistema que pede permissão ou senha."
    ),
    "This types into a field for a password or a payment.": (
        "Isso digita em um campo de senha ou de pagamento."
    ),
    "The text contains the number of a payment card.": "O texto contém o número de um cartão.",
    "The text is a command that changes the whole system.": (
        "O texto é um comando que muda o sistema inteiro."
    ),
    "This types into a terminal, where text can run as a command.": (
        "Isso digita em um terminal, onde o texto pode virar um comando."
    ),
    "Keys in a terminal can run a command.": "Teclas em um terminal podem executar um comando.",
    "This runs the selected file.": "Isso executa o arquivo selecionado.",
    "This opens a network share or remote path.": "Isso abre uma pasta de rede ou remota.",
    "This opens an external URI handler or local file URL.": (
        "Isso abre um link de outro programa ou um arquivo local."
    ),
    "This starts a program or an installer from a file.": (
        "Isso inicia um programa ou instalador a partir de um arquivo."
    ),
    "This opens the run dialog, where typed text can start a program.": (
        "Isso abre a janela Executar, onde um texto pode iniciar um programa."
    ),
    "This opens a system menu with administrative options.": (
        "Isso abre um menu do sistema com opções de administrador."
    ),
}
_AGAIN = " (this opens the menu again first)"
_WORDS = {
    "up": "para cima",
    "down": "para baixo",
    "left": "para a esquerda",
    "right": "para a direita",
    "top": "o início",
    "bottom": "o fim",
    "back": "Voltar",
    "forward": "Avançar",
}

# The first pattern that fits the whole question wins. {} takes the parts in their order, so
# nothing of them can get lost or change places.
_PATTERNS_PT = [
    (re.compile(pattern, re.DOTALL), form)
    for pattern, form in [
        (r"Double-click (\".*\") in (.*)", "Clicar duas vezes em {} em {}"),
        (r"Right-click (\".*\") in (.*)", "Clicar com o botão direito em {} em {}"),
        (r"Click (\".*\") in (.*)", "Clicar em {} em {}"),
        (r"Forward to everyone marked in (.*)", "Encaminhar a todos os marcados em {}"),
        (r"Forward to (\".*\") in (.*)", "Encaminhar para {} em {}"),
        (r"Drag (.*) to (.*)", "Arrastar {} até {}"),
        (r"Type (\".*\") into (.*)", "Digitar {} em {}"),
        (r"Change (.*) to empty", "Limpar {}"),
        (r"Change (.*?) to (\".*\")", "Mudar {} para {}"),
        (r"Change (.*)", "Mudar {}"),
        (r"Press (.*?) (\d+) times in (.*)", "Apertar {} {} vezes em {}"),
        (r"Press (.*?) in (.*)", "Apertar {} em {}"),
        (r"Scroll to the (top|bottom) in (.*)", "Rolar até {} em {}"),
        (r"Scroll (up|down|left|right) (\d+) steps in (.*)", "Rolar {} {} passos em {}"),
        (r"Scroll in (.*) until (\".*\") is in view", "Rolar em {} até aparecer {}"),
        (r"Search the web for (\".*\") on (\S+)", "Pesquisar na web {} em {}"),
        (r"Search for (\".*\") in (.*) and press Enter", "Pesquisar {} em {} e apertar Enter"),
        (r"Search for (\".*\") in (.*)", "Pesquisar {} em {}"),
        (r"Send the search in (.*)", "Enviar a pesquisa em {}"),
        (r"Open the website (.*)", "Abrir o site {}"),
        (r"Open (.*)", "Abrir {}"),
        (r"Switch to (.*)", "Trocar para {}"),
        (r"Bring (.*) to the front", "Trazer {} para a frente"),
        (r"Show (.*) to (.*) until Ydev Pilot closes", (
            "Mostrar {} para {} até fechar o Ydev Pilot"
        )),
        (r"Let (.*) use this computer until Ydev Pilot closes", (
            "Deixar {} usar este computador até fechar o Ydev Pilot"
        )),
        (r"Show (.*) to (Google|Hugging Face|Ollama Cloud|the remote model)", (
            "Mostrar {} para {}"
        )),
        (r"Go (back|forward) in (.*) with (.*)", "{} em {} com {}"),
        (r"Close (.*)", "Fechar {}"),
        (r"Minimize (.*)", "Minimizar {}"),
        (r"Should I click what the vision model points to for the goal", (
            "Não tenho certeza. Devo clicar onde o modelo de visão apontar"
        )),
        (r"Should I (.*)", "Não tenho certeza. Devo fazer isto: {}"),
        (r"What should I do before continuing", "O que devo fazer antes de continuar"),
    ]
]


def _filled(form: str, parts: list[str]) -> str:
    first, *rest = form.split("{}")
    written = first
    for part, after in zip(parts, rest, strict=True):
        if part == "the window":
            joined = written.endswith("em ")
            written = f"{written[:-3]}na janela" if joined else f"{written}a janela"
        else:
            written += part
        written += after
    return written


def split_reason(question: str) -> tuple[str, str]:
    """The question, and the known reason at its end, if there is one."""
    for known in REASONS_PT:
        if question.endswith(f"? {known}"):
            return question[: -len(known) - 1], known
    return question, ""


def localized(question: str, locale: str) -> str:
    """The question for a person who reads locale. Only Portuguese is there besides English."""
    if locale.replace("_", "-").split("-", 1)[0].casefold() != "pt":
        return question
    if question in REASONS_PT:
        return REASONS_PT[question]
    what, known = split_reason(question)
    reason = f" {REASONS_PT[known]}" if known else ""
    if not what.endswith("?"):
        return question
    what, again = what[:-1], ""
    if what.endswith(_AGAIN):
        what, again = what[: -len(_AGAIN)], " (antes, abre o menu de novo)"
    for pattern, form in _PATTERNS_PT:
        if found := pattern.fullmatch(what):
            parts = list(found.groups())
            if what.startswith(("Scroll ", "Go ")) and parts[0] in _WORDS:
                # Only here is the first part a word of the program, not a name on the screen.
                parts[0] = _WORDS[parts[0]]
            return f"{_filled(form, parts)}{again}?{reason}"
    return question
