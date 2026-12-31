"""The settings of the floating icon."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ydev_pilot.overlay.settings_controls import ContentHeightFrame, PaletteCheckBox
from ydev_pilot.overlay.theme import Palette

_WORDS = {
    "en": {
        "tab": "Icon",
        "magnet": "Magnet at the sides of the screen",
        "hint": "The floating icon always sticks to the left or the right side. Drag it or throw "
        "it with the mouse, and it glides to the nearest side. Without the magnet it stays "
        "where you drop it.",
    },
    "pt-BR": {
        "tab": "Ícone",
        "magnet": "Ímã nas laterais da tela",
        "hint": "O ícone flutuante fica sempre grudado no lado esquerdo ou direito. Arraste ou "
        "jogue com o mouse, e ele desliza até a lateral mais próxima. Sem o ímã, ele fica onde "
        "você soltar.",
    },
}


def words(locale: str) -> dict[str, str]:
    return _WORDS.get(locale, _WORDS["en"])


class IconSettingsPanel(QWidget):
    """Only one choice so far: the magnet."""

    def __init__(
        self, locale: str, config: dict[str, Any], parent: QWidget, *, palette: Palette
    ) -> None:
        super().__init__(parent)
        self.setObjectName("iconSettingsPanel")
        text = words(locale)
        card = ContentHeightFrame(self)
        card.setObjectName("settingsCard")
        self.magnet = PaletteCheckBox(text["magnet"], palette, card)
        self.magnet.setStyleSheet(f"QCheckBox {{ color: {palette.text.name()}; }}")
        self.magnet.setChecked(config.get("magnet") is not False)
        hint = QLabel(text["hint"], card)
        hint.setObjectName("description")
        hint.setWordWrap(True)
        hint.setContentsMargins(24, 0, 0, 0)
        inside = QVBoxLayout(card)
        inside.setContentsMargins(14, 12, 14, 12)
        inside.addWidget(self.magnet)
        inside.addWidget(hint)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.addWidget(card)
        layout.addStretch(1)

    def apply_to_config(self, config: dict[str, Any]) -> None:
        config["magnet"] = self.magnet.isChecked()
