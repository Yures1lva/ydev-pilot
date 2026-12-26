"""Mostra as setas e o cartão sobre uma janela de mentira. Não mexe no mouse nem no teclado.

Uso: .venv/bin/python scripts/demo_setas.py [--foto ARQUIVO]
"""

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ydev_pilot.overlay.confirm import ConfirmCard
from ydev_pilot.overlay.pointer import PointerOverlay


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    foto = sys.argv[2] if sys.argv[1:2] == ["--foto"] else ""

    janela = QWidget()
    janela.setWindowTitle("Janela de mentira")
    janela.setFixedSize(520, 320)
    campo, salvar, enviar = QLineEdit(), QPushButton("Salvar"), QPushButton("Enviar")
    campo.setPlaceholderText("Mensagem")
    coluna = QVBoxLayout(janela)
    coluna.setContentsMargins(40, 24, 40, 24)
    coluna.addWidget(QLabel("Demonstração das setas. Nada aqui é clicado de verdade."))
    for parte in (campo, salvar, enviar):
        parte.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        coluna.addWidget(parte)
    janela.show()

    setas = PointerOverlay(parent=janela if foto else None)
    if foto:
        from ydev_pilot.overlay.pointer import PointerLayer

        camada = PointerLayer(janela.screen(), parent=janela)
        camada.resize(janela.size())
        centro = salvar.geometry().center()
        camada.show_point(centro.x(), centro.y(), "Salvar")
        QTimer.singleShot(900, lambda: (janela.grab().save(foto), app.quit()))
        app.exec()
        return

    setas.sync_screens()
    passos = iter(
        [
            (campo, "Mensagem", 'Type "Oi, tudo certo para amanhã?" into Mensagem?'),
            (salvar, "Salvar", 'Click "Salvar" in Janela de mentira?'),
            (
                enviar,
                "Enviar",
                'Click "Enviar" in Janela de mentira? This sends something to other people.',
            ),
        ]
    )

    def proximo() -> None:
        alvo, nome, pergunta = next(passos, (None, "", ""))
        if alvo is None:
            app.quit()
            return
        centro = alvo.mapToGlobal(alvo.rect().center())
        setas.show_point(centro.x(), centro.y(), nome)
        cartao = ConfirmCard(pergunta, timeout=60, locale="pt-BR")

        def respondido(sim: bool) -> None:
            print(f"{nome}: {'permitido' if sim else 'negado'} (nada foi feito)", flush=True)
            cartao.deleteLater()
            QTimer.singleShot(500, proximo)

        cartao.answered.connect(lambda *_: setas.hide())
        cartao.finished.connect(respondido)
        cartao.show_card()

    QTimer.singleShot(800, proximo)
    app.exec()


if __name__ == "__main__":
    main()
