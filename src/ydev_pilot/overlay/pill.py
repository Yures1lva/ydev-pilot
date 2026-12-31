"""The floating duplex bar, streamed reply card, and action status chips."""

from __future__ import annotations

import math
import sys
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QGuiApplication,
    QHideEvent,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QRegion,
    QScreen,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSizePolicy,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ydev_pilot.interfaces import Bar
from ydev_pilot.overlay import icons, morph, strings, theme, timeline
from ydev_pilot.overlay.carry import LAND_MS, Carried, Speed, side
from ydev_pilot.overlay.confirm import InlineConfirm
from ydev_pilot.overlay.dots import WindowDots
from ydev_pilot.overlay.face import Face, StatusFace
from ydev_pilot.overlay.hands import Hands, gesture_for
from ydev_pilot.overlay.theme import Palette, Status, font, rgba

PILL_MAX_WIDTH = 800
WINDOW_HEIGHT = 640
"""Room for the bar and the tallest card."""
SCREEN_GAP = 12
BOTTOM_GAP = 28
DRAG_DISTANCE = 4
CARD_GAP = 2
ANSWER_RETENTION_MS = 12_000
DEFAULT_RETENTION_MS = 6_000
ORB_SIZE = 80
#: The head, and room for the hands below it.
ORB_HEIGHT = 108
#: The clear margin beside the head may be over the edge of the screen.
ORB_OVER = 11
ORB_FACE = 23.0
ORB_HANDS = 25.0
#: How long the face stays happy after a task that did something.
HAPPY_MS = 2_200
CAPTION_MAX_WIDTH = 350
CAPTION_LINES = 3
CAPTION_PAD = 14
CAPTION_STOP = 36
TRANSCRIPT_MIN_WIDTH = 55
STATUS_LABEL_MIN_WIDTH = 64
FIELD_MIN_WIDTH = 72
FIELD_MAX_WIDTH = 320
FIELD_TEXT_PADDING = 28
MIC_CHIP_HEIGHT = 38
MIC_LABEL_MIN_WIDTH = 28
# The painter's hinted text width can differ from the font metrics by a fraction of a pixel.
MIC_LABEL_SLACK = 2
MIC_ICON = 18
MIC_ICON_X = 10
MIC_LABEL_X = MIC_ICON_X + MIC_ICON + 6
MIC_BARS_GAP = 6
MIC_BARS_WIDTH = 16
MIC_TRAILING_PAD = 12
# Leading pad, gap, level bars and trailing pad around the label.
MIC_CHIP_FRAME_WIDTH = MIC_LABEL_X + MIC_BARS_GAP + MIC_BARS_WIDTH + MIC_TRAILING_PAD
TAKEOVER_PILL_HEIGHT = 36
TAKEOVER_ICON_BOX = 22
TAKEOVER_LEADING_PAD = 10
TAKEOVER_ICON_GAP = 8
TAKEOVER_TRAILING_PAD = 16
TAKEOVER_FRAME_WIDTH = (
    theme.PANEL_MARGIN * 2
    + TAKEOVER_LEADING_PAD
    + TAKEOVER_ICON_BOX
    + TAKEOVER_ICON_GAP
    + TAKEOVER_TRAILING_PAD
)


def css(color: QColor) -> str:
    return f"rgba({color.red()},{color.green()},{color.blue()},{color.alpha()})"


def rule(selector: str, *declarations: str) -> str:
    return f"{selector} {{ {'; '.join(declarations)}; }}"


