"""Mostra a linha do tempo se enchendo com uma tarefa de mentira.

Não usa IA e não mexe no mouse nem no teclado. Feche o painel no X para terminar.

Uso: .venv/bin/python scripts/demo_linha_do_tempo.py [--foto ARQUIVO]
"""

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ydev_pilot.overlay.timeline import Timeline, TimelinePanel


def comando(numero: int, rotulo: str) -> tuple[str, dict]:
    return "computer.commands", {"commands": [{"id": str(numero), "label": rotulo}]}


def resultado(numero: int, ok: bool, erro: str = "") -> tuple[str, dict]:
    return "computer.command.results", {"results": [{"id": str(numero), "ok": ok, "error": erro}]}


def pergunta(texto: str) -> tuple[str, dict]:
    return "confirm.request", {"prompt": texto, "options": ["Allow", "Deny"]}


def resposta(escolha: str) -> tuple[str, dict]:
    return "confirm.closed", {"choice": escolha}


PASSOS = [
    ("input_text", {"text": "Escreve pro João que a live é às 20h e envia"}),
    comando(1, "Open Mensagens"),
    pergunta("Open Mensagens?"),
    resposta("Allow"),
    resultado(1, True),
    comando(2, "Type in Mensagem"),
    pergunta('Type "Fala, João! A live é às 20h." into Mensagem?'),
    resposta("Allow"),
    resultado(2, True),
    comando(3, "Click Enviar"),
    pergunta('Click "Enviar" in Mensagens? This sends something to other people.'),
    resposta("Deny"),
    resultado(3, False, "You said no, so nothing was done."),
    ("response.done", {"status": "cancelled"}),
]


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    foto = sys.argv[2] if sys.argv[1:2] == ["--foto"] else ""
    linha = Timeline("pt-BR")
    painel = TimelinePanel(linha)
    linha.changed = painel.changed
    painel.toggle()
    passos = iter(PASSOS)

    def proximo() -> None:
        evento, dados = next(passos, ("", {}))
        if evento:
            linha.note(evento, {"response_id": "r1", **dados})
            QTimer.singleShot(20 if foto else 1300, proximo)
        elif foto:
            QTimer.singleShot(200, lambda: (painel.grab().save(foto), app.quit()))

    def terminar() -> None:
        if not painel.isVisible():
            print("Painel fechado.", flush=True)
            app.quit()

    painel.close_button.clicked.connect(terminar)
    QTimer.singleShot(100 if foto else 1500, proximo)
    QTimer.singleShot(180_000, app.quit)
    app.exec()


if __name__ == "__main__":
    main()
