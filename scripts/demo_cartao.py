"""Mostra o cartão de aprovação com tarefas de mentira. Não mexe no mouse nem no teclado.

Uso: .venv/bin/python scripts/demo_cartao.py [--fotos PASTA]
"""

import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ydev_pilot.overlay.confirm import ConfirmCard

PERGUNTAS = [
    'Click "Salvar" in Notas?',
    'Type "Oi, tudo certo para amanhã às 10h?" into Mensagem?',
    'Click "Enviar" in Mensagem? This sends something to other people.',
    'Type "' + "Este é um texto bem longo, para ver se dá para ler tudo. " * 40 + '" into Notas?',
]


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    fotos = Path(sys.argv[2]) if sys.argv[1:2] == ["--fotos"] else None
    restantes = iter(enumerate(PERGUNTAS, start=1))

    def proxima() -> None:
        numero, pergunta = next(restantes, (0, ""))
        if not numero:
            app.quit()
            return
        cartao = ConfirmCard(pergunta, timeout=0 if fotos else 60, locale="pt-BR")

        def fim(sim: bool) -> None:
            if not fotos:
                print(f"{numero}. {'permitido' if sim else 'negado'} (nada foi feito)", flush=True)
            cartao.deleteLater()
            QTimer.singleShot(400, proxima)

        cartao.finished.connect(fim)
        cartao.show_card()
        if fotos:
            cartao.grab().save(str(fotos / f"cartao-{numero}.png"))
            cartao.deny()

    QTimer.singleShot(0, proxima)
    app.exec()


if __name__ == "__main__":
    main()
