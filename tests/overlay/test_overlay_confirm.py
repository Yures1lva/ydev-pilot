import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QStyle

from ydev_pilot.overlay import theme
from ydev_pilot.overlay.confirm import (
    LEAVE_MS,
    SCREEN_GAP,
    SHADOW_ROOM,
    ConfirmCard,
    InlineConfirm,
    spoken_answer,
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", True),
        ("Yes.", True),
        ("yeah do it", True),
        ("go ahead", True),
        ("allow it", True),
        ("yes please", True),
        ("you sure?", None),
        ("are you sure", None),
        ("really", None),
        ("should I send it", None),
        ("do you want me to", None),
        ("is that right", None),
        ("sure", None),
        ("ok", None),
        ("okay go", None),
        ("go", None),
        ("no", False),
        ("cancel that", False),
        ("no yes", False),
        ("yes stop", False),
        ("yes but wait", False),
        ("send it?", None),
        ("yes?", None),
        ("no?", False),
        ("are you sure, no", False),
        ("don\u2019t", False),
        ("", None),
        ("   ", None),
        ("what time is it", None),
        ("well I think that yes is what I would say here", None),
    ],
)
def test_spoken_answer(text: str, expected: bool | None) -> None:
    # Cases follow the voice verdict cases in OnlyTerp/TerpPilot (Apache-2.0).
    assert spoken_answer(text) is expected


def test_a_typed_y_or_n_still_answers_the_standalone_card(qapp) -> None:
    allowed = ConfirmCard("Send?", timeout=5.0, arm=0.0)
    allowed.show_card()
    QTest.keyClick(allowed, Qt.Key.Key_Y)
    assert allowed.result is True

    denied = ConfirmCard("Send?", timeout=5.0)
    denied.show_card()
    QTest.keyClick(denied, Qt.Key.Key_N)
    assert denied.result is False


def test_inline_confirm_supports_arbitrary_options(qapp) -> None:
    widget = InlineConfirm("r1", "Choose a destination", ["Desktop", "Documents"])
    answers: list[tuple[str, str]] = []
    widget.answered.connect(lambda response_id, choice: answers.append((response_id, choice)))

    widget.buttons[1].click()

    assert answers == [("r1", "Documents")]


def test_inline_confirm_localizes_standard_options_and_keeps_canonical_values(qapp) -> None:
    widget = InlineConfirm("r1", "Gönderilsin mi?", ["Allow", "Deny"], locale="tr")
    answers: list[tuple[str, str]] = []
    widget.answered.connect(lambda response_id, choice: answers.append((response_id, choice)))

    assert [button.text() for button in widget.buttons] == ["İzin ver", "Reddet"]
    assert widget.accessibleName() == "Onay isteği"
    assert widget.buttons[0].accessibleName() == "İzin ver"
    widget.buttons[0].click()

    assert answers == [("r1", "Allow")]


def test_arabic_confirm_mirrors_prompt_and_standard_options(qapp) -> None:
    widget = InlineConfirm("r1", "هل تريد المتابعة؟", ["Allow", "Deny"], locale="ar")
    prompt = widget.findChild(QLabel, "confirmPrompt")

    assert widget.layoutDirection() is Qt.LayoutDirection.RightToLeft
    assert prompt is not None
    assert QStyle.visualAlignment(
        prompt.layoutDirection(), prompt.alignment()
    ) & Qt.AlignmentFlag.AlignRight
    assert [button.text() for button in widget.buttons] == ["السماح", "رفض"]


def test_inline_confirm_keyboard_defaults_to_first_and_last_option(qapp) -> None:
    allowed = InlineConfirm("r1", "Send?", ["Allow", "Deny"])
    answers: list[tuple[str, str]] = []
    allowed.answered.connect(lambda response_id, choice: answers.append((response_id, choice)))
    QTest.keyClick(allowed, Qt.Key.Key_Return)

    denied = InlineConfirm("r2", "Delete?", ["Allow", "Deny"])
    denied.answered.connect(lambda response_id, choice: answers.append((response_id, choice)))
    QTest.keyClick(denied, Qt.Key.Key_Escape)

    assert answers == [("r1", "Allow"), ("r2", "Deny")]


