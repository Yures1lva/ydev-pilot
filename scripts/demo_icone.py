"""Mostra o ícone flutuante em cada momento, sozinho e dentro da barra.

É só o desenho: não ouve, não usa IA e não mexe no mouse nem no teclado.

Uso: .venv/bin/python scripts/demo_icone.py
"""

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QLabel

from ydev_pilot.overlay.pill import Pill

MOMENTOS = [
    ("idle", "Parado"),
    ("listening", "Ouvindo"),
    ("thinking", "Pensando"),
    ("acting", "Agindo"),
    ("asking", "Esperando sua resposta"),
    ("speaking", "Falando"),
    ("paused", "Pausado"),
    ("error", "Erro"),
]
SEGUNDOS = 3.0


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    pill = Pill()
    pill.set_locale("pt-BR")
    tela = QGuiApplication.primaryScreen()
    pill.place(tela)
    pill.show_pill()

    legenda = QLabel()
    legenda.setWindowFlags(
        Qt.WindowType.Tool
        | Qt.WindowType.FramelessWindowHint
        | Qt.WindowType.WindowStaysOnTopHint
        | Qt.WindowType.WindowTransparentForInput
    )
    legenda.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    legenda.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
    legenda.setStyleSheet("background: #14171D; color: white; font-size: 20px; padding: 10px 18px;")

    passos = iter([(so, *momento) for so in (True, False) for momento in MOMENTOS])

    def proximo() -> None:
        so_icone, estado, nome = next(passos, (True, "", ""))
        if not estado:
            print("Demonstração terminada.", flush=True)
            app.quit()
            return
        pill.set_asking(estado == "asking")
        pill.set_state("acting" if estado == "asking" else estado)
        pill.set_audio_level(0.3 if estado == "listening" else 0.0)
        if so_icone:
            pill.collapse_to_orb()
        else:
            pill.expand_from_orb()
        legenda.setText(nome if so_icone else f"{nome} (na barra)")
        legenda.adjustSize()
        area = tela.availableGeometry()
        legenda.move(area.center().x() - legenda.width() // 2, area.bottom() - 190)
        legenda.show()
        QTimer.singleShot(round(SEGUNDOS * 1000), proximo)

    QTimer.singleShot(600, proximo)
    app.exec()


if __name__ == "__main__":
    main()