class GlassPanel(QWidget):
    """One rounded glass surface with a clear margin."""

    def __init__(
        self,
        palette: Palette,
        radius: int,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.palette = palette
        self.radius = radius
        self._fade: QVariantAnimation | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def fade(self, visible: bool) -> None:
        """Appear or disappear in place. A new fade starts at the opacity of a running one."""
        if self._fade is not None and self._fade.endValue() == float(visible):
            return
        effect = self.graphicsEffect()
        start = effect.opacity() if effect is not None else float(self.isVisibleTo(self.parent()))
        if self._fade is not None:
            self._fade.stop()
            self._fade = None
        if theme.reduced_motion() or start == float(visible):
            self._finish_fade(visible)
            return
        if effect is None:
            effect = QGraphicsOpacityEffect(self)
            effect.setOpacity(start)
            self.setGraphicsEffect(effect)
        self.show()
        fade = QVariantAnimation(self)
        fade.setStartValue(start)
        fade.setEndValue(float(visible))
        fade.setDuration(theme.TRANSITION_MS)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade.valueChanged.connect(effect.setOpacity)
        fade.finished.connect(lambda: self._finish_fade(visible))
        self._fade = fade
        fade.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def _finish_fade(self, visible: bool) -> None:
        self._fade = None
        self.setGraphicsEffect(None)
        self.setVisible(visible)

    @property
    def body_rect(self) -> QRect:
        margin = theme.PANEL_MARGIN
        return self.rect().adjusted(margin, margin - 2, -margin, -margin)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        theme.draw_glass(
            painter,
            self.body_rect,
            self.radius,
            self.palette.panel,
            self.palette.border,
        )


class IdleOrb(GlassPanel):
    """The floating icon: what is left of the bar while nothing needs it."""

    activated = Signal()

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(palette, theme.PILL_RADIUS, parent)
        self.setFixedSize(ORB_SIZE, ORB_HEIGHT)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(strings.text(strings.DEFAULT_LOCALE, "show_ydev_pilot"))
        self.setToolTip(strings.text(strings.DEFAULT_LOCALE, "show_ydev_pilot"))
        self.face = Face(self)
        self.hands = Hands(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # Left presses propagate to Pill, which drags the window and expands on a click.
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activated.emit()
            return
        super().keyPressEvent(event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.face.wake()
        self.hands.wake()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self.face.sleep()
        self.hands.sleep()

    def paintEvent(self, event) -> None:  # noqa: N802
        self.draw(QPainter(self))

    def draw(self, painter: QPainter) -> None:
        middle, radius = self.face_place()
        # The head is before the hands, so that they come out from behind it.
        self.hands.paint(painter, middle + QPointF(0.0, 1.78 * radius), ORB_HANDS)
        self.face.paint(painter, middle, radius)

    def face_place(self) -> tuple[QPointF, float]:
        body = QRectF(self.body_rect)
        return QPointF(body.center().x(), body.top() + 1.3 * ORB_FACE), ORB_FACE


class StatusLabel(QLabel):
    """The state in the bar. While the hands do something, they show in its place."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.hands = Hands(self)

    def showEvent(self, event: QShowEvent) -> None:  # noqa: N802
        super().showEvent(event)
        self.hands.wake()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        super().hideEvent(event)
        self.hands.sleep()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if self.hands.shown <= 0.0:
            super().paintEvent(event)
            return
        size = min(self.width() / 2.5, self.height() / 1.5)
        self.hands.paint(QPainter(self), QPointF(self.width() / 2, self.height() / 2), size)


def _text_button(p: Any) -> list[str]:
    return [
        rule(
            "QToolButton#textButton",
            f"color: {css(p.accent)}",
            "background: transparent",
            "border: 1px solid transparent",
            "border-radius: 8px",
            "padding: 2px 8px",
            "font-weight: 600",
        ),
        rule("QToolButton#textButton:hover", f"background: {css(p.control_hover)}"),
        rule("QToolButton#textButton:focus", f"border-color: {css(p.accent)}"),
    ]


def _details_button(parent: QWidget) -> QToolButton:
    """Opens the timeline. It shows beside the end of a task."""
    button = QToolButton(parent)
    button.setObjectName("textButton")
    button.setFont(font(theme.FONT_PX))
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.hide()
    return button


class Caption(GlassPanel):
    """What is heard, and then the answer, beside the icon."""

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(palette, theme.CARD_RADIUS, parent)
        self._text = ""
        self._keep_end = False
        self.label = QLabel(self)
        self.label.setObjectName("caption")
        self.label.setFont(font(theme.FONT_PX))
        self.label.setWordWrap(True)
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.stop = QToolButton(self)
        self.stop.setObjectName("iconButton")
        self.stop.setIconSize(QSize(20, 20))
        self.stop.setIcon(icons.icon("stop", palette.text))
        self.stop.hide()
        self.details = _details_button(self)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hide()

    @property
    def text(self) -> str:
        return self._text

    def set_text(self, text: str, *, partial: bool, keep_end: bool) -> None:
        self._text = " ".join(text.split())
        self._keep_end = keep_end
        self.setAccessibleName(self._text)
        self.label.setProperty("partial", partial)
        self.label.style().unpolish(self.label)
        self.label.style().polish(self.label)

    def fit(self, room: int) -> QSize:
        """Lay the text out in this width at most, and return the size of the panel."""
        margin = theme.PANEL_MARGIN
        beside = next((one for one in (self.stop, self.details) if one.isVisibleTo(self)), None)
        button = 0 if beside is None else CAPTION_STOP
        if beside is self.details:
            button = self.details.sizeHint().width()
        frame = 2 * (margin + CAPTION_PAD) + (button + 8 if button else 0)
        metrics = self.label.fontMetrics()
        widest = max(room - frame, 40)

        def size(text: str) -> QSize:
            box = QRect(0, 0, widest, 10_000)
            return metrics.boundingRect(box, int(Qt.TextFlag.TextWordWrap), text).size()

        shown, words = self._text, self._text.split()
        limit = size("\n".join("a" * CAPTION_LINES)).height()
        while len(words) > 1 and size(shown).height() > limit:
            # Speech shows its latest words, an answer its first ones.
            words = words[1:] if self._keep_end else words[:-1]
            shown = f"… {' '.join(words)}" if self._keep_end else f"{' '.join(words)}…"
        needed = size(shown)
        wide = min(needed.width() + 4, widest)
        high = max(min(needed.height(), limit) + 2, CAPTION_STOP)
        self.label.setText(shown)
        self.label.setGeometry(margin + CAPTION_PAD, margin - 2 + 10, wide, high)
        if beside is not None:
            beside.setGeometry(
                margin + CAPTION_PAD + wide + 8,
                margin - 2 + 10 + (high - CAPTION_STOP) // 2,
                button,
                CAPTION_STOP,
            )
        return QSize(wide + frame, high + 20 + 2 * margin - 2)


class ElidedLabel(QLabel):
    """Keep the source text while presenting an elided single line."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = text

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        self._refresh()

    def text(self) -> str:
        return self._full_text

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refresh()

    def _refresh(self) -> None:
        elide = (
            Qt.TextElideMode.ElideLeft
            if self.layoutDirection() is Qt.LayoutDirection.RightToLeft
            else Qt.TextElideMode.ElideRight
        )
        display = self.fontMetrics().elidedText(
            self._full_text,
            elide,
            max(1, self.width() - 2),
        )
        QLabel.setText(self, display)


class CommandLineEdit(QLineEdit):
    cancel_pressed = Signal()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.clear()
            self.cancel_pressed.emit()
            return
        super().keyPressEvent(event)


class FadingLabel(QLabel):
    """A word-wrapped label that softens clipped text at its lower edge."""

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._p = palette
        self.fade_enabled = True

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        # heightForWidth() lays the text out again, which would ask for the next paint.
        wrapped = self.fontMetrics().boundingRect(
            QRect(0, 0, self.width(), 0), Qt.TextFlag.TextWordWrap, self.text()
        )
        if not self.fade_enabled or wrapped.height() <= self.height():
            return
        fade_height = min(18, self.height())
        gradient = QLinearGradient(0, self.height() - fade_height, 0, self.height())
        gradient.setColorAt(0.0, rgba(self._p.panel, 0))
        gradient.setColorAt(1.0, self._p.panel)
        painter = QPainter(self)
        painter.fillRect(0, self.height() - fade_height, self.width(), fade_height, gradient)


class MicWaveButton(QAbstractButton):
    """A microphone toggle whose five bars follow the live RMS level."""

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._p = palette
        self._level = 0.0
        self._by_key = False
        self._label = strings.mic_label(strings.DEFAULT_LOCALE)
        self.setFont(font(theme.FONT_SMALL_PX, theme.FONT_WEIGHT))
        self.setCheckable(True)
        self.setFixedSize(self.width_for(self._label), MIC_CHIP_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(strings.text(strings.DEFAULT_LOCALE, "mute_microphone"))
        self.setToolTip(strings.text(strings.DEFAULT_LOCALE, "mute_microphone"))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    @property
    def label(self) -> str:
        return self._label

    def set_label(self, label: str) -> None:
        """Show another word for the microphone. The chip widens to keep the whole label."""
        self._label = label
        self.setFixedSize(self.width_for(label), MIC_CHIP_HEIGHT)
        self.update()

    def width_for(self, label: str) -> int:
        """The chip width that fits a label beside the level bars."""
        metrics = self.fontMetrics()
        text = max(metrics.horizontalAdvance(label), metrics.boundingRect(label).width())
        return max(MIC_LABEL_MIN_WIDTH, math.ceil(text) + MIC_LABEL_SLACK) + MIC_CHIP_FRAME_WIDTH

    def label_rect(self) -> QRect:
        """The visual box the label is painted in beside the level bars."""
        logical = QRect(MIC_LABEL_X, 0, self.width() - MIC_CHIP_FRAME_WIDTH, self.height())
        return QStyle.visualRect(self.layoutDirection(), self.rect(), logical)

    def bars_rect(self) -> QRect:
        """The visual box occupied by the five level bars."""
        logical = QRect(
            self.width() - MIC_TRAILING_PAD - MIC_BARS_WIDTH,
            0,
            MIC_BARS_WIDTH,
            self.height(),
        )
        return QStyle.visualRect(self.layoutDirection(), self.rect(), logical)

    @property
    def level(self) -> float:
        return self._level

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, float(level)))
        self.update()

    def focusInEvent(self, event) -> None:  # noqa: N802
        # The window gives its first control the focus when it opens. That needs no ring.
        self._by_key = event.reason() in (
            Qt.FocusReason.TabFocusReason,
            Qt.FocusReason.BacktabFocusReason,
        )
        super().focusInEvent(event)

    def focusOutEvent(self, event) -> None:  # noqa: N802
        self._by_key = False
        super().focusOutEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setLayoutDirection(self.layoutDirection())
        muted = self.isChecked()
        ink = self._p.error if muted else self._p.listening
        painter.setBrush(rgba(ink, 46 if self.underMouse() else 30))
        painter.setPen(QPen(self._p.accent, 1.0) if self._by_key else Qt.PenStyle.NoPen)
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 18, 18)
        picture = QRect(MIC_ICON_X, (self.height() - MIC_ICON) // 2, MIC_ICON, MIC_ICON)
        painter.drawPixmap(
            QStyle.visualRect(self.layoutDirection(), self.rect(), picture),
            icons.pixmap("mic_off" if muted else "mic", ink, MIC_ICON),
        )
        label_rect = self.label_rect()
        painter.setFont(self.font())
        painter.setPen(self._p.text)
        painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, self._label)

        painter.setPen(QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        baseline = self.height() / 2
        pattern = (0.45, 0.75, 1.0, 0.7, 0.4)
        visible_level = 0.08 if self.isChecked() else max(0.12, self._level)
        logical_label = QRect(
            MIC_LABEL_X,
            0,
            self.width() - MIC_CHIP_FRAME_WIDTH,
            self.height(),
        )
        for index, multiplier in enumerate(pattern):
            height = 3.0 + 11.0 * visible_level * multiplier
            x = logical_label.right() + 1 + MIC_BARS_GAP + index * 4.0
            if self.layoutDirection() is Qt.LayoutDirection.RightToLeft:
                x = self.width() - 1 - x
            painter.drawLine(int(x), int(baseline - height / 2), int(x), int(baseline + height / 2))


class ActionState(str, Enum):
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class ActionChip(QWidget):
    """A compact command label with spinner, check, or cross state."""

    def __init__(
        self,
        command: dict,
        palette: Palette,
        locale: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.command_id = str(command.get("id", ""))
        self.kind = str(command.get("kind", ""))
        self.label = str(command.get("label") or strings.text(locale, "route_act"))
        self.state = ActionState.RUNNING
        self._p = palette
        self._phase = 0
        self._timer = QTimer(self)
        self._timer.setInterval(45)
        self._timer.timeout.connect(self._tick)
        if not theme.reduced_motion():
            self._timer.start()
        self.setFixedHeight(28)
        self.setAccessibleName(strings.format_text(locale, "action_accessible", label=self.label))

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(min(220, self.fontMetrics().horizontalAdvance(self.label) + 42), 28)

    def set_result(self, ok: bool) -> None:
        self.state = ActionState.DONE if ok else ActionState.FAILED
        self._timer.stop()
        self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 24) % 360
        self.update()

    def _visual_rect(self, logical: QRect) -> QRect:
        return QStyle.visualRect(self.layoutDirection(), self.rect(), logical)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setLayoutDirection(self.layoutDirection())
        painter.setBrush(self._p.control)
        painter.setPen(QPen(self._p.border, 1.0))
        painter.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 13, 13)
        state_rect = self._visual_rect(
            self.rect().adjusted(8, 8, -self.width() + 20, -8)
        )
        indicator_rect = self._visual_rect(QRect(8, 7, 14, 14))
        center = state_rect.center()
        if self.state is ActionState.RUNNING:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(
                QPen(self._p.acting, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            )
            painter.drawArc(QRectF(indicator_rect), self._phase * 16, 230 * 16)
        elif self.state is ActionState.DONE:
            painter.setPen(
                QPen(
                    self._p.listening,
                    2.0,
                    Qt.PenStyle.SolidLine,
                    Qt.PenCapStyle.RoundCap,
                )
            )
            painter.drawLine(center.x() - 4, center.y(), center.x() - 1, center.y() + 3)
            painter.drawLine(center.x() - 1, center.y() + 3, center.x() + 5, center.y() - 4)
        else:
            painter.setPen(
                QPen(self._p.error, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            )
            painter.drawLine(center.x() - 4, center.y() - 4, center.x() + 4, center.y() + 4)
            painter.drawLine(center.x() + 4, center.y() - 4, center.x() - 4, center.y() + 4)
        painter.setPen(self._p.text)
        painter.setFont(font(theme.FONT_SMALL_PX, theme.FONT_WEIGHT))
        text_rect = self._visual_rect(self.rect().adjusted(28, 0, -10, 0))
        rtl = self.layoutDirection() is Qt.LayoutDirection.RightToLeft
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignVCenter
            | Qt.AlignmentFlag.AlignLeading,
            self.fontMetrics().elidedText(
                self.label,
                Qt.TextElideMode.ElideLeft if rtl else Qt.TextElideMode.ElideRight,
                max(1, self.width() - 38),
            ),
        )


class TakeoverPill(GlassPanel):
    """Dedicated status pill shown while human mouse movement pauses an active task."""

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(palette, TAKEOVER_PILL_HEIGHT // 2, parent)
        self._locale = strings.DEFAULT_LOCALE
        self._key = "takeover_paused"
        self._text = strings.text(self._locale, self._key)
        self.setObjectName("takeoverPill")
        self.setFont(font(theme.FONT_PX, QFont.Weight.DemiBold))
        body_height = max(TAKEOVER_PILL_HEIGHT, self.fontMetrics().height() + 14)
        self.radius = body_height // 2
        self.setFixedHeight(body_height + theme.PANEL_MARGIN * 2 - 2)
        self.setAccessibleName(self._text)
        self.setToolTip(self._text)
        self.hide()

    @property
    def text(self) -> str:
        return self._text

    def set_locale(self, locale: str) -> None:
        self._locale = strings.resolve_locale(locale)
        self.setLayoutDirection(strings.layout_direction(self._locale))
        self._show_text()

    def set_held(self, held: bool) -> None:
        """Tell a pause of the button, which waits for Resume, from one of a moved mouse."""
        self._key = "paused_by_you" if held else "takeover_paused"
        self._show_text()

    def _show_text(self) -> None:
        self._text = strings.text(self._locale, self._key)
        self.setAccessibleName(self._text)
        self.setToolTip(self._text)
        self.updateGeometry()
        self.update()

    def preferred_width(self) -> int:
        metrics = self.fontMetrics()
        text_width = max(
            metrics.horizontalAdvance(self._text),
            metrics.boundingRect(self._text).width(),
        )
        return math.ceil(text_width) + 4 + TAKEOVER_FRAME_WIDTH

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.preferred_width(), self.height())

    def icon_rect(self) -> QRect:
        """The visual box occupied by the pause indicator badge."""
        body = self.body_rect
        logical = QRect(
            body.left() + TAKEOVER_LEADING_PAD,
            body.top() + (body.height() - TAKEOVER_ICON_BOX) // 2,
            TAKEOVER_ICON_BOX,
            TAKEOVER_ICON_BOX,
        )
        return QStyle.visualRect(self.layoutDirection(), body, logical)

    def text_rect(self) -> QRect:
        """The visual box occupied by the localized takeover label."""
        body = self.body_rect
        left = body.left() + TAKEOVER_LEADING_PAD + TAKEOVER_ICON_BOX + TAKEOVER_ICON_GAP
        width = max(1, body.right() - TAKEOVER_TRAILING_PAD - left + 1)
        logical = QRect(left, body.top(), width, body.height())
        return QStyle.visualRect(self.layoutDirection(), body, logical)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setLayoutDirection(self.layoutDirection())
        theme.draw_glass(
            painter,
            self.body_rect,
            self.radius,
            self.palette.takeover_bg,
            self.palette.takeover_border,
        )

        icon_box = self.icon_rect()
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(rgba(self.palette.paused, 44))
        painter.drawEllipse(QRectF(icon_box))

        cx = icon_box.left() + icon_box.width() / 2.0
        cy = icon_box.top() + icon_box.height() / 2.0
        bar_w, bar_h, gap = 2.6, 10.0, 3.2
        painter.setBrush(self.palette.paused)
        painter.drawRoundedRect(
            QRectF(cx - gap / 2.0 - bar_w, cy - bar_h / 2.0, bar_w, bar_h), 1.2, 1.2
        )
        painter.drawRoundedRect(QRectF(cx + gap / 2.0, cy - bar_h / 2.0, bar_w, bar_h), 1.2, 1.2)

        label_box = self.text_rect()
        rtl = self.layoutDirection() is Qt.LayoutDirection.RightToLeft
        elide = Qt.TextElideMode.ElideLeft if rtl else Qt.TextElideMode.ElideRight
        display = self.fontMetrics().elidedText(self._text, elide, max(1, label_box.width()))
        painter.setFont(self.font())
        painter.setPen(self.palette.takeover_text)
        painter.drawText(
            label_box,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeading,
            display,
        )


@dataclass
class Exchange:
    request: str
    reply: str
    route: str
    status: str = "streaming"


class ReplyCard(GlassPanel):
    """A streamed response with recent history, action chips, and inline confirm."""

    confirm_answered = Signal(str, str)
    expired = Signal()
    collapsed_line_limit = 4

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(palette, theme.CARD_RADIUS, parent)
        self.exchanges: deque[Exchange] = deque(maxlen=5)
        self.action_chips: dict[str, ActionChip] = {}
        self.current_response_id = ""
        self.current_route = ""
        self.current_text = ""
        self._locale = strings.DEFAULT_LOCALE
        self.expanded = False
        self.is_streaming = False
        #: Set while the caption beside the icon shows the answer instead.
        self.quiet = False
        self.confirm: InlineConfirm | None = None
        self.retention_timer = QTimer(self)
        self.retention_timer.setSingleShot(True)
        self.retention_timer.timeout.connect(self._retained)
        #: Whoever points at the end of a task is about to read it or to press Details.
        self.pointed_at: Callable[[], bool] = lambda: False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(strings.text(self._locale, "reply_accessible"))

        self._title = QLabel(strings.PRODUCT_NAME, self)
        self._title.setObjectName("replyTitle")
        self._route = QLabel("", self)
        self._route.setObjectName("replyRoute")
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.addWidget(self._title)
        header.addStretch(1)
        header.addWidget(self._route)
        self.details = _details_button(self)
        header.addWidget(self.details)

        self._text = FadingLabel(palette, self)
        self._text.setObjectName("replyText")
        self._text.setWordWrap(True)
        self._text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._chips = QWidget(self)
        self._chips_layout = QHBoxLayout(self._chips)
        self._chips_layout.setContentsMargins(0, 0, 0, 0)
        self._chips_layout.setSpacing(6)
        self._chips_layout.addStretch(1)
        self._confirm_slot = QVBoxLayout()
        self._confirm_slot.setContentsMargins(0, 0, 0, 0)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 22, 28, 24)
        layout.setSpacing(8)
        layout.addLayout(header)
        layout.addWidget(self._text)
        layout.addWidget(self._chips)
        layout.addLayout(self._confirm_slot)
        self._apply_styles()
        self._set_line_limit()
        self.hide()

    @property
    def is_current(self) -> bool:
        """Whether an answer is on its way, or was finished a moment ago."""
        return self.is_streaming or self.retention_timer.isActive()

    @property
    def has_details(self) -> bool:
        """Whether a task ended here, so that there is more to tell. A spoken answer has none."""
        return (
            self.is_current and not self.is_streaming
            and self.current_route in {"act", "show", "error"}
        )  # fmt: skip

    def _retained(self) -> None:
        if self.pointed_at():
            self.retention_timer.start()
            return
        self.fade(False)
        self.expired.emit()

    def fade(self, visible: bool) -> None:
        super().fade(visible and not self.quiet)

    def begin(self, response_id: str, route: str, request: str) -> None:
        self.retention_timer.stop()
        self.current_response_id = response_id
        self.current_route = route
        self.current_text = ""
        self.expanded = False
        self.is_streaming = True
        self.exchanges.append(Exchange(request=request, reply="", route=route))
        self._route.setText(self._route_label(route))
        self.details.hide()
        self._clear_actions()
        self.clear_confirm()
        self._refresh_text()
        self.fade(True)

    def append_text(self, delta: str) -> None:
        self.current_text += delta
        if self.exchanges:
            self.exchanges[-1].reply = self.current_text
        self._refresh_text()
        self.fade(True)

    def finish_text(self, text: str) -> None:
        self.current_text = text
        if self.exchanges:
            self.exchanges[-1].reply = text
        self._refresh_text()

    def finish(self, status: str) -> None:
        self.is_streaming = False
        if self.exchanges:
            self.exchanges[-1].status = status
        if status == "failed":
            self._route.setText(strings.text(self._locale, "route_failed"))
        interval = ANSWER_RETENTION_MS if self.current_route == "answer" else DEFAULT_RETENTION_MS
        self.retention_timer.setInterval(interval)
        if not self.expanded and self.confirm is None:
            self.retention_timer.start()
        self.details.setVisible(self.current_route in {"act", "show", "error"})

    def set_actions(self, commands: list[dict]) -> None:
        self._clear_actions()
        for command in commands:
            chip = ActionChip(command, self.palette, self._locale, self._chips)
            self.action_chips[chip.command_id] = chip
            self._chips_layout.insertWidget(self._chips_layout.count() - 1, chip)
        self._chips.setVisible(bool(commands))
        self.fade(True)

    def set_results(self, results: list[dict]) -> None:
        for result in results:
            chip = self.action_chips.get(str(result.get("id", "")))
            if chip is not None:
                chip.set_result(bool(result.get("ok")))

    def show_confirm(self, response_id: str, prompt: str, options: list[str]) -> None:
        self.clear_confirm()
        self.retention_timer.stop()
        confirm = InlineConfirm(
            response_id,
            prompt,
            options,
            palette=self.palette,
            locale=self._locale,
            parent=self,
        )
        confirm.answered.connect(self._on_confirm_answered)
        self.confirm = confirm
        self._confirm_slot.addWidget(confirm)
        confirm.show()
        self.fade(True)
        confirm.setFocus(Qt.FocusReason.OtherFocusReason)

    def clear_confirm(self) -> None:
        if self.confirm is None:
            return
        self._confirm_slot.removeWidget(self.confirm)
        self.confirm.hide()  # deleteLater alone can leave it in the next picture
        self.confirm.deleteLater()
        self.confirm = None

    def reset(self) -> None:
        self.retention_timer.stop()
        self.exchanges.clear()
        self.current_response_id = ""
        self.current_route = ""
        self.current_text = ""
        self.expanded = False
        self.is_streaming = False
        self._clear_actions()
        self.clear_confirm()
        self.hide()

    def set_locale(self, locale: str) -> None:
        self._locale = strings.resolve_locale(locale)
        direction = strings.layout_direction(self._locale)
        self.setLayoutDirection(direction)
        start = Qt.AlignmentFlag.AlignLeading
        self._title.setAlignment(start | Qt.AlignmentFlag.AlignVCenter)
        self._route.setAlignment(start | Qt.AlignmentFlag.AlignVCenter)
        self._text.setAlignment(start | Qt.AlignmentFlag.AlignVCenter)
        self.setAccessibleName(strings.text(self._locale, "reply_accessible"))
        self.details.setText(timeline.words(self._locale)["details"])
        if self.current_route:
            failed = bool(self.exchanges and self.exchanges[-1].status == "failed")
            key = "route_failed" if failed else None
            self._route.setText(
                strings.text(self._locale, key)
                if key is not None
                else self._route_label(self.current_route)
            )
        self._refresh_text()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        # Pill drags the window; a click without a drag expands or folds the card.
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
            and self.confirm is None
        ):
            self._toggle_expanded()
            return
        super().keyPressEvent(event)

    def _toggle_expanded(self) -> None:
        self.expanded = not self.expanded
        if self.expanded:
            self.retention_timer.stop()
        elif self.current_response_id:
            self.retention_timer.start()
        self._refresh_text()

    def _on_confirm_answered(self, response_id: str, choice: str) -> None:
        self.confirm_answered.emit(response_id, choice)
        self.clear_confirm()

    def _refresh_text(self) -> None:
        if self.expanded:
            blocks = []
            for exchange in self.exchanges:
                if exchange.request:
                    blocks.append(
                        f'{strings.text(self._locale, "history_you")}: {exchange.request}'
                    )
                if exchange.reply:
                    blocks.append(f"{strings.PRODUCT_NAME}: {exchange.reply}")
            self._text.setText("\n".join(blocks))
        else:
            self._text.setText(self.current_text)
        self._set_line_limit()
        self.updateGeometry()

    def _set_line_limit(self) -> None:
        lines = 14 if self.expanded else self.collapsed_line_limit
        self._text.fade_enabled = not self.expanded
        self._text.setMaximumHeight(self._text.fontMetrics().lineSpacing() * lines + 4)

    def _clear_actions(self) -> None:
        for chip in self.action_chips.values():
            self._chips_layout.removeWidget(chip)
            chip.hide()
            chip.deleteLater()
        self.action_chips.clear()
        self._chips.hide()

    def _route_label(self, route: str) -> str:
        key = {
            "act": "route_act",
            "answer": "route_answer",
            "ask": "route_ask",
            "show": "route_show",
            "error": "route_error",
        }.get(route, "route_act")
        return strings.text(self._locale, key)

    def _apply_styles(self) -> None:
        p = self.palette
        self.setFont(font(theme.FONT_PX))
        self.setStyleSheet(
            "\n".join(
                [
                    rule("QLabel", f"color: {css(p.text)}", "background: transparent"),
                    rule(
                        "QLabel#replyTitle",
                        f"color: {css(p.text_dim)}",
                        "font-size: 11px",
                        "font-weight: 600",
                    ),
                    rule(
                        "QLabel#replyRoute",
                        f"color: {css(p.text_dim)}",
                        "font-size: 11px",
                    ),
                    rule("QLabel#replyText", "font-size: 13px"),
                    *_text_button(p),
                ]
            )
        )