def test_standalone_confirm_keeps_allow_deny_and_timeout_behavior(qapp, pump) -> None:
    allowed = ConfirmCard("Send?", timeout=5.0, arm=0.0)
    allowed.show_card()
    QTest.keyClick(allowed, Qt.Key.Key_Return)
    assert allowed.result is True

    timed_out = ConfirmCard("Send?", timeout=0.1)
    timed_out.show_card()
    pump(0.3)
    assert timed_out.result is False


def _synthetic_key(widget, key: Qt.Key) -> None:
    """A key sent from inside the program. A real key press arrives spontaneous."""
    event = QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
    assert not event.spontaneous()
    QApplication.sendEvent(widget, event)


def test_a_key_sent_by_the_program_never_answers_the_inline_question(qapp) -> None:
    widget = InlineConfirm("r1", "Send?", ["Allow", "Deny"])
    answers: list[tuple[str, str]] = []
    widget.answered.connect(lambda response_id, choice: answers.append((response_id, choice)))

    _synthetic_key(widget, Qt.Key.Key_Return)
    _synthetic_key(widget, Qt.Key.Key_Escape)
    assert answers == [] and not widget.resolved

    QTest.keyClick(widget, Qt.Key.Key_Return)
    assert answers == [("r1", "Allow")]


