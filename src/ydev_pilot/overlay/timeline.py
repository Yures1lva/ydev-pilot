"""The timeline: everything Ydev Pilot was asked, wanted to do and did, in order.

It is kept in memory only and ends with the program. It is made from the events that the bar gets,
so it shows what happened and not what a model says about it.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from PySide6.QtCore import QPoint, QPointF, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ydev_pilot import diagnostics
from ydev_pilot.overlay import causes, icons, strings
from ydev_pilot.overlay.confirm import SCREEN_GAP, SHADOW_ROOM, breakable, draw_card
from ydev_pilot.overlay.pointer import exclude_from_capture
from ydev_pilot.overlay.theme import FONT_PX, FONT_SMALL_PX, Palette, font
from ydev_pilot.questions import localized, split_reason

#: Older entries go, so a long day does not fill the memory.
MOST_ENTRIES = 300
PANEL_WIDTH, PANEL_HEIGHT = 380, 460

_TEXTS = {
    "en": {
        "title": "Timeline",
        "empty": "Nothing yet. Everything I do shows up here.",
        "close": "Close",
        "you": "You",
        "running": "In progress",
        "waiting": "Waiting for your answer",
        "allowed": "You allowed it",
        "denied": "You said no",
        "unanswered": "No answer, so it counts as a no",
        "ok": "Done",
        "failed": "Did not work",
        "stopped": "Stopped",
        "end_completed": "Finished",
        "end_failed": "The task failed",
        "end_cancelled": "The task was stopped",
        "end_asked": "I asked you something",
        "end_halted": "I stopped before the end",
        "at_step": "Stopped at step {}",
        "details": "Details",
        "takeover": "You took over, so I paused",
        "secret": "[hidden]",
    },
    "pt-BR": {
        "title": "Linha do tempo",
        "empty": "Nada ainda. Tudo o que eu fizer aparece aqui.",
        "close": "Fechar",
        "you": "Você",
        "running": "Em andamento",
        "waiting": "Esperando sua resposta",
        "allowed": "Você permitiu",
        "denied": "Você negou",
        "unanswered": "Sem resposta, então vale como não",
        "ok": "Feito",
        "failed": "Não deu certo",
        "stopped": "Parou",
        "end_completed": "Terminei",
        "end_failed": "A tarefa falhou",
        "end_cancelled": "A tarefa foi parada",
        "end_asked": "Fiz uma pergunta para você",
        "end_halted": "Parei antes de terminar",
        "at_step": "Parou no passo {}",
        "details": "Detalhes",
        "takeover": "Você assumiu o controle, então pausei",
        "secret": "[escondido]",
    },
}
_LABELS_PT = [
    (re.compile(pattern, re.DOTALL), form)
    for pattern, form in [
        (r"Click (.+)", "Clicar em {}"),
        (r"Click", "Clicar"),
        (r"Type in (.+)", "Digitar em {}"),
        (r"Type text", "Digitar um texto"),
        (r"Press keys", "Apertar teclas"),
        (r"Press (.+)", "Apertar {}"),
        (r"Scroll up", "Rolar para cima"),
        (r"Scroll down", "Rolar para baixo"),
        (r"Scroll\b.*", "Rolar a tela"),
        (r"Wait", "Esperar"),
        (r"Done", "Concluir"),
        (r"Ask user", "Perguntar a você"),
        (r"Point (.+)", "Apontar para {}"),
        (r"Open (.+)", "Abrir {}"),
        (r"Switch (.+)", "Trocar para {}"),
        (r"Search\b ?(.*)", "Pesquisar {}"),
        (r"Set (.+)", "Mudar {}"),
        (r"Toggle (.+)", "Ligar ou desligar {}"),
        (r"Drag (.+)", "Arrastar {}"),
        (r"Close (.+)", "Fechar {}"),
        (r"Minimize (.+)", "Minimizar {}"),
        (r"Goto (.+)", "Ir para {}"),
    ]
]
#: The reasons of a question whose text is a secret.
_SECRET = (
    "This types into a field for a password or a payment.",
    "The text contains the number of a payment card.",
)


def words(locale: str) -> dict[str, str]:
    """The texts of the timeline. Only Portuguese is there besides English."""
    return _TEXTS.get(locale, _TEXTS["en"])


def label_in(label: str, locale: str) -> str:
    if locale == "pt-BR":
        for pattern, form in _LABELS_PT:
            if found := pattern.fullmatch(label):
                return form.format(*found.groups()).strip()
    return label


@dataclass
class Entry:
    """One line. state is one of the keys of the texts, and notes stand below it."""

    kind: str  # you, helper (another assistant), action or end
    text: str
    state: str = ""
    notes: list[str] = field(default_factory=list)
    at: float = field(default_factory=time.time)
    key: tuple[str, str] = ("", "")


class Timeline:
    """Turns the events of the session into entries."""

    def __init__(self, locale: str, changed: Callable[[], None] = lambda: None) -> None:
        self.locale = locale
        self.entries: list[Entry] = []
        self.changed = changed
        self._words = words(locale)
        self._questions: dict[str, tuple[Entry, int]] = {}
        self._options: dict[str, list[str]] = {}

    def add(self, entry: Entry) -> Entry:
        self.entries.append(entry)
        del self.entries[:-MOST_ENTRIES]
        return entry

    def note(self, event_type: str, data: dict[str, Any]) -> None:
        """Take one event of the session. Others than these change nothing."""
        response = str(data.get("response_id", ""))
        if event_type in {"transcript.final", "input_text"}:
            if text := str(data.get("text", "")).strip():
                self.add(Entry("helper" if data.get("quiet") else "you", text))
        elif event_type == "computer.commands":
            for command in data.get("commands") or []:
                label = label_in(str(command.get("label", "")), self.locale)
                key = (response, str(command.get("id", "")))
                self.add(Entry("action", label, "running", key=key))
        elif event_type == "computer.command.results":
            for result in data.get("results") or []:
                self._ended((response, str(result.get("id", ""))), result)
        elif event_type == "confirm.request":
            self._asked(response, str(data.get("prompt", "")), list(data.get("options") or []))
        elif event_type == "confirm.closed":
            self._answered(response, str(data.get("choice", "")))
        elif event_type == "takeover":
            if not data.get("active"):
                return
            self.add(Entry("end", self._words["takeover"], "stopped"))
        elif event_type == "response.done":
            status = str(data.get("status", "completed"))
            for entry in self.entries:
                if entry.key[0] == response and entry.state in {"running", "waiting"}:
                    entry.state = "stopped"
            told = any(e.key[0] == response and e.state == "failed" for e in self.entries)
            if status == "asked" and causes.is_named(data.get("cause")):
                status = "halted"
            state = {"failed": "failed", "halted": "failed", "cancelled": "stopped"}.get(
                status, "ok"
            )
            text = self._words.get(f"end_{status}", self._words["end_completed"])
            notes = []
            if state == "failed":
                if data.get("failed_step"):
                    notes.append(self._words["at_step"].format(data["failed_step"]))
                if not told:  # the step above says it already
                    notes += causes.explained(data, self.locale)
            self.add(Entry("end", text, state, notes))
        elif event_type == "error":
            self.add(Entry("end", str(data.get("message", "")), "failed"))
        else:
            return
        self.changed()

    def _asked(self, response: str, prompt: str, options: list[str]) -> None:
        what, reason = split_reason(prompt)
        if reason in _SECRET:
            what = re.sub(r'".*"', self._words["secret"], what, flags=re.DOTALL)
        text = localized(what, self.locale).removesuffix("?")
        entry = next(
            (e for e in reversed(self.entries) if e.key[0] == response and e.state == "running"),
            None,
        )
        if entry is None:
            entry = self.add(Entry("action", text, key=(response, "")))
        elif not entry.notes:
            # The question says more than the label does.
            entry.text = text
        else:
            entry.notes.append(text)
        if reason:
            entry.notes.append(localized(reason, self.locale))
        entry.notes.append(self._words["waiting"])
        entry.state = "waiting"
        self._questions[response] = entry, len(entry.notes) - 1
        self._options[response] = [str(option) for option in options] or ["Allow"]

    def _answered(self, response: str, choice: str) -> None:
        asked = self._questions.pop(response, None)
        options = self._options.pop(response, ["Allow"])
        if asked is None:
            return
        entry, place = asked
        answer = "allowed" if choice == options[0] else "denied" if choice else "unanswered"
        entry.notes[place] = self._words[answer]
        if entry.state == "waiting":
            # An action goes on after a yes. A question of its own ends with the answer.
            yes = "running" if entry.key[1] else "ok"
            entry.state = yes if answer == "allowed" else "denied"

    def _ended(self, key: tuple[str, str], result: dict[str, Any]) -> None:
        entry = next((e for e in reversed(self.entries) if e.key == key), None)
        if entry is None:
            return
        if result.get("ok"):
            entry.state = "ok"
        elif entry.state != "denied":
            entry.state = "failed"
            entry.notes += causes.explained(result, self.locale)


_MARKS = {"ok": "listening", "failed": "error", "denied": "error", "waiting": "acting",
          "running": "thinking", "stopped": "paused"}  # fmt: skip


class _Mark(QWidget):
    """The sign of an entry on the line that runs through all of them."""

    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._p = palette
        self.state = ""
        self.first = self.last = False
        self.setFixedWidth(24)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = QPointF(12, 11)
        painter.setPen(QPen(self._p.border_strong, 1.5))
        if not self.first:
            painter.drawLine(QPointF(12, 0), center)
        if not self.last:
            painter.drawLine(center, QPointF(12, self.height()))
        color = getattr(self._p, _MARKS.get(self.state, "accent"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._p.panel_opaque)
        painter.drawEllipse(center, 11, 11)
        painter.setBrush(color)
        painter.drawEllipse(center, 8, 8)
        painter.setPen(
            QPen(
                self._p.panel_opaque,
                1.8,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
                Qt.PenJoinStyle.RoundJoin,
            )
        )
        if self.state == "ok":
            points = ((-3.4, 0.2), (-1.0, 2.8), (3.6, -2.6))
            painter.drawPolyline([center + QPointF(*point) for point in points])
        elif self.state in {"failed", "denied"}:
            painter.drawLine(center + QPointF(-2.7, -2.7), center + QPointF(2.7, 2.7))
            painter.drawLine(center + QPointF(-2.7, 2.7), center + QPointF(2.7, -2.7))
        elif self.state == "stopped":
            for x in (-1.8, 1.8):
                painter.drawLine(center + QPointF(x, -2.6), center + QPointF(x, 2.6))
        else:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(self._p.panel_opaque)
            if self.state in {"waiting", "running"}:
                for x in (-3.2, 0.0, 3.2):
                    painter.drawEllipse(center + QPointF(x, 0), 1.2, 1.2)
            else:
                painter.drawEllipse(center, 3, 3)


class _Row(QWidget):
    def __init__(self, palette: Palette, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.mark = _Mark(palette, self)
        self.what, self.below, self.when = QLabel(self), QLabel(self), QLabel(self)
        self.what.setObjectName("what")
        for label in (self.what, self.below):
            # Text from the screen or a model is read, never rendered.
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        self.what.setFont(font(FONT_PX))
        self.below.setFont(font(FONT_SMALL_PX))
        self.when.setFont(font(FONT_SMALL_PX))
        self.when.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignTrailing)
        texts = QVBoxLayout()
        texts.setContentsMargins(0, 2, 0, 14)
        texts.setSpacing(2)
        texts.addWidget(self.what)
        texts.addWidget(self.below)
        texts.addStretch(1)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.mark)
        layout.addLayout(texts, 1)
        layout.addWidget(self.when)

    def show_entry(self, entry: Entry, texts: dict[str, str], *, first: bool, last: bool) -> None:
        text = f"{texts['you']}: {entry.text}" if entry.kind == "you" else entry.text
        notes = list(entry.notes)
        if entry.kind == "action" and entry.state in {"ok", "failed", "stopped", "running"}:
            notes.append(texts[entry.state])
        self.what.setText(breakable(text))
        self.below.setText(breakable("\n".join(notes)))
        self.below.setVisible(bool(notes))
        self.when.setText(time.strftime("%H:%M", time.localtime(entry.at)))
        self.mark.state, self.mark.first, self.mark.last = entry.state, first, last
        self.mark.update()


class TimelinePanel(QWidget):
    """The window of the timeline, at the bottom right. It can be dragged by its title."""

    def __init__(
        self, timeline: Timeline, palette: Palette | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.timeline = timeline
        self._p = palette or Palette.system()
        self._texts = words(timeline.locale)
        self._drag: QPoint | None = None
        self._placed = self._excluded = False
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setLayoutDirection(strings.layout_direction(timeline.locale))
        self.setWindowTitle(self._texts["title"])
        self.setFixedSize(PANEL_WIDTH + 2 * SHADOW_ROOM, PANEL_HEIGHT + 2 * SHADOW_ROOM)

        title = QLabel(self._texts["title"], self)
        title.setObjectName("title")
        title.setFont(font(FONT_PX + 2))
        self.close_button = QToolButton(self)
        self.close_button.setIcon(icons.icon("close", self._p.text_dim))
        self.close_button.setFixedSize(30, 30)
        self.close_button.setAccessibleName(self._texts["close"])
        self.close_button.setToolTip(self._texts["close"])
        self.close_button.clicked.connect(self.hide)
        head = QHBoxLayout()
        head.addWidget(title)
        head.addStretch(1)
        head.addWidget(self.close_button)

        self._empty = QLabel(self._texts["empty"], self)
        self._empty.setObjectName("empty")
        self._empty.setWordWrap(True)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inside = QWidget()
        inside.setObjectName("inside")
        self._list = QVBoxLayout(inside)
        self._list.setContentsMargins(0, 4, 8, 0)
        self._list.setSpacing(0)
        self._list.addStretch(1)
        self.rows: list[_Row] = []
        self.scroll = QScrollArea(self)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(inside)
        # Whoever reads further up is left there. At the end, new entries come into view.
        self._follow = True
        self._bar = bar = self.scroll.verticalScrollBar()
        bar.valueChanged.connect(self._scrolled)
        bar.rangeChanged.connect(lambda _, end: bar.setValue(end) if self._follow else None)

        layout = QVBoxLayout(self)
        edge = SHADOW_ROOM + 18
        layout.setContentsMargins(edge, edge - 4, edge - 6, edge)
        layout.setSpacing(8)
        layout.addLayout(head)
        layout.addWidget(self._empty, 1)
        layout.addWidget(self.scroll, 1)
        self.week = QLabel(self)
        self.week.setFont(font(FONT_SMALL_PX))
        self.week.setWordWrap(True)
        self.week.hide()
        layout.addWidget(self.week)
        self._style()
        # A burst of events is drawn once.
        self._soon = QTimer(self)
        self._soon.setSingleShot(True)
        self._soon.setInterval(30)
        self._soon.timeout.connect(self.refresh)
        self.refresh()

    def _style(self) -> None:
        def css(color: QColor) -> str:
            return f"rgba({color.red()},{color.green()},{color.blue()},{color.alpha()})"

        p = self._p
        self.setStyleSheet(
            f"""
            QLabel {{ color: {css(p.text_dim)}; background: transparent; }}
            QLabel#title {{ color: {css(p.text)}; font-weight: 600; }}
            QLabel#what {{ color: {css(p.text)}; }}
            QScrollArea, QWidget#inside {{ background: transparent; }}
            QToolButton {{
                color: {css(p.text_dim)}; background: transparent; border: none;
                border-radius: 15px;
            }}
            QToolButton:hover {{ background: {css(p.control_hover)}; }}
            QScrollBar:vertical {{ background: transparent; width: 6px; margin: 0; }}
            QScrollBar::handle:vertical {{
                background: {css(p.border_strong)}; border-radius: 3px; min-height: 28px;
            }}
            QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
            QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
            """
        )

    def _scrolled(self, value: int) -> None:
        self._follow = value >= self.scroll.verticalScrollBar().maximum() - 4

    def changed(self) -> None:
        if self.isVisible() and not self._soon.isActive():
            self._soon.start()

    def refresh(self) -> None:
        entries = self.timeline.entries
        while len(self.rows) < len(entries):
            row = _Row(self._p)
            self._list.insertWidget(len(self.rows), row)
            self.rows.append(row)
        for place, entry in enumerate(entries):
            self.rows[place].show_entry(
                entry, self._texts, first=place == 0, last=place == len(entries) - 1
            )
        self._empty.setVisible(not entries)
        self.scroll.setVisible(bool(entries))

    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            self.open()

    def open(self) -> None:
        """Show the newest entries, also when the panel is open and scrolled up."""
        self._follow = True
        self.refresh()
        text = causes.week(diagnostics.recent(), diagnostics.KEEP_DAYS, self.timeline.locale)
        self.week.setText(text)
        self.week.setVisible(bool(text))
        if not self._placed:
            self._placed = True
            area = QGuiApplication.primaryScreen().availableGeometry()
            self.move(
                area.right() + 1 - self.width() + SHADOW_ROOM - SCREEN_GAP,
                area.bottom() + 1 - self.height() + SHADOW_ROOM - SCREEN_GAP,
            )
        self.show()
        self.raise_()
        self._bar.setValue(self._bar.maximum())

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._excluded:
            # The names of buttons stand here too. The eyes of the agent must not find them.
            self._excluded = exclude_from_capture(self)

    def paintEvent(self, event) -> None:  # noqa: N802
        room = SHADOW_ROOM
        body = QRect(room, room, self.width() - 2 * room, self.height() - 2 * room)
        draw_card(QPainter(self), body, self._p)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag = None

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)