class Pill(QWidget):
    """The bar, the card that opens beside it and the orb it folds into.

    All three share one see-through window that keeps its size. A window that grows with its
    content shows the old picture at a wrong place for a moment on Windows and X11, and the new
    one cut off on macOS.
    """

    text_submitted = Signal(str)
    text_edited = Signal()
    cancel_requested = Signal()
    stop_requested = Signal()
    hold_requested = Signal(bool)  # True to pause, False to go on
    mic_muted_changed = Signal(bool)
    reply_voice_changed = Signal(bool)
    settings_requested = Signal()
    timeline_requested = Signal()
    details_requested = Signal()
    #: Where on the screen the menu should open.
    menu_requested = Signal(QPoint)
    moved_by_person = Signal()
    close_requested = Signal()
    confirm_answered = Signal(str, str)

    bar_radius = theme.PILL_RADIUS

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        palette: Palette | None = None,
    ) -> None:
        super().__init__(parent)
        self._p = palette or Palette.system()
        self._locale = strings.DEFAULT_LOCALE
        self._state = "idle"
        self._resume_state = "idle"
        self._takeover_active = False
        self._held = self._acting = False
        self._asking = False
        self._acted = False
        self._happy = QTimer(self)
        self._happy.setSingleShot(True)
        self._happy.setInterval(HAPPY_MS)
        self._happy.timeout.connect(self._show_mood)
        self._last_request = ""
        self._is_collapsed = False
        #: Only the icon and a caption show, also while a task runs.
        self._brief = False
        self._heard = ""
        self._heard_partial = False
        self._hearing = False
        #: Where the icon is in the window, which itself never leaves the screen.
        self._orb_x: int | None = None
        self._opens_up = True
        self.places: Bar | None = None
        # X11 and macOS give a window every click inside its mask, even where it is see-through.
        # Windows passes those clicks on, and shows the new picture in the old mask for a moment.
        self._needs_mask = parent is None and QGuiApplication.platformName() != "windows"
        self._opening: QVariantAnimation | None = None
        self._drag_offset: QPoint | None = None
        self._dragging = False
        self._drag_part: QWidget | None = None
        self._drag_origin = QPoint()
        #: What a person drags, or what glides to a side, in a window of its own.
        self._carried: Carried | None = None
        self._carried_from = QPoint()
        self._carried_offset = QPoint()
        self._speed = Speed()
        self._goal: tuple[QPoint, bool] | None = None
        self._magnet = False
        self._moved = False
        self._dialog_depth = 0
        if parent is None:
            self.setWindowFlags(
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
            )
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setWindowTitle(strings.PRODUCT_NAME)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFont(font(theme.FONT_PX))
        self.resize(PILL_MAX_WIDTH, WINDOW_HEIGHT)
        self._build()
        self._bar_top = self.height() - self._bar.height()
        self.set_locale(self._locale)
        self._apply_styles()
        self._arrange()

    @property
    def state(self) -> str:
        return self._state

    @property
    def is_collapsed(self) -> bool:
        return self._is_collapsed

    @property
    def takeover_active(self) -> bool:
        return self._takeover_active

    @property
    def is_brief(self) -> bool:
        return self._brief

    @property
    def in_use(self) -> bool:
        """Whether the user is typing, reading a reply, answering a question or pointing here."""
        if self._brief:
            return self._takeover_active or self.reply.is_current or self._under_mouse
        return (
            self._dialog_depth > 0
            or self._takeover_active
            or self._field.hasFocus()
            or bool(self._field.text())
            or self.reply.isVisible()
            or self._under_mouse
            or (self._dragging and QGuiApplication.mouseButtons() != Qt.MouseButton.NoButton)
        )

    def set_dialog_open(self, open_: bool) -> None:
        """Keep the bar expanded while a modal dialog owned by the pill is open."""
        if open_:
            self._dialog_depth += 1
        else:
            self._dialog_depth = max(0, self._dialog_depth - 1)

    @property
    def _under_mouse(self) -> bool:
        return self._shape.contains(self.mapFromGlobal(QCursor.pos()))

    def _build(self) -> None:
        self.reply = ReplyCard(self._p, self)
        self.reply.confirm_answered.connect(self.confirm_answered)
        self.takeover_pill = TakeoverPill(self._p, self)
        self._bar = GlassPanel(self._p, theme.PILL_RADIUS, self)
        self._bar.setFixedHeight(theme.PILL_HEIGHT + theme.PANEL_MARGIN * 2)
        self._orb = IdleOrb(self._p, self)
        self._orb.activated.connect(lambda: self.expand_from_orb(focus=True))
        self._orb.hide()
        self._caption = Caption(self._p, self)
        self._caption.stop.clicked.connect(self._stop_clicked)
        self._caption.details.clicked.connect(self.details_requested)
        self.reply.details.clicked.connect(self.details_requested)
        self.reply.pointed_at = lambda: self._under_mouse
        self.reply.expired.connect(self._end_brief)

        self._mic = MicWaveButton(self._p, self._bar)
        self._mic.clicked.connect(self._mic_clicked)
        self._dot = StatusFace(self._bar)
        self._status_label = StatusLabel(
            strings.text(self._locale, "status_idle"), self._bar
        )
        self._status_label.setObjectName("status")
        self._status_label.setAccessibleName(
            strings.text(self._locale, "session_state_accessible")
        )
        self._status_label.setFixedWidth(STATUS_LABEL_MIN_WIDTH)
        self._transcript = ElidedLabel("", self._bar)
        self._transcript.setObjectName("transcript")
        self._transcript.setAccessibleName(
            strings.text(self._locale, "live_transcript_accessible")
        )
        self._transcript.setMinimumWidth(TRANSCRIPT_MIN_WIDTH)
        self._transcript.setMaximumWidth(170)
        self._transcript.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        self._field = CommandLineEdit(self._bar)
        self._field.setObjectName("message")
        self._field.setPlaceholderText(strings.text(self._locale, "input_placeholder"))
        self._field.setAccessibleName(strings.text(self._locale, "message_accessible"))
        self._field_full_width = FIELD_MIN_WIDTH
        self._field.setMinimumWidth(FIELD_MIN_WIDTH)
        self._field.setMaximumWidth(FIELD_MAX_WIDTH)
        self._field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._field.returnPressed.connect(self._submit)
        self._field.textEdited.connect(self.text_edited)
        self._field.cancel_pressed.connect(self.cancel_requested)

        self._voice = QToolButton(self._bar)
        self._voice.setObjectName("iconButton")
        self._voice.setCheckable(True)
        self._voice.setChecked(True)
        self._voice.setFixedSize(36, 36)
        self._voice.setAccessibleName(strings.text(self._locale, "reply_voice"))
        self._voice.setToolTip(strings.text(self._locale, "reply_voice"))
        self._voice.clicked.connect(self._voice_clicked)

        self._stop = QToolButton(self._bar)
        self._stop.setObjectName("iconButton")
        self._stop.setFixedSize(36, 36)
        self._stop.setAccessibleName(strings.text(self._locale, "stop_task"))
        self._stop.setToolTip(strings.text(self._locale, "stop_task"))
        self._stop.setIconSize(QSize(20, 20))
        self._stop.setIcon(icons.icon("stop", self._p.text))
        self._stop.clicked.connect(self._stop_clicked)
        self._stop.setVisible(False)

        self._pause = QToolButton(self._bar)
        self._pause.setObjectName("iconButton")
        self._pause.setFixedSize(36, 36)
        self._pause.setIconSize(QSize(20, 20))
        self._pause.clicked.connect(lambda: self.hold_requested.emit(not self._held))
        self._pause.setVisible(False)
        self._sync_pause()

        self._timeline = QToolButton(self._bar)
        self._timeline.setObjectName("iconButton")
        self._timeline.setFixedSize(36, 36)
        self._timeline.setIconSize(QSize(20, 20))
        self._timeline.setIcon(icons.icon("history", self._p.text))
        self._timeline.clicked.connect(self.timeline_requested)

        self._settings = QToolButton(self._bar)
        self._settings.setObjectName("iconButton")
        self._settings.setFixedSize(36, 36)
        self._settings.setAccessibleName(strings.text(self._locale, "settings_models"))
        self._settings.setToolTip(strings.text(self._locale, "settings_title"))
        self._settings.setIconSize(QSize(20, 20))
        self._settings.setIcon(icons.icon("settings", self._p.text))
        self._settings.clicked.connect(self.settings_requested)

        self._dots = WindowDots(self._p, self._bar)
        self._minimize = self._dots.minimize_dot
        self._minimize.clicked.connect(self.minimize)
        self._close = self._dots.close_dot
        self._close.setAccessibleName(strings.text(self._locale, "close_ydev_pilot"))
        self._close.setToolTip(strings.text(self._locale, "close"))
        self._close.clicked.connect(self.close_requested)
        self._voice.setIconSize(QSize(20, 20))
        self._update_voice_icon()

        bar_layout = QHBoxLayout(self._bar)
        bar_layout.setSpacing(4)
        bar_layout.addWidget(self._mic)
        bar_layout.addWidget(self._dot)
        bar_layout.addWidget(self._status_label)
        bar_layout.addWidget(self._transcript, 1)
        bar_layout.addWidget(self._field, 2)
        bar_layout.addWidget(self._voice)
        bar_layout.addWidget(self._pause)
        bar_layout.addWidget(self._stop)
        bar_layout.addWidget(self._timeline)
        bar_layout.addWidget(self._settings)
        self._bar_layout = bar_layout
        self._dots_on_right: bool | None = None
        self._place_dots()

        self.setTabOrder(self._mic, self._field)
        self.setTabOrder(self._field, self._voice)
        self.setTabOrder(self._voice, self._pause)
        self.setTabOrder(self._pause, self._stop)
        self.setTabOrder(self._stop, self._timeline)
        self.setTabOrder(self._timeline, self._settings)
        self.setTabOrder(self._settings, self._close)
        self.setTabOrder(self._close, self._minimize)

    def set_session_state(
        self,
        *,
        listening: bool,
        speaking: bool,
        acting: bool,
        mic_muted: bool,
        reply_voice: bool,
        paused: bool | None = None,
    ) -> None:
        self._mic.setChecked(mic_muted)
        self._voice.setChecked(reply_voice)
        self._update_voice_icon()
        # Keep a visible way to stop Ydev Pilot while it works on a task.
        self._stop.setVisible(bool(acting) or bool(speaking))
        self._acting = bool(acting)
        self._pause.setVisible(self._acting or self._held)
        self._caption.stop.setVisible(bool(acting) or bool(speaking))
        self._show_caption()
        if speaking:
            target = "speaking"
        elif acting:
            target = "acting"
        elif listening and not mic_muted:
            target = "listening"
        else:
            target = "idle"
        if paused is not None:
            self._resume_state = target
            self.set_takeover(paused)
            if not paused:
                self.set_state(target)
        else:
            self.set_state(target)

    def set_locale(self, locale: str) -> None:
        """Show the localized UI strings for one supported system locale."""
        self._locale = strings.resolve_locale(locale)
        direction = strings.layout_direction(self._locale)
        self.setLayoutDirection(direction)
        start = Qt.AlignmentFlag.AlignLeading
        self._status_label.setAlignment(start | Qt.AlignmentFlag.AlignVCenter)
        self._transcript.setAlignment(start | Qt.AlignmentFlag.AlignVCenter)
        self._field.setAlignment(start)
        self._place_dots()
        self._mic.set_label(strings.text(self._locale, "mic"))
        # The transcript elides, so it is the control that gives up width for a longer label.
        longer = self._mic.width() - self._mic.width_for(strings.mic_label(strings.DEFAULT_LOCALE))
        self._transcript.setMinimumWidth(max(0, TRANSCRIPT_MIN_WIDTH - longer))
        status_width = max(
            self._status_label.fontMetrics().horizontalAdvance(
                strings.text(self._locale, f"status_{status.value}")
            )
            for status in Status
        )
        self._status_label.setFixedWidth(max(STATUS_LABEL_MIN_WIDTH, status_width + 4))
        self._status_label.setAccessibleName(
            strings.text(self._locale, "session_state_accessible")
        )
        self._transcript.setAccessibleName(
            strings.text(self._locale, "live_transcript_accessible")
        )
        self._field.setPlaceholderText(strings.text(self._locale, "input_placeholder"))
        self._field.setAccessibleName(strings.text(self._locale, "message_accessible"))
        self._field_full_width = min(
            FIELD_MAX_WIDTH,
            max(
                FIELD_MIN_WIDTH,
                self._field.fontMetrics().horizontalAdvance(self._field.placeholderText())
                + FIELD_TEXT_PADDING,
            ),
        )
        self._voice.setAccessibleName(strings.text(self._locale, "reply_voice"))
        self._voice.setToolTip(strings.text(self._locale, "reply_voice"))
        self._stop.setAccessibleName(strings.text(self._locale, "stop_task"))
        self._stop.setToolTip(strings.text(self._locale, "stop_task"))
        self._sync_pause()
        self._caption.setLayoutDirection(direction)
        self._caption.stop.setAccessibleName(strings.text(self._locale, "stop_task"))
        self._caption.stop.setToolTip(strings.text(self._locale, "stop_task"))
        self._caption.details.setText(timeline.words(self._locale)["details"])
        self._minimize.setAccessibleName(strings.text(self._locale, "minimize"))
        self._minimize.setToolTip(strings.text(self._locale, "minimize"))
        self._settings.setAccessibleName(strings.text(self._locale, "settings_models"))
        self._settings.setToolTip(strings.text(self._locale, "settings_title"))
        self._timeline.setAccessibleName(timeline.words(self._locale)["title"])
        self._timeline.setToolTip(timeline.words(self._locale)["title"])
        self._close.setAccessibleName(strings.text(self._locale, "close_ydev_pilot"))
        self._close.setToolTip(strings.text(self._locale, "close"))
        self._orb.setAccessibleName(strings.text(self._locale, "show_ydev_pilot"))
        self._orb.setToolTip(strings.text(self._locale, "show_ydev_pilot"))
        self.reply.set_locale(self._locale)
        self.takeover_pill.set_locale(self._locale)
        self._sync_mic_copy()
        self._apply_state(self._state)
        self._update_responsive_controls(self.width())
        self._arrange()

    def _apply_state(self, state: str) -> None:
        self._state = state
        status = Status(state)
        self._status_label.setText(strings.text(self._locale, f"status_{status.value}"))
        self._show_mood()

    def _show_mood(self) -> None:
        mood = self._state
        if self._asking and mood != "paused":
            mood = "asking"
        elif self._happy.isActive() and mood in {"idle", "listening"}:
            mood = "done"
        for face in (self._orb.face, self._dot.face):
            face.set_mood(mood)
        for hands in (self._orb.hands, self._status_label.hands):
            if mood == "paused":
                hands.play("rest")  # the person has the mouse now
            elif mood != "acting":
                hands.follow("rest")
        self._orb.update()
        self._dot.update()

    def set_asking(self, asking: bool) -> None:
        """Let the face show that a question waits for an answer."""
        self._asking = asking
        self._show_mood()

    def set_state(self, state: str) -> None:
        if state not in {status.value for status in Status}:
            state = "thinking"
        if state == "paused":
            self._apply_state("paused")
            return
        self._resume_state = state
        if not self._takeover_active:
            self._apply_state(state)

    def set_held(self, held: bool) -> None:
        """Show whether the person pressed Pause. The button then offers to go on."""
        self._held = bool(held)
        self._pause.setVisible(self._acting or self._held)
        self._sync_pause()
        self.takeover_pill.set_held(self._held)
        self._show_caption()
        self._arrange()

    def _sync_pause(self) -> None:
        name = "resume" if self._held else "pause"
        label = strings.text(self._locale, f"{name}_task")
        self._pause.setIcon(icons.icon(name, self._p.text))
        self._pause.setAccessibleName(label)
        self._pause.setToolTip(label)

    def set_takeover(self, active: bool) -> None:
        """Show or hide the human-takeover status pill while preserving the underlying state."""
        active = bool(active)
        if active == self._takeover_active:
            return
        self._takeover_active = active
        if active:
            if self._state != "paused":
                self._resume_state = self._state
            self.expand_from_orb()
            self._apply_state("paused")
            if not self._brief:
                self.takeover_pill.raise_()
                self.takeover_pill.fade(True)
        else:
            self.takeover_pill.fade(False)
            self._apply_state(self._resume_state)
        self._show_caption()
        self._arrange()

    def set_audio_level(self, rms: float) -> None:
        self._mic.set_level(rms)
        self._orb.face.set_level(rms)
        self._dot.face.set_level(rms)

    def _set_bar_text(self, text: str, *, partial: bool) -> None:
        if text:
            self.expand_from_orb()
        self._transcript.setText(text)
        self._transcript.setToolTip(text)
        self._transcript.setProperty("partial", partial)
        self._transcript.style().unpolish(self._transcript)
        self._transcript.style().polish(self._transcript)
        self._heard, self._heard_partial = text, partial
        self._show_caption()

    def set_transcript(self, text: str, *, final: bool) -> None:
        self._set_bar_text(text, partial=not final)
        if final:
            self._last_request = text
            if self._brief and not self.reply.is_streaming:
                # Words that start no task, such as "stop", do not stay beside the icon.
                self.reply.retention_timer.start(DEFAULT_RETENTION_MS)

    def set_notice(self, text: str) -> None:
        """Show a session notice without replacing the request attached to a running task."""
        if self._brief:
            self._hearing = True
            if not self.reply.is_streaming:
                self.reply.retention_timer.start(DEFAULT_RETENTION_MS)
        self._set_bar_text(text, partial=False)

    def set_progress(self, text: str) -> None:
        """Take the place of the request while its steps run, so a notice gives way to it."""
        self._last_request = text
        self._hearing = False
        self._set_bar_text(text, partial=False)

    def end_notice(self) -> None:
        """Put the request of the running task back in the place of a notice that is over."""
        self._hearing = False
        self._set_bar_text(self._last_request, partial=False)

    def listen(self) -> None:
        """Show only the icon and what is heard. Text that is being typed keeps the bar open."""
        if self._dialog_depth > 0 or (not self._is_collapsed and self._field.text()):
            self.expand_from_orb()
            return
        self.reply.retention_timer.stop()
        self._heard, self._heard_partial, self._hearing = "", True, True
        self._start_brief()

    def minimize(self) -> None:
        """Fold into the icon now. A running task goes on, with its text beside the icon."""
        if self._dialog_depth > 0:
            return
        if (
            self._takeover_active
            or self.reply.is_streaming
            or self._state in {"thinking", "acting", "speaking"}
        ):
            self._hearing = False
            self._start_brief()
        else:
            self._fold()

    def accompany(self) -> None:
        """Stay an icon with a caption while another assistant works.

        The open bar would lie on the window it works in. Typing or pointing here keeps it open.
        """
        if self._dialog_depth > 0 or (
            not self._is_collapsed
            and (self._field.hasFocus() or self._field.text() or self._under_mouse)
        ):
            return
        self._hearing = False
        self._start_brief()

    def _start_brief(self) -> None:
        self._brief = True
        self.reply.quiet = True
        self._fold()
        self._show_caption()
        self._caption.raise_()
        self._caption.fade(True)

    def _end_brief(self) -> None:
        self._brief = False
        self.reply.quiet = False
        self._caption.fade(False)

    def _show_caption(self) -> None:
        if not self._brief:
            return
        self._caption.details.setVisible(
            self.reply.has_details
            and not self._hearing
            and not self._takeover_active
            and not self._caption.stop.isVisibleTo(self._caption)
        )
        if self._takeover_active:
            self._caption.set_text(self.takeover_pill.text, partial=False, keep_end=False)
        elif not self._hearing and self.reply.is_current and self.reply.current_text:
            self._caption.set_text(self.reply.current_text, partial=False, keep_end=False)
        else:
            text = self._heard or strings.text(self._locale, f"status_{self._state}")
            self._caption.set_text(text, partial=self._heard_partial, keep_end=True)
        self._arrange()

    def begin_response(self, response_id: str, route: str) -> None:
        self._acted = False
        self._happy.stop()
        self.expand_from_orb()
        self._hearing = False
        self.reply.begin(response_id, route, self._last_request)
        self.set_state("thinking")
        self._show_caption()

    def append_response_text(self, delta: str) -> None:
        self.reply.append_text(delta)
        self._show_caption()

    def finish_response_text(self, text: str) -> None:
        self.reply.finish_text(text)
        self._show_caption()

    def finish_response(self, status: str) -> None:
        self.reply.finish(status)
        self._show_caption()
        if status == "failed":
            self.set_state("error")
        elif status == "completed" and self._acted:
            self._happy.start()
            self._show_mood()
        self._acted = False

    def set_actions(self, commands: list[dict]) -> None:
        self.expand_from_orb()
        self.reply.set_actions(commands)
        self.set_state("acting")
        gesture = gesture_for(commands)
        self._acted = self._acted or gesture != "rest"
        if not self._takeover_active:
            for hands in (self._orb.hands, self._status_label.hands):
                hands.play(gesture)

    def set_action_results(self, results: list[dict]) -> None:
        self.reply.set_results(results)
        for hands in (self._orb.hands, self._status_label.hands):
            hands.follow("rest")

    def show_confirm(self, response_id: str, prompt: str, options: list[str]) -> None:
        self.expand_from_orb()
        self.reply.show_confirm(response_id, prompt, options)

    def close_confirm(self, response_id: str) -> None:
        """Close the open question card if it shows this question."""
        confirm = self.reply.confirm
        if confirm is not None and confirm.response_id == response_id:
            self.reply.clear_confirm()

    def place(self, screen: QScreen) -> None:
        """Put the bar at the bottom center of a screen."""
        area = screen.availableGeometry()
        width = min(PILL_MAX_WIDTH, area.width() - 2 * SCREEN_GAP)
        left = area.x() + (area.width() - width) // 2
        self._put(area, left, area.height() - BOTTOM_GAP - self._bar.height(), width)

    def step_aside(self, *areas: tuple[int, int, int, int]) -> bool:
        """Move off the first of these areas that leaves room for it, by the shortest way.

        The areas are in the units of the mouse.
        """
        self._arrive()
        screen = self.screen()
        if self._dragging or not self.isVisible():
            return False
        origin, room = screen.geometry().topLeft(), screen.availableGeometry()
        scale = 1.0 if sys.platform == "darwin" else screen.devicePixelRatio()
        shown = self._shape.boundingRect().translated(self.pos())
        for x, y, wide, high in areas:
            avoid = QRect(
                origin.x() + round((x - origin.x()) / scale),
                origin.y() + round((y - origin.y()) / scale),
                round(wide / scale),
                round(high / scale),
            ).adjusted(-SCREEN_GAP, -SCREEN_GAP, SCREEN_GAP, SCREEN_GAP)
            if not shown.intersects(avoid):
                return True
            # Beside the area nothing covers it, whatever the card still has to say.
            beside = [avoid.right() + 1, avoid.left() - self.width()]
            fits = [
                left
                for left in beside
                if left >= room.left() and left + self.width() <= room.right() + 1
            ]
            if fits:
                self.move(min(fits, key=lambda left: abs(left - self.x())), self.y())
                return True
            # The card opens to the inside of the screen, so at an edge it takes its height too.
            now = self.y() + self._bar_top
            card = max(shown.height() - self._bar.height(), 0)
            above = avoid.top() - self._bar.height() - card
            below = avoid.bottom() + 1 + card
            tops = [
                top
                for top, ok in (
                    (room.top() + SCREEN_GAP, room.top() + SCREEN_GAP <= above),
                    (
                        room.bottom() + 1 - BOTTOM_GAP - self._bar.height(),
                        room.bottom() + 1 - BOTTOM_GAP - self._bar.height() >= below,
                    ),
                )
                if ok
            ]
            if tops:
                top = min(tops, key=lambda top: abs(top - now))
                self._put(room, self.x(), top - room.y(), self.width())
                return True
        return False

    def _bar_in(self, room: int, top: int) -> int:
        """Where the bar is in the window, when it is this far down a screen of this height."""
        height, bar = min(WINDOW_HEIGHT, room), self._bar.height()
        return min(max(top - (room - height) // 2, 0), height - bar)

    def _orb_in(self, height: int, bar_top: int) -> int:
        """Where the icon is in the window. It is higher than the bar and stays inside."""
        middle = bar_top - (ORB_HEIGHT - self._bar.height()) // 2
        return max(0, min(middle, height - ORB_HEIGHT))

    def _orb_top(self, room: int, top: int) -> int:
        """How far down the screen the icon is, when the bar is this far down."""
        bar_top = self._bar_in(room, top)
        return top - bar_top + self._orb_in(min(WINDOW_HEIGHT, room), bar_top)

    def _put(self, area: QRect, left: int, top: int, width: int) -> None:
        """Put the bar at this place. top counts from the top of the area."""
        bar = self._bar.height()
        height = min(WINDOW_HEIGHT, area.height())
        # The window stays on the screen. Near the top and the bottom it moves with the bar,
        # in between the bar moves inside it, so there is always room for the card on one side.
        self._bar_top = self._bar_in(area.height(), top)
        self._opens_up = self._bar_top * 2 >= height - bar
        self.setGeometry(left, area.y() + top - self._bar_top, width, height)
        self._update_responsive_controls(width)
        self._arrange()

    def _grip(self) -> QRect:
        """What the person sees and drags, on the screen: the icon or the bar."""
        if self._is_collapsed:
            return QRect(self._orb.mapToGlobal(QPoint(0, 0)), self._orb.size())
        return self._bar.geometry().translated(self.pos())

    def place_now(self) -> tuple[QScreen, tuple[float, float]]:
        """The screen, and the middle of the icon or the bar as shares of its free part."""
        # The bar tells the height. The icon is not always in the middle of it.
        held, bar = QRectF(self._grip()), QRectF(self._bar.geometry()).translated(self.pos())
        middle = QPoint(int(held.center().x()), int(bar.center().y()))
        room = self._room(middle)
        x = (held.center().x() - room.x()) / max(room.width(), 1)
        y = (bar.center().y() - room.y()) / max(room.height(), 1)
        shares = (min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0))
        return QGuiApplication.screenAt(middle) or self.screen(), shares

    def put_back(self, room: QRect, place: tuple[float, float]) -> None:
        """Go where the person left it. The whole bar stays on the screen."""
        width, high = self.width(), self._bar.height()
        x, y = room.x() + place[0] * room.width(), place[1] * room.height()
        left = min(max(round(x - width / 2), room.left()), room.right() + 1 - width)
        icon = round(x - ORB_SIZE / 2) - left
        self._orb_x = min(max(icon, -ORB_OVER), width - ORB_SIZE + ORB_OVER)
        self._place_dots()
        self._put(room, left, min(max(round(y - high / 2), 0), room.height() - high), width)

    def _room(self, point: QPoint) -> QRect:
        """The free part of the screen that this point is on."""
        return (QGuiApplication.screenAt(point) or self.screen()).availableGeometry()

    def _settle(self, at: QPoint | None = None) -> None:
        """Bring the whole window back on the screen and leave the icon where it was dropped.

        ``at`` is the corner of the icon or the bar, when the window is not there yet.

        The window is much wider than the icon, so an icon in a corner would open a bar that is
        partly outside the screen.
        """
        if not self.isWindow():
            return
        held = self._grip()
        if at is not None:
            held.moveTopLeft(at)
        room = self._room(held.center())
        width = min(PILL_MAX_WIDTH, room.width())
        last = room.right() + 1 - width
        if self._is_collapsed:
            last_x = room.right() + 1 - ORB_SIZE + ORB_OVER
            x = min(max(held.x(), room.left() - ORB_OVER), last_x)
            left = min(max(x - (width - ORB_SIZE) // 2, room.left()), last)
            self._orb_x = x - left
            # The bar goes where it leaves the icon at its place.
            wanted, more = held.y() - room.y(), ORB_HEIGHT - self._bar.height()
            top = min(
                range(wanted, wanted + more + 1),
                key=lambda top: abs(self._orb_top(room.height(), top) - wanted),
            )
        else:
            left = min(max(held.x(), room.left()), last)
            top = held.y() - room.y()
        top = min(max(top, 0), room.height() - self._bar.height())
        self._put(room, left, top, width)

    def _arrange(self) -> None:
        """Put the card, the bar and the orb at their places in the window."""
        width, bar = self.width(), self._bar.height()
        pill_h = self.takeover_pill.height()
        pill_w = min(width, self.takeover_pill.preferred_width())
        pill_x = (width - pill_w) // 2
        reserve_takeover = self._takeover_active or self.takeover_pill.isVisibleTo(self)
        self.reply.layout().activate()
        card = self.reply.heightForWidth(width)
        if card < 0:  # nothing wraps while the card has no text
            card = self.reply.sizeHint().height()
        if self._opens_up:
            card_bottom = self._bar_top - CARD_GAP
            min_top = min(pill_h + CARD_GAP, card_bottom) if reserve_takeover else 0
            card_top = max(card_bottom - card, min_top)
        else:
            card_top = self._bar_top + bar + CARD_GAP
            max_bottom = (
                max(self.height() - pill_h - CARD_GAP, card_top)
                if reserve_takeover
                else self.height()
            )
            card_bottom = min(card_top + card, max_bottom)
        self.reply.setGeometry(0, card_top, width, card_bottom - card_top)
        reply_shown = self.reply.isVisibleTo(self)
        if self._opens_up:
            anchor_top = card_top if reply_shown else self._bar_top
            pill_top = max(anchor_top - CARD_GAP - pill_h, 0)
        else:
            anchor_bottom = card_bottom if reply_shown else self._bar_top + bar
            pill_top = min(anchor_bottom + CARD_GAP, max(0, self.height() - pill_h))
        self.takeover_pill.setGeometry(pill_x, pill_top, pill_w, pill_h)
        self._bar.setGeometry(0, self._bar_top, width, bar)
        orb_top = self._orb_in(self.height(), self._bar_top)
        orb_x = (width - ORB_SIZE) // 2 if self._orb_x is None else self._orb_x
        orb_x = max(-ORB_OVER, min(orb_x, width - ORB_SIZE + ORB_OVER))
        self._orb.move(orb_x, orb_top)
        if self._brief:
            before, after = orb_x, width - orb_x - ORB_SIZE
            size = self._caption.fit(min(CAPTION_MAX_WIDTH, max(before, after)))
            # The clear margins of the two overlap, so that they stand close together.
            left = orb_x + ORB_SIZE - 12 if after >= before else orb_x - size.width() + 12
            top = round(orb_top + self._orb.face_place()[0].y() - size.height() / 2)
            top = max(0, min(top, self.height() - size.height()))
            self._caption.setGeometry(QRect(QPoint(left, top), size))
        self._shape = QRegion()
        for part in (self.reply, self.takeover_pill, self._bar, self._orb, self._caption):
            # The face goes from the icon to the bar, so its place stays visible on the way.
            moving = part is self._orb and self._bar._fade is not None
            if part.isVisibleTo(self) or moving:
                self._shape += part.body_rect.translated(part.pos()).adjusted(-1, -1, 1, 1)
        self._note_places()
        if self._needs_mask:
            # The old parts stay in the mask until the new picture is painted, so nothing is cut.
            self.setMask(self.mask() + self._shape)

    def _note_places(self) -> None:
        """Keep the places on the screen for the agent, which runs on another thread."""
        screen = self.screen()
        origin = screen.geometry().topLeft()
        # The mouse uses points on macOS and pixels elsewhere.
        scale = 1.0 if sys.platform == "darwin" else screen.devicePixelRatio()

        def box(rect: QRect) -> tuple[int, int, int, int]:
            corner = rect.topLeft() - origin
            return (
                round(origin.x() + corner.x() * scale),
                round(origin.y() + corner.y() * scale),
                round(rect.width() * scale),
                round(rect.height() * scale),
            )

        # A part is a little larger than its body: on Windows its shadow takes clicks as well.
        parts = [
            part.geometry().translated(self.pos())
            for part in (self.reply, self.takeover_pill, self._bar, self._orb, self._caption)
            if part.isVisibleTo(self)
        ]
        self.places = Bar(box(self.geometry()), tuple(box(part) for part in parts))

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        self._note_places()

    def _drag_target(self, pos: QPoint) -> QWidget | None:
        """The visible part under a press that starts a window drag."""
        for part in (self._bar, self._orb, self._caption, self.takeover_pill, self.reply):
            if part.isVisibleTo(self) and part.rect().contains(part.mapFrom(self, pos)):
                return part
        return None

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        """The right button on the icon or the bar opens the menu of the menu bar."""
        if self._drag_target(event.pos()) is None:
            event.ignore()
            return
        event.accept()
        self.menu_requested.emit(event.globalPos())

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            part = self._drag_target(event.position().toPoint())
            if part is not None:
                self._arrive()
                self._dragging = True
                self._drag_part = part
                self._drag_origin = event.globalPosition().toPoint()
                self._moved = False
                # Wayland does not let a client move its own window. X11 (and
                # WSLg's xwm) may advertise the same request and ignore it, so
                # only the compositor-backed path is asked here.
                handle = self.windowHandle()
                if (
                    part is self._bar
                    and QGuiApplication.platformName() == "wayland"
                    and handle is not None
                    and handle.startSystemMove()
                ):
                    self._drag_offset = None
                else:
                    self._drag_offset = self._drag_origin - self.frameGeometry().topLeft()
                    self._speed = Speed()
                    if self.isWindow() and QGuiApplication.platformName() != "wayland":
                        self._lift()
                part.setCursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._dragging and event.buttons() & Qt.MouseButton.LeftButton:
            point = event.globalPosition().toPoint()
            if not self._moved:
                if (point - self._drag_origin).manhattanLength() < DRAG_DISTANCE:
                    event.accept()
                    return
                self._moved = True
                handle = self.windowHandle()
                if (
                    self._drag_part is not self._bar
                    and QGuiApplication.platformName() == "wayland"
                    and handle is not None
                    and handle.startSystemMove()
                ):
                    self._drag_offset = None
                self._change_over()
            self._speed.note(point)
            if self._carried is not None:
                self._carried.move(self._carried_from + point - self._drag_origin)
            elif self._drag_offset is not None:
                self.move(point - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            part, moved, by_us = self._drag_part, self._moved, self._drag_offset is not None
            self._end_drag()
            if moved and self._carried is not None:
                self._let_go(self._speed.now())
            elif moved:
                room = self._room(self.geometry().center())
                if by_us and (self._is_collapsed or not room.contains(self.geometry())):
                    self._settle()
                self.moved_by_person.emit()
            else:
                self._drop_carried()
                if part in (self._orb, self._caption):
                    self._orb.activated.emit()
                elif part is self.reply and self.reply.confirm is None:
                    self.reply._toggle_expanded()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._dragging = False
        self._arrive()
        super().hideEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is None:
            self._end_drag()
        super().leaveEvent(event)

    def _lift(self) -> None:
        """Paint what is seen into a window of its own, which does not show yet."""
        grip = self._grip()
        if self._is_collapsed:
            place, paint = grip, self._orb.draw
        else:
            seen = self._shape.boundingRect()
            picture = self.grab(seen)
            place = seen.translated(self.pos())

            def paint(painter: QPainter) -> None:
                painter.drawPixmap(0, 0, picture)

        self._carried = Carried(paint, place)
        self._carried_from = place.topLeft()
        self._carried_offset = place.topLeft() - grip.topLeft()

    def _change_over(self) -> None:
        """Show the carried picture in place of the window."""
        if self._carried is not None:
            if self._opening is not None:
                self._opening.stop()
                self._opening = None
            self._carried.setWindowOpacity(1.0)
            self.setWindowOpacity(0.0)

    def _let_go(self, speed: QPointF, *, by_person: bool = True) -> None:
        """Glide to the place where it may stay, and bring the window there."""
        if self._carried is None:
            return
        held = self._grip()
        held.moveTopLeft(self._carried.pos() - self._carried_offset)
        self._goal = self._resting_place(held, speed), by_person
        self._carried.glide(self._goal[0] + self._carried_offset, self._land)

    def _resting_place(self, held: QRect, speed: QPointF) -> QPoint:
        room = self._room(held.center())
        over = ORB_OVER if self._is_collapsed else 0
        if self._magnet and self._is_collapsed:
            return side(held, room, speed, over)
        return QPoint(
            max(room.left() - over, min(held.x(), room.right() + 1 - held.width() + over)),
            max(room.top(), min(held.y(), room.bottom() + 1 - held.height())),
        )

    def _land(self) -> None:
        """The window goes to the end of the way, and shows once it is painted there."""
        if self._goal is None:
            return
        (goal, by_person), self._goal = self._goal, None
        self._settle(goal)
        if by_person:
            self.moved_by_person.emit()
        carried = self._carried
        QTimer.singleShot(LAND_MS, self, lambda: self._appear(carried))

    def _appear(self, carried: Carried | None) -> None:
        if carried is self._carried:
            self.setWindowOpacity(1.0)
            # Both show the same for a moment, so that there is no gap between them.
            QTimer.singleShot(
                LAND_MS // 2,
                self,
                lambda: self._drop_carried() if carried is self._carried else None,
            )

    def _arrive(self) -> None:
        """Be at the end of the way now, because something else needs the place."""
        if self._carried is not None and not self._dragging:
            self._land()
            self._drop_carried()

    def _drop_carried(self) -> None:
        if self._carried is not None:
            self._carried.drop()
            self._carried = None
            self._goal = None
            self.setWindowOpacity(1.0)

    def set_magnet(self, on: bool) -> None:
        """Whether the icon always sticks to the left or the right side of the screen."""
        self._arrive()
        self._magnet = bool(on)
        self._to_side()

    def _to_side(self) -> None:
        """Glide to the nearest side, when the magnet is on and the icon is not there."""
        if not (self._magnet and self._is_collapsed and self.isWindow() and self.isVisible()):
            return
        if self._carried is not None or self._bar._fade is not None:
            return
        grip = self._grip()
        goal = self._resting_place(grip, QPointF())
        if (goal - grip.topLeft()).manhattanLength() < 2:
            return
        self._lift()
        carried = self._carried

        def start() -> None:
            if carried is self._carried and not self._dragging:
                self._change_over()
                self._let_go(QPointF(), by_person=False)

        QTimer.singleShot(LAND_MS, self, start)

    def _end_drag(self) -> None:
        if self._drag_part is not None:
            self._drag_part.unsetCursor()
        self._dragging = False
        self._drag_part = None
        self._drag_offset = None

    def event(self, event: QEvent) -> bool:
        paints = event.type() == QEvent.Type.UpdateRequest
        if paints or event.type() == QEvent.Type.LayoutRequest:
            # Qt can ask for a paint before it reports a change of the content.
            self._arrange()
        handled = super().event(event)
        if paints and self._needs_mask:
            self.setMask(self._shape)
        return handled

    def collapse_to_orb(self) -> None:
        if self._dialog_depth > 0 or not self.isVisible():
            return
        self._end_brief()
        self._fold()

    def _fold(self) -> None:
        if self._is_collapsed:
            return
        self._is_collapsed = True
        self.reply.fade(False)
        self.takeover_pill.fade(False)
        self._morph(False)

    def expand_from_orb(self, *, focus: bool = False) -> None:
        if self._brief:
            if not focus:
                return
            self._end_brief()
            if self.reply.is_current:
                self.reply.fade(True)
        if self._is_collapsed:
            if not self._room(self.geometry().center()).contains(self.geometry()):
                self._settle()
            self._is_collapsed = False
            self._place_dots()
            self._dots.wait()
            self._morph(True)
            if self._takeover_active:
                self.takeover_pill.raise_()
                self.takeover_pill.fade(True)
        if focus:
            self.show()
            self.raise_()
            self.activateWindow()
            self._field.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self._field.selectAll()

    def _morph(self, opening: bool) -> None:
        """Let the bar grow out of the icon or go back into it, from where it is now."""
        self._arrive()
        running = self._bar._fade
        effect = self._bar.graphicsEffect()
        if running is not None:
            running.stop()
        start = effect.open if isinstance(effect, morph.Morph) else float(not opening)
        if theme.reduced_motion() or not self.isVisible():
            self._end_morph(opening)
            return
        if not isinstance(effect, morph.Morph):
            effect = morph.Morph(
                self._bar, self._p, theme.PILL_RADIUS, self._dot.face, self._face_ends, start
            )
            self._bar.setGraphicsEffect(effect)
        self._dot.travels = True
        self._bar.show()
        self._orb.hide()
        way = abs(float(opening) - start)
        motion = QVariantAnimation(self)
        motion.setStartValue(start)
        motion.setEndValue(float(opening))
        motion.setDuration(round((morph.OPEN_MS if opening else morph.CLOSE_MS) * max(0.3, way)))
        motion.setEasingCurve(morph.curve(opening))
        motion.valueChanged.connect(effect.set_open)
        motion.finished.connect(lambda: self._end_morph(opening))
        self._bar._fade = motion
        motion.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def _end_morph(self, open_: bool) -> None:
        self._bar._fade = None
        self._dot.travels = False
        self._orb.setVisible(not open_)
        self._bar.setVisible(open_)
        self._bar.setGraphicsEffect(None)
        if not open_:
            self._to_side()

    def _place_dots(self) -> None:
        """Put the red and the yellow dot at the end of the bar where the icon was clicked."""
        from_right = self.layoutDirection() is Qt.LayoutDirection.RightToLeft
        icon = self._orb_x
        right = from_right if icon is None else icon + ORB_SIZE / 2 > self.width() / 2
        first = right == from_right
        layout = self._bar_layout
        if (layout.indexOf(self._dots) == 0) != first or right != self._dots_on_right:
            self._dots_on_right = right
            layout.removeWidget(self._dots)
            layout.insertWidget(0 if first else layout.count(), self._dots)
            layout.setContentsMargins(22 if right else 15, 16, 15 if right else 22, 14)
            layout.activate()

    def _face_ends(self) -> tuple[QPointF, float, QPointF, float]:
        """The face in the icon and in the bar: middle and radius, as the bar sees them."""
        middle, radius = self._orb.face_place()
        small = QPointF(self._dot.mapTo(self._bar, QPoint(0, 0)))
        return (
            middle + QPointF(self._orb.pos() - self._bar.pos()),
            radius,
            small + self._dot.middle,
            self._dot.RADIUS,
        )

    def show_pill(self) -> None:
        if self._opening is not None or self.isVisible() or theme.reduced_motion():
            self.show()
            return
        self.setWindowOpacity(0.0)
        self.show()
        opening = QVariantAnimation(self)
        opening.setStartValue(0.0)
        opening.setEndValue(1.0)
        opening.setDuration(theme.TRANSITION_MS)
        opening.setEasingCurve(QEasingCurve.Type.OutCubic)
        opening.valueChanged.connect(self.setWindowOpacity)
        opening.finished.connect(lambda: setattr(self, "_opening", None))
        self._opening = opening
        opening.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)

    def _update_responsive_controls(self, width: int) -> None:
        wide = width >= 620
        compact = width < 440
        self._status_label.setVisible(wide)
        self._transcript.setMaximumWidth(170 if wide else 90)
        self._transcript.setVisible(not compact)
        self._timeline.setVisible(not compact)  # the tray menu has it too
        self._field.setMinimumWidth(self._field_full_width if wide else FIELD_MIN_WIDTH)

    def _submit(self) -> None:
        text = self._field.text().strip()
        if not text:
            return
        self._field.clear()
        self.set_transcript(text, final=True)
        self.text_submitted.emit(text)

    def _mic_clicked(self, checked: bool) -> None:
        self._sync_mic_copy()
        self.mic_muted_changed.emit(checked)

    def _sync_mic_copy(self) -> None:
        key = "unmute_microphone" if self._mic.isChecked() else "mute_microphone"
        value = strings.text(self._locale, key)
        self._mic.setAccessibleName(value)
        self._mic.setToolTip(value)

    def _voice_clicked(self, checked: bool) -> None:
        self._update_voice_icon()
        self.reply_voice_changed.emit(checked)

    def _stop_clicked(self) -> None:
        self.stop_requested.emit()

    def _update_voice_icon(self) -> None:
        on = self._voice.isChecked()
        color = self._p.accent if on else self._p.text_dim
        self._voice.setIcon(icons.icon("speaker" if on else "speaker_off", color))

    def _apply_styles(self) -> None:
        p = self._p
        theme.placeholder_color(self._field, p.text_dim)
        self.setStyleSheet(
            "\n".join(
                [
                    rule("QLabel", f"color: {css(p.text)}", "background: transparent"),
                    rule("QLabel#status", "font-weight: 600"),
                    rule("QLabel#caption[partial=true]", f"color: {css(p.text_dim)}"),
                    rule("QLabel#transcript", f"color: {css(p.text)}"),
                    rule("QLabel#transcript[partial=true]", f"color: {css(p.text_dim)}"),
                    rule(
                        "QLineEdit#message",
                        f"color: {css(p.text)}",
                        f"background: {css(p.field)}",
                        f"border: 1px solid {css(p.border)}",
                        f"border-radius: {theme.CONTROL_RADIUS}px",
                        "padding: 8px 12px",
                        f"selection-background-color: {css(p.accent)}",
                    ),
                    rule("QLineEdit#message:focus", f"border-color: {css(p.accent)}"),
                    rule(
                        "QToolButton#iconButton",
                        "background: transparent",
                        "border: 1px solid transparent",
                        "border-radius: 17px",
                        "padding: 6px",
                    ),
                    rule("QToolButton#iconButton:hover", f"background: {css(p.control_hover)}"),
                    rule("QToolButton#iconButton:focus", f"border-color: {css(p.accent)}"),
                    *_text_button(p),
                ]
            )
        )
