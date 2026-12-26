"""Inline and standalone confirmation controls for risky actions."""

from __future__ import annotations

import re
import time

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QEventLoop,
    QObject,
    QPoint,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ydev_pilot.overlay import strings, theme
from ydev_pilot.overlay.theme import FONT_PX, Palette, font
from ydev_pilot.questions import localized, split_reason
from ydev_pilot.voice.commands import yes_or_no

DEFAULT_TIMEOUT = 15.0
#: The card takes the focus as it appears, so the next key of a person typing in another app
#: lands on it. Nothing allows the card until it has held the focus this long.
ARM_SECONDS = 0.8
TICK_MS = 100
MAX_PROMPT_WIDTH = 340
CARD_RADIUS = 28
#: The room around the card for its shadow, and inside it around the text.
SHADOW_ROOM = 24
PADDING = 22
#: From the visible card to the top and the right edge of the screen.
SCREEN_GAP = 16
ENTER_MS = 420
LEAVE_MS = 280
#: How far the card slides in from the side.
SLIDE = 36
#: A longer question scrolls, so the buttons stay on the screen.
MAX_PROMPT_HEIGHT = 260
_LONG_WORD = re.compile(r"\S{40,}")


def breakable(text: str) -> str:
    """Let a long word, such as an address, wrap instead of running out of the card."""
    return _LONG_WORD.sub(lambda word: "\u200b".join(word[0]), text)


def spoken_answer(text: str) -> bool | None:
    """Classify a short spoken confirmation. None means ask again.

    The rules live in voice.commands so that the live session and this card agree.
    """
    return yes_or_no(text)


