"""The choice of who thinks for Ydev Pilot: this computer or a company, with a key of the person.

A key goes from the field into the keychain. It is never in the configuration, a file or a log.
"""

from __future__ import annotations

import os
import re
from copy import deepcopy
from importlib.util import find_spec
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ydev_pilot import config as config_module
from ydev_pilot import keychain
from ydev_pilot.overlay import strings, theme
from ydev_pilot.overlay.settings_controls import ChevronComboBox, ContentHeightFrame
from ydev_pilot.providers.claude import INSTALL

LOCAL = ""
_NAMES = {"gemini": "Gemini", "openai": "ChatGPT", "claude": "Claude"}
_MODEL_ROLES = ("brain", "eyes", "decider")
#: What belongs to the choice of a provider. The rest of the configuration stays.
_OWNED = ("hosted", "hosted_consent", "planner", *_MODEL_ROLES)


def _hosted(config: dict[str, Any]) -> str:
    return str(config.get("hosted") or LOCAL)


def local_config(config: dict[str, Any]) -> dict[str, Any]:
    """The same settings with the models on this computer. Nothing of a provider is left."""
    if not _hosted(config):
        return config
    defaults = config_module.profile_config(str(config.get("profile", "balanced")))
    kept = {key: deepcopy(value) for key, value in config.items() if key not in _OWNED}
    return {**kept, **{key: defaults[key] for key in _OWNED if key in defaults}}


class ProviderCard(ContentHeightFrame):
    """Who thinks, with which model and key, and what that company will get."""

    changed = Signal()

    def __init__(
        self,
        locale: str,
        config: dict[str, Any],
        palette: theme.Palette,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._locale = locale
        self._config = config
        self.setObjectName("settingsCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        self.provider = ChevronComboBox(palette.text_dim, self)
        self.provider.addItem(self._text("provider_local"), LOCAL)
        for name, label in _NAMES.items():
            company = config_module.HOSTED_COMPANIES[name]
            self.provider.addItem(f"{label} (API {company})", name)
        saved = _hosted(config)
        if self.provider.findData(saved) < 0:  # a preset that only the command line offers
            self.provider.addItem(config_module.HOSTED_COMPANIES.get(saved, saved), saved)
        layout.addLayout(self._row("provider_title", self.provider, title=True))

        self.details = QWidget(self)
        details = QVBoxLayout(self.details)
        details.setContentsMargins(0, 0, 0, 0)
        details.setSpacing(8)
        self.model = ChevronComboBox(palette.text_dim, self.details)
        self.model.setEditable(True)
        self.model.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        details.addLayout(self._row("provider_model", self.model))
        self.key = QLineEdit(self.details)
        self.key.setObjectName("keyField")
        self.key.setEchoMode(QLineEdit.EchoMode.Password)
        self.key.setAccessibleName(self._text("provider_key"))
        details.addLayout(self._row("provider_key", self.key))
        self.key_hint = self._note(details)
        self.note = self._note(details)
        self.agree = QCheckBox(self.details)
        details.addWidget(self.agree)
        layout.addWidget(self.details)

        self.provider.setCurrentIndex(self.provider.findData(saved))
        self.provider.currentIndexChanged.connect(self._show_provider)
        self._show_provider()

    def _text(self, key: str, **values: str) -> str:
        return strings.format_text(self._locale, key, **values)

    def _row(self, key: str, field: QWidget, *, title: bool = False) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        label = QLabel(self._text(key), self)
        if title:
            label.setObjectName("sectionTitle")
        label.setBuddy(field)
        row.addWidget(label)
        row.addWidget(field, 1)
        return row

    def _note(self, layout: QVBoxLayout) -> QLabel:
        label = QLabel(self.details)
        label.setObjectName("description")
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def name(self) -> str:
        """The chosen provider, empty for this computer."""
        return str(self.provider.currentData() or LOCAL)

    def company(self) -> str:
        return config_module.HOSTED_COMPANIES.get(self.name(), self.name())

    def _preset(self) -> dict[str, Any]:
        """The settings of the provider as saved, or as they are new."""
        if self.name() == _hosted(self._config):
            return deepcopy(self._config)
        return config_module.hosted_config(self.name())

    def _show_provider(self, *_: object) -> None:
        name = self.name()
        self.details.setVisible(bool(name))
        self.key.clear()  # a key typed for one company must not go to another
        if name:
            preset = self._preset()
            current = str(preset["brain"]["model"])
            models = [*config_module.HOSTED_MODELS.get(name, ())]
            self.model.clear()
            self.model.addItems(models if current in models else [current, *models])
            self.model.setCurrentText(current)
            self.agree.setText(self._text("provider_agree", company=self.company()))
            same = name == _hosted(self._config)
            self.agree.setChecked(same and self._config.get("hosted_consent") is True)
            notes = [self._text("provider_sent", company=self.company())]
            notes.append(
                self._text("provider_free_note")
                if name == "gemini"
                else self._text("provider_billing", company=self.company())
            )
            self.note.setText(" ".join(notes))
            self._show_key(preset["brain"])
        self.changed.emit()

    def _show_key(self, settings: dict[str, Any]) -> None:
        variable = str(settings.get("api_key_env") or "")
        if os.environ.get(variable, "").strip() or not self._keychain_name(settings):
            self.key.setEnabled(False)
            hint = self._text("provider_key_env", name=variable)
        else:
            self.key.setEnabled(True)
            stored = keychain.has(self._keychain_name(settings))
            hint = self._text("provider_key_saved" if stored else "provider_key_needed")
        self.key_hint.setText(hint)

    def _keychain_name(self, settings: dict[str, Any]) -> str:
        return str(settings.get("api_key_keychain") or "") if keychain.available() else ""

    def typed_key(self) -> str:
        return self.key.text().strip()

    def problem(self) -> str:
        """Why this choice cannot be used yet, empty when it can."""
        if not self.name():
            return ""
        if self.name() == "claude" and find_spec("anthropic") is None:
            return self._text("provider_package", command=INSTALL)
        if not self.agree.isChecked():
            return self._text("provider_agree_first", company=self.company())
        settings = self._preset()["brain"]
        if key := self.typed_key():
            good = re.fullmatch(keychain.KEY_PATTERN, key) is not None
        else:
            good = bool(os.environ.get(str(settings.get("api_key_env") or ""), "").strip()) or (
                bool(self._keychain_name(settings)) and keychain.has(self._keychain_name(settings))
            )
        return "" if good else self._text("provider_key_bad", company=self.company())

    def apply_to(self, config: dict[str, Any]) -> dict[str, Any]:
        """The settings with this provider. The key is not in them, only where to find it."""
        preset = self._preset()
        model = self.model.currentText().strip() or str(preset["brain"]["model"])
        # A person who gave each role its own model keeps that, until they choose another.
        if model != preset["brain"]["model"]:
            for role in _MODEL_ROLES:
                preset[role] = {**preset.get(role, preset["brain"]), "model": model}
        chosen = {key: preset[key] for key in _OWNED if key in preset}
        kept = {key: value for key, value in config.items() if key not in _OWNED}
        return {**kept, **chosen, "hosted_consent": True}

    def key_for_test(self) -> dict[str, str]:
        """A typed key for the process that tries the models, before anything is stored."""
        key = self.typed_key()
        return {str(self._preset()["brain"]["api_key_env"]): key} if self.name() and key else {}

    def store_key(self) -> None:
        """Put a typed key into the keychain. Raises OSError or ValueError when that fails."""
        if self.name() and (key := self.typed_key()):
            keychain.save(self._keychain_name(self._preset()["brain"]), key)
            self.key.clear()
