"""Choosing who thinks for Ydev Pilot. Nothing here reaches a keychain or a company."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLineEdit, QMessageBox

from ydev_pilot import config, keychain
from ydev_pilot.overlay import model_settings, provider_settings
from ydev_pilot.overlay.model_settings import ModelSettingsDialog

KEY = "sk-test-only-0123456789"


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """A keychain that lives in the test."""
    keys: dict[str, str] = {}
    monkeypatch.setattr(keychain, "available", lambda: True)
    monkeypatch.setattr(keychain, "has", lambda service: service in keys)
    monkeypatch.setattr(keychain, "save", keys.__setitem__)
    monkeypatch.setattr(provider_settings, "find_spec", lambda name: object())
    for name in ("GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    return keys


@pytest.fixture
def warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: shown.append(args[2]))
    monkeypatch.setattr(QMessageBox, "information", lambda *args: None)
    return shown


def open_dialog(settings: dict[str, Any], saved: list[dict[str, Any]]) -> ModelSettingsDialog:
    def saver(new: dict[str, Any]) -> Path:
        saved.append(new)
        return Path("config.toml")

    return ModelSettingsDialog("en", config=settings, runtimes=[], saver=saver)


def choose(dialog: ModelSettingsDialog, name: str) -> None:
    combo = dialog.provider_card.provider
    combo.setCurrentIndex(combo.findData(name))


def gemini() -> dict[str, Any]:
    return {**config.hosted_config("gemini"), "auto": True, "locale": "pt-BR"}


def test_all_three_companies_and_this_computer_are_offered(qapp, store) -> None:
    dialog = open_dialog(gemini(), [])
    combo = dialog.provider_card.provider
    assert [combo.itemData(i) for i in range(combo.count())] == ["", "gemini", "openai", "claude"]
    assert dialog.provider_card.name() == "gemini"
    assert dialog.provider_card.key.echoMode() is QLineEdit.EchoMode.Password
    dialog.close()


@pytest.mark.parametrize("name", ["openai", "claude"])
def test_a_provider_is_saved_and_its_key_goes_only_to_the_keychain(
    qapp, store, warnings, name: str
) -> None:
    saved: list[dict[str, Any]] = []
    dialog = open_dialog(gemini(), saved)
    choose(dialog, name)
    dialog.provider_card.key.setText(KEY)
    dialog.provider_card.agree.setChecked(True)
    dialog._save()
    assert warnings == []
    preset = config.hosted_config(name)
    assert store == {preset["brain"]["api_key_keychain"]: KEY}
    assert KEY not in repr(saved)
    new = saved[0]
    for part in ("hosted", "hosted_consent", "planner", "brain", "eyes", "decider"):
        assert new[part] == preset[part]
    # What has nothing to do with the provider stays.
    assert new["auto"] is True
    assert new["locale"] == "pt-BR"


def test_nothing_is_saved_without_the_agreement_or_a_key(qapp, store, warnings) -> None:
    saved: list[dict[str, Any]] = []
    dialog = open_dialog(gemini(), saved)
    choose(dialog, "openai")
    dialog.provider_card.key.setText(KEY)
    dialog._save()
    assert "agreement" in warnings[-1]
    dialog.provider_card.agree.setChecked(True)
    for bad in ("", "too short", 'x"; rm -rf /'):
        dialog.provider_card.key.setText(bad)
        dialog._save()
        assert "valid API key of OpenAI" in warnings[-1]
    assert (saved, store) == ([], {})
    dialog.close()


def test_a_key_typed_for_one_company_never_reaches_another(qapp, store) -> None:
    dialog = open_dialog(gemini(), [])
    choose(dialog, "openai")
    dialog.provider_card.key.setText(KEY)
    choose(dialog, "claude")
    assert dialog.provider_card.typed_key() == ""
    assert not dialog.provider_card.agree.isChecked()
    dialog.close()


def test_going_back_needs_no_key_again(qapp, store, warnings) -> None:
    store["Ydev Pilot Gemini"] = KEY
    saved: list[dict[str, Any]] = []
    dialog = open_dialog(config.hosted_config("openai"), saved)
    choose(dialog, "gemini")
    dialog.provider_card.agree.setChecked(True)
    dialog._save()
    assert warnings == []
    assert saved[0]["hosted"] == "gemini"


def test_saving_the_same_provider_changes_nothing(qapp, store, warnings) -> None:
    store["Ydev Pilot Gemini"] = KEY
    settings = gemini()
    settings["eyes"]["model"] = "gemini-other"
    saved: list[dict[str, Any]] = []
    dialog = open_dialog(settings, saved)
    dialog._save()
    changed = {key for key in saved[0] if saved[0][key] != settings.get(key)}
    assert changed <= {"listen", "reply"}  # the audio tab writes its own defaults
    assert saved[0]["eyes"]["model"] == "gemini-other"


def test_another_model_is_used_for_every_role(qapp, store, warnings) -> None:
    saved: list[dict[str, Any]] = []
    dialog = open_dialog(gemini(), saved)
    choose(dialog, "claude")
    dialog.provider_card.model.setCurrentText("claude-haiku-5-5")
    dialog.provider_card.key.setText(KEY)
    dialog.provider_card.agree.setChecked(True)
    dialog._save()
    assert {saved[0][role]["model"] for role in ("brain", "eyes", "decider")} == {
        "claude-haiku-5-5"
    }


def test_this_computer_leaves_nothing_of_the_provider(qapp, store, warnings) -> None:
    saved: list[dict[str, Any]] = []
    dialog = open_dialog(gemini(), saved)
    assert dialog.models["brain"].isHidden() or not dialog.models["brain"].isVisibleTo(dialog)
    dialog.show()
    choose(dialog, "")
    qapp.processEvents()
    # The choice must stay in view, or nobody could go back.
    card = dialog.provider_card
    assert card.height() >= card.provider.sizeHint().height()
    assert dialog.models["brain"].isVisibleTo(dialog)
    dialog._save()
    new = saved[0]
    assert "hosted" not in new and "hosted_consent" not in new
    assert "googleapis" not in repr(new) and "keychain" not in repr(new)
    assert new["brain"]["model"] == config.profile_config("balanced")["brain"]["model"]
    assert new["auto"] is True


def test_a_key_that_cannot_be_stored_leaves_the_settings_alone(
    qapp, store, warnings, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(service: str, key: str) -> None:
        raise OSError("The keychain did not store the key.")

    monkeypatch.setattr(keychain, "save", refuse)
    saved: list[dict[str, Any]] = []
    dialog = open_dialog(gemini(), saved)
    choose(dialog, "openai")
    dialog.provider_card.key.setText(KEY)
    dialog.provider_card.agree.setChecked(True)
    dialog._save()
    assert saved == []
    assert warnings == ["The keychain did not store the key."]
    dialog.close()


def test_claude_without_its_package_says_so(
    qapp, store, warnings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(provider_settings, "find_spec", lambda name: None)
    dialog = open_dialog(gemini(), [])
    choose(dialog, "claude")
    dialog._save()
    assert "ydev-pilot[claude]" in warnings[-1]
    dialog.close()


def test_trying_a_new_key_does_not_store_it(
    qapp, store, warnings, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: dict[str, Any] = {}

    class Check:
        def __init__(self, *_: object, **options: Any) -> None:
            given.update(options)

        def exec(self) -> None: ...
        def deleteLater(self) -> None: ...  # noqa: N802

    monkeypatch.setattr(model_settings, "ModelCheckDialog", Check)
    dialog = open_dialog(gemini(), [])
    choose(dialog, "openai")
    dialog.provider_card.key.setText(KEY)
    dialog.provider_card.agree.setChecked(True)
    dialog._test_models()
    assert given["environment"] == {"OPENAI_API_KEY": KEY}
    assert KEY not in repr(given["config"])
    assert store == {}
    dialog.close()