def draw_card(painter: QPainter, body: QRect, palette: Palette) -> None:
    """Paint a card with a soft shadow, which needs SHADOW_ROOM around the body."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(0, 0, 0, 5 if palette.is_dark else 3))
    for grow in range(SHADOW_ROOM - 6, 0, -2):
        painter.drawRoundedRect(
            body.adjusted(-grow, 4 - grow, grow, 4 + grow), CARD_RADIUS + grow, CARD_RADIUS + grow
        )
    painter.setBrush(palette.panel_opaque)
    painter.setPen(QPen(palette.border, 1.0))
    painter.drawRoundedRect(QRectF(body).adjusted(0.5, 0.5, -0.5, -0.5), CARD_RADIUS, CARD_RADIUS)


# Input that a person made arrives from the window system and is spontaneous. An event that
# the program built itself, with sendEvent or postEvent, never answers a question.
_INPUT_EVENTS = frozenset(
    {
        QEvent.Type.KeyPress,
        QEvent.Type.KeyRelease,
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseButtonRelease,
        QEvent.Type.MouseButtonDblClick,
    }
)


_ALLOW_KEYS = frozenset({Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space, Qt.Key.Key_Y})
_now = time.monotonic


def _color(color) -> str:
    return f"rgba({color.red()},{color.green()},{color.blue()},{color.alpha()})"


class InlineConfirm(QWidget):
    """A keyboard-accessible confirmation embedded in the reply card."""

    answered = Signal(str, str)

    def __init__(
        self,
        response_id: str,
        prompt: str,
        options: list[str],
        *,
        palette: Palette | None = None,
        locale: str = strings.DEFAULT_LOCALE,
        wide: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        """wide gives the text and the buttons the full width of a card of their own."""
        super().__init__(parent)
        self._locale = strings.resolve_locale(locale)
        direction = strings.layout_direction(self._locale)
        self.setLayoutDirection(direction)
        self.response_id = response_id
        self.prompt = prompt
        self.options = options or ["Allow", "Deny"]
        self.buttons: list[QPushButton] = []
        self.resolved = False
        self._p = palette or Palette.system()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(strings.text(self._locale, "confirm_request_accessible"))

        label = QLabel(self)
        # What gets typed can look like markup. It has to be read as it is, not rendered.
        label.setTextFormat(Qt.TextFormat.PlainText)
        what, reason = split_reason(prompt)
        label.setText(breakable(localized(what, self._locale)))
        label.setObjectName("confirmPrompt")
        label.setWordWrap(True)
        label.setMaximumWidth(MAX_PROMPT_WIDTH)
        label.setAlignment(
            Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter
        )
        label.setAccessibleName(strings.text(self._locale, "confirm_prompt_accessible"))
        why = QLabel(self)
        why.setObjectName("confirmReason")
        why.setTextFormat(Qt.TextFormat.PlainText)
        why.setText(localized(reason, self._locale))
        why.setWordWrap(True)
        why.setMaximumWidth(MAX_PROMPT_WIDTH)
        why.setAlignment(label.alignment())
        why.setVisible(bool(reason))
        if wide:
            for text in (label, why):
                text.setFont(self.font())
                text.setFixedWidth(MAX_PROMPT_WIDTH)
                text.setMinimumHeight(max(0, text.heightForWidth(MAX_PROMPT_WIDTH)))

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(8)
        for index, option in enumerate(self.options):
            display_option = self._display_option(option)
            button = QPushButton(display_option, self)
            button.setObjectName("confirmPrimary" if index == 0 else "confirmSecondary")
            button.setAccessibleName(display_option)
            button.clicked.connect(lambda checked=False, value=option: self.choose(value))
            button.installEventFilter(self)
            self.buttons.append(button)
            buttons.addWidget(button, 1 if wide else 0)
        if not wide:
            buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self._fitting(label))
        layout.addWidget(why)
        layout.addSpacing(10 if wide else 3)
        layout.addLayout(buttons)
        self._apply_styles()

    def _fitting(self, label: QLabel) -> QWidget:
        label.setFont(self.font())
        height = label.heightForWidth(MAX_PROMPT_WIDTH)
        if height <= MAX_PROMPT_HEIGHT:
            return label
        area = QScrollArea(self)
        area.setObjectName("confirmScroll")
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        area.setWidgetResizable(True)
        area.setFixedSize(MAX_PROMPT_WIDTH + 20, MAX_PROMPT_HEIGHT)
        area.setWidget(label)
        area.viewport().setAutoFillBackground(False)
        return area

    def _display_option(self, option: str) -> str:
        key = {"allow": "allow", "deny": "deny"}.get(option.casefold())
        return strings.text(self._locale, key) if key is not None else option

    def choose(self, choice: str) -> None:
        if self.resolved:
            return
        self.resolved = True
        self.answered.emit(self.response_id, choice)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        return event.type() in _INPUT_EVENTS and not event.spontaneous()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not event.spontaneous():
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.choose(self.options[0])
            return
        if event.key() == Qt.Key.Key_Escape:
            self.choose(self.options[-1])
            return
        super().keyPressEvent(event)

    def _apply_styles(self) -> None:
        p = self._p
        self.setStyleSheet(
            f"""
            QScrollArea#confirmScroll {{ background: transparent; }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
            QScrollBar::handle:vertical {{
                background: {_color(p.border_strong)}; border-radius: 3px; min-height: 28px;
            }}
            QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
            QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
            QLabel#confirmPrompt {{ color: {_color(p.text)}; background: transparent; }}
            QLabel#confirmReason {{ color: {_color(p.text_dim)}; background: transparent; }}
            QPushButton {{
                border: 1px solid {_color(p.border if p.high_contrast else QColor(0, 0, 0, 0))};
                border-radius: {theme.CONTROL_RADIUS}px;
                padding: 8px 16px;
                color: {_color(p.text)};
                background: {_color(p.control)};
            }}
            QPushButton:hover {{ background: {_color(p.control_hover)}; }}
            QPushButton:focus {{ border-color: {_color(p.accent)}; }}
            QPushButton#confirmPrimary {{
                color: {_color(p.control_text)};
                background: {_color(p.control_active)};
                border-color: transparent;
                font-weight: 600;
            }}
            """
        )


class ConfirmCard(QWidget):
    """Standalone fallback. Enter allows, Escape denies, and timeout denies.

    Keys and clicks allow only once the card has held the focus for arm seconds, and a key held
    down never allows. A no counts at once.

    The card slides in at the top right of the screen. finished comes once it is off the screen
    again, so nothing gets done under it. answered comes at once, for who waits on their own.
    """

    finished = Signal(bool)
    answered = Signal(str, str)
    gone = Signal()

    def __init__(
        self,
        prompt: str,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        arm: float = ARM_SECONDS,
        palette: Palette | None = None,
        locale: str | None = None,
        response_id: str = "standalone",
        options: list[str] | None = None,
        activate: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._arm = arm
        self._activate = activate
        self._shown = 0.0
        self._home = QPoint()
        self._motion: QVariantAnimation | None = None
        # Clicks wait from the moment the card appears, keys also each time it gets the focus.
        self._clicks_at = self._keys_at = _now() + arm
        self._p = palette or Palette.system()
        self._locale = strings.resolve_locale(locale or strings.system_locale())
        self.setLayoutDirection(strings.layout_direction(self._locale))
        self.prompt = prompt
        self.timeout = timeout
        self.result: bool | None = None
        self.resolved = False
        self._remaining = timeout
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, not activate)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setWindowTitle(strings.PRODUCT_NAME)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFont(font(FONT_PX))

        self._inline = InlineConfirm(
            response_id,
            prompt,
            options or ["Allow", "Deny"],
            palette=self._p,
            locale=self._locale,
            wide=True,
            parent=self,
        )
        self._inline.answered.connect(self._answered)
        self._allow, self._deny = self._inline.buttons[0], self._inline.buttons[-1]
        for widget in (self._inline, self._allow):
            widget.installEventFilter(self)
        self._label = self._inline.findChild(QLabel, "confirmPrompt")
        layout = QVBoxLayout(self)
        edge = SHADOW_ROOM + PADDING
        layout.setContentsMargins(edge, edge - 4, edge, edge)
        layout.addWidget(self._inline)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)
        self.adjustSize()

    @property
    def remaining(self) -> float:
        return self._remaining

    @property
    def response_id(self) -> str:
        return self._inline.response_id

    @property
    def buttons(self) -> list[QPushButton]:
        return self._inline.buttons

    def show_card(self) -> None:
        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self.adjustSize()
        if screen is not None:
            geometry = screen.availableGeometry()
            self._home = QPoint(
                geometry.right() + 1 - self.width() + SHADOW_ROOM - SCREEN_GAP,
                geometry.top() - SHADOW_ROOM + SCREEN_GAP,
            )
        self._clicks_at = self._keys_at = _now() + self._arm
        self._place(0.0)
        self.show()
        self.raise_()
        if self._activate:
            self.activateWindow()
        self.setFocus()
        self._move_to(1.0, ENTER_MS, QEasingCurve.Type.OutQuint)
        if self.timeout > 0:
            self._timer.start()

    def _place(self, shown: float) -> None:
        """Put the card between hidden, 0, and in its place, 1."""
        self._shown = shown
        self.setWindowOpacity(shown)
        self.move(self._home + QPoint(round((1.0 - shown) * SLIDE), 0))

    def _move_to(self, shown: float, duration: int, curve: QEasingCurve.Type) -> None:
        """Glide there from wherever the card is now."""
        if self._motion is not None:
            self._motion.stop()
            self._motion = None
        if theme.reduced_motion() or not self.isVisible():
            self._arrived(shown)
            return
        motion = QVariantAnimation(self)
        motion.setStartValue(self._shown)
        motion.setEndValue(shown)
        motion.setDuration(duration)
        motion.setEasingCurve(curve)
        motion.valueChanged.connect(self._place)
        motion.finished.connect(lambda: self._arrived(shown))
        self._motion = motion
        motion.start()

    def _arrived(self, shown: float) -> None:
        self._motion = None
        self._place(shown)
        if shown == 0.0:
            self.hide()
            if self.result is not None:
                self.finished.emit(self.result)
            self.gone.emit()

    def dismiss(self) -> None:
        """Take the card away without an answer: it was given another way."""
        if self.resolved:
            return
        self.resolved = self._inline.resolved = True
        self._timer.stop()
        self._move_to(0.0, LEAVE_MS, QEasingCurve.Type.InOutCubic)

    def _armed(self, *, keys: bool) -> bool:
        return _now() >= (self._keys_at if keys else self._clicks_at)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        """Until the card is armed, the Allow button and the Enter key of the question wait."""
        if isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
            allows = event.key() in _ALLOW_KEYS
            return allows and (event.isAutoRepeat() or not self._armed(keys=True))
        return watched is self._allow and event.type() in _INPUT_EVENTS and not self._armed(
            keys=False
        )

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.WindowActivate:
            self._keys_at = _now() + self._arm
        return super().event(event)

    def allow(self) -> None:
        self._finish(True)

    def deny(self) -> None:
        self._finish(False)

    def answer(self, text: str) -> bool:
        verdict = spoken_answer(text)
        if verdict is None:
            return False
        self._finish(verdict)
        return True

    def _answered(self, response_id: str, choice: str) -> None:
        allowed = choice == self._inline.options[0]
        if self.resolved:
            return
        if allowed and not self._armed(keys=False):
            self._inline.resolved = False
            return
        self._finish(allowed, choice)

    def _finish(self, result: bool, choice: str = "") -> None:
        if self.resolved:
            return
        self.resolved = True
        self.result = result
        self._inline.resolved = True
        self._timer.stop()
        options = self._inline.options
        self.answered.emit(self.response_id, choice or options[0 if result else -1])
        self._move_to(0.0, LEAVE_MS, QEasingCurve.Type.InOutCubic)

    def _tick(self) -> None:
        self._remaining = max(0.0, self._remaining - TICK_MS / 1000.0)
        self.update()
        if self._remaining <= 0:
            self.deny()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if not event.spontaneous():
            return
        allows = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) or event.text().lower() == "y"
        if allows and (event.isAutoRepeat() or not self._armed(keys=True)):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.allow()
        elif event.key() == Qt.Key.Key_Escape:
            self.deny()
        elif event.text().lower() in ("y", "n"):
            self._finish(event.text().lower() == "y")
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self.resolved:
            self.deny()
        super().closeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        room = SHADOW_ROOM
        body = QRect(room, room, self.width() - 2 * room, self.height() - 2 * room)
        painter = QPainter(self)
        draw_card(painter, body, self._p)
        if self.timeout > 0:
            ratio = max(0.0, min(1.0, self._remaining / self.timeout))
            width = (body.width() - 2.0 * CARD_RADIUS) * ratio
            x = body.left() + float(CARD_RADIUS)
            if self.layoutDirection() is Qt.LayoutDirection.RightToLeft:
                x = body.right() - CARD_RADIUS - width
            bar = QRectF(x, body.bottom() - 7.0, width, 2.0)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._p.accent if ratio > 0.25 else self._p.error)
            painter.drawRoundedRect(bar, 1.0, 1.0)


def ask_confirm(
    prompt: str, *, timeout: float = DEFAULT_TIMEOUT, parent: QWidget | None = None
) -> bool:
    """Show a standalone confirmation and block its GUI thread until resolved."""
    card = ConfirmCard(prompt, timeout=timeout, parent=parent)
    outcome: list[bool] = []
    card.finished.connect(outcome.append)
    card.show_card()
    if not outcome:
        loop = QEventLoop()
        card.finished.connect(loop.quit)
        loop.exec()
    card.deleteLater()
    return bool(outcome and outcome[0])