def test_a_click_sent_by_the_program_never_answers_the_inline_question(qapp) -> None:
    widget = InlineConfirm("r1", "Send?", ["Allow", "Deny"])
    widget.show()
    answers: list[tuple[str, str]] = []
    widget.answered.connect(lambda response_id, choice: answers.append((response_id, choice)))
    button = widget.buttons[0]
    center = button.rect().center()

    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        event = QMouseEvent(
            kind,
            QPointF(center),
            QPointF(button.mapToGlobal(center)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        assert not event.spontaneous()
        QApplication.sendEvent(button, event)
    assert answers == [] and not widget.resolved

    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert answers == [("r1", "Allow")]


def test_a_key_sent_by_the_program_never_answers_the_standalone_card(qapp) -> None:
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()

    _synthetic_key(card, Qt.Key.Key_Return)
    _synthetic_key(card, Qt.Key.Key_Y)

    assert card.result is None and not card.resolved


@pytest.fixture
def card_clock(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The time the card sees, moved by hand."""
    from ydev_pilot.overlay import confirm

    now = [100.0]
    monkeypatch.setattr(confirm, "_now", lambda: now[0])
    return now


class _HeldKey:
    """A real key that is held down: the system repeats it."""

    def __init__(self, key: Qt.Key, text: str = "") -> None:
        self._key, self._text = key, text

    def spontaneous(self) -> bool:
        return True

    def isAutoRepeat(self) -> bool:  # noqa: N802
        return True

    def key(self) -> Qt.Key:
        return self._key

    def text(self) -> str:
        return self._text


def test_a_stray_enter_or_y_right_after_the_card_appears_never_allows(qapp, card_clock) -> None:
    """The card takes the focus, so the next key of a person typing elsewhere lands on it."""
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()

    QTest.keyClick(card, Qt.Key.Key_Return)
    QTest.keyClick(card, Qt.Key.Key_Y)
    QTest.keyClick(card._inline, Qt.Key.Key_Return)
    QTest.mouseClick(card._allow, Qt.MouseButton.LeftButton)
    assert card.result is None and not card.resolved

    card_clock[0] += 1.0
    QTest.keyClick(card, Qt.Key.Key_Return)
    assert card.result is True


def test_an_immediate_allow_button_invocation_waits_for_the_card_to_arm(qapp, card_clock) -> None:
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()

    card._allow.click()
    assert card.result is None and not card.resolved

    card_clock[0] += 1.0
    card._allow.click()
    assert card.result is True


def test_a_no_counts_at_once_on_the_standalone_card(qapp, card_clock) -> None:
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()

    QTest.keyClick(card, Qt.Key.Key_N)

    assert card.result is False


def test_a_held_key_never_allows_the_standalone_card(qapp, card_clock) -> None:
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()
    card_clock[0] += 1.0

    card.keyPressEvent(_HeldKey(Qt.Key.Key_Return))
    card.keyPressEvent(_HeldKey(Qt.Key.Key_Y, "y"))

    assert card.result is None and not card.resolved


def test_the_card_waits_again_after_it_got_the_focus_back(qapp, card_clock) -> None:
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()
    card_clock[0] += 1.0

    QApplication.sendEvent(card, QEvent(QEvent.Type.WindowActivate))
    QTest.keyClick(card, Qt.Key.Key_Y)
    assert card.result is None

    card_clock[0] += 1.0
    QTest.keyClick(card, Qt.Key.Key_Y)
    assert card.result is True


def test_a_click_on_allow_counts_once_the_card_was_on_screen_long_enough(qapp, card_clock) -> None:
    """Getting the focus back by a click on the card does not make that click wait again."""
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()
    card_clock[0] += 1.0
    QApplication.sendEvent(card, QEvent(QEvent.Type.WindowActivate))

    QTest.mouseClick(card._allow, Qt.MouseButton.LeftButton)

    assert card.result is True


def test_a_question_is_shown_in_portuguese_and_answers_as_before(qapp) -> None:
    widget = InlineConfirm("r1", 'Click "OK" in Letter?', ["Allow", "Deny"], locale="pt-BR")
    label = widget.findChild(QLabel, "confirmPrompt")
    assert label.text() == 'Clicar em "OK" em Letter?'
    assert widget.prompt == 'Click "OK" in Letter?'
    assert widget.options == ["Allow", "Deny"]


def test_markup_in_a_question_is_read_and_not_rendered(qapp) -> None:
    text = 'Type "<span style=\'font-size:0\'>rm -rf</span>ok" into Notes?'
    label = InlineConfirm("r1", text, ["Allow", "Deny"]).findChild(QLabel, "confirmPrompt")
    assert label.textFormat() is Qt.TextFormat.PlainText
    assert "rm -rf" in label.text()


def test_a_long_question_scrolls_and_keeps_its_buttons_near(qapp) -> None:
    text = 'Type "' + "word " * 900 + "x" * 300 + '" into Notes?'
    widget = InlineConfirm("r1", text, ["Allow", "Deny"])
    widget.adjustSize()
    label = widget.findChild(QLabel, "confirmPrompt")
    assert label.text().replace("\u200b", "") == text
    assert widget.findChild(QScrollArea, "confirmScroll") is not None
    assert widget.height() < 400


@pytest.fixture
def motion():
    theme.set_reduced_motion(False)
    yield
    theme.set_reduced_motion(None)


def _gap(card: ConfirmCard) -> tuple[int, int]:
    """From the visible card to the right and the top edge of the screen."""
    area, frame = card.screen().availableGeometry(), card.geometry()
    return (
        area.right() - (frame.right() - SHADOW_ROOM),
        frame.top() + SHADOW_ROOM - area.top(),
    )


def test_the_card_slides_in_at_the_top_right(qapp, pump, motion) -> None:
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()
    assert card.windowOpacity() < 0.1 and _gap(card)[0] < SCREEN_GAP
    pump(0.6)
    assert card.windowOpacity() == 1.0
    assert _gap(card) == (SCREEN_GAP, SCREEN_GAP)
    card.deny()


def test_nothing_goes_on_until_the_card_is_off_the_screen(qapp, pump, motion) -> None:
    card = ConfirmCard("Send?", timeout=5.0)
    visible: list[bool] = []
    card.finished.connect(lambda _: visible.append(card.isVisible()))
    card.show_card()
    card.allow()
    card.deny()  # the first answer counts
    assert visible == [] and card.isVisible() and card.result is True
    pump(LEAVE_MS / 1000 + 0.3)
    assert visible == [False]


def test_without_motion_the_card_comes_and_goes_at_once(qapp, motion) -> None:
    theme.set_reduced_motion(True)
    card = ConfirmCard("Send?", timeout=5.0)
    card.show_card()
    assert card.windowOpacity() == 1.0 and _gap(card) == (SCREEN_GAP, SCREEN_GAP)
    card.deny()
    assert not card.isVisible()


def test_the_session_waits_longer_than_the_card_takes_to_leave() -> None:
    from ydev_pilot.overlay.app import EVENT_POLL_MS
    from ydev_pilot.session.duplex import CARD_LEAVES_SECONDS

    assert CARD_LEAVES_SECONDS * 1000 >= LEAVE_MS + 2 * EVENT_POLL_MS


def test_the_reason_stands_below_the_question(qapp) -> None:
    text = 'Click "Send" in Mail? This sends something to other people.'
    widget = InlineConfirm("r1", text, ["Allow", "Deny"], locale="pt-BR")
    assert widget.findChild(QLabel, "confirmPrompt").text() == 'Clicar em "Send" em Mail?'
    assert widget.findChild(QLabel, "confirmReason").text() == (
        "Isso envia algo para outras pessoas."
    )
