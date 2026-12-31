"""Pointer layers: one transparent, click-through window per screen that points at things."""

from __future__ import annotations

import math
from collections.abc import Sequence

from PySide6.QtCore import (
    QEasingCurve,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QCursor,
    QGuiApplication,
    QImage,
    QPainter,
    QPen,
    QPolygonF,
    QRegion,
    QScreen,
)
from PySide6.QtWidgets import QWidget

from ydev_pilot.interfaces import Behind
from ydev_pilot.overlay import strings, theme
from ydev_pilot.overlay.compositor import x11_compositor_running
from ydev_pilot.overlay.miniature import Miniature
from ydev_pilot.overlay.theme import (
    GHOST_FADE_MS,
    GHOST_LINGER_MS,
    LABEL_RADIUS,
    RING_RADIUS,
    Palette,
    font,
    motion_duration,
    rgba,
)

WDA_EXCLUDEFROMCAPTURE = 0x11
WDA_MONITOR = 0x01


class PointerLayer(QWidget):
    """Draws a pulsing ring, a highlight box, a label callout and a ghost cursor on one screen.

    Coordinates passed in are global screen coordinates. ``to_local`` maps them onto this
    window, which covers exactly one screen.
    """

    glide_finished = Signal()

    def __init__(
        self,
        screen: QScreen,
        palette: Palette | None = None,
        *,
        parent: QWidget | None = None,
        shaped: bool | None = None,
    ) -> None:
        super().__init__(parent)
        # Without an X11 compositor a full-screen translucent layer paints opaque
        # black, so fall back to a shaped window masked to the drawn marks.
        self._shaped = (
            shaped
            if shaped is not None
            else parent is None
            and QGuiApplication.platformName() == "xcb"
            and x11_compositor_running() is False
        )
        self._p = palette if palette is not None else Palette()
        geometry = screen.geometry()
        try:
            self._dpr = max(1.0, float(screen.devicePixelRatio()))
        except (AttributeError, TypeError):
            self._dpr = 1.0
        # macOS places points in the unit Qt uses. Windows and X11 use physical pixels.
        self._scale = 1.0 if QGuiApplication.platformName() == "cocoa" else self._dpr
        self._global_geometry = QRect(
            geometry.x(),
            geometry.y(),
            round(geometry.width() * self._scale),
            round(geometry.height() * self._scale),
        )
        self._origin = self._global_geometry.topLeft()
        self._screen_name = screen.name()
        if parent is None:
            flags = (
                Qt.WindowType.Tool
                | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.WindowStaysOnTopHint
                | Qt.WindowType.WindowTransparentForInput
            )
            if QGuiApplication.platformName() == "xcb":
                # openbox and xfwm4 would wrap the layer in a frame that takes every click.
                flags |= Qt.WindowType.BypassWindowManagerHint
            self.setWindowFlags(flags)
            if self._shaped:
                self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
            else:
                self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
            self.setWindowTitle(strings.PRODUCT_NAME)
            self.setGeometry(geometry)
        else:
            # Embedded (screenshots, tests): transparent over the parent, clicks pass through.
            self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
            self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.setGeometry(QRect(geometry.topLeft(), geometry.size()))
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFont(font(theme.FONT_SMALL_PX, theme.FONT_WEIGHT))
        self._ring: QPoint | None = None
        self._label = ""
        self._box: QRect | None = None
        self._arrow_poly: QPolygonF | None = None
        self._arrow_entry = 1.0
        self._arrival: QVariantAnimation | None = None
        self._ghost: QPointF | None = None
        self._ghost_poly: QPolygonF | None = None
        self._ghost_alpha = 0.0
        #: Whether a task runs, during which the ghost stays where it is between two actions.
        self._held = False
        self._left_at: QPointF | None = None
        self._bend = 1.0
        self._pressing: QVariantAnimation | None = None
        self._press_phase = 0.0
        self._pulse_phase = 0.0
        self._pulse: QVariantAnimation | None = None
        self._glide: QVariantAnimation | None = None
        self._fade: QVariantAnimation | None = None
        self._linger = QTimer(self)
        self._linger.setSingleShot(True)
        self._linger.timeout.connect(self._fade_ghost)
        self._excluded = False
        self._screen = screen
        self.miniature = Miniature(self._p, self)
        self.miniature.dropped.connect(self._hide_when_empty)
        self.visible_before_hide = False
        self._mask_cache: dict[tuple, QRegion] = {}
        self._update_mask()

    @property
    def screen_name(self) -> str:
        return self._screen_name

    @property
    def origin(self) -> QPoint:
        return QPoint(self._origin)

    @property
    def device_pixel_ratio(self) -> float:
        return self._dpr

    @property
    def global_geometry(self) -> QRect:
        """The screen in the unit of the points passed in."""
        return QRect(self._global_geometry)

    def to_local(self, x: int, y: int) -> QPoint:
        return QPoint(
            round((int(x) - self._origin.x()) / self._scale),
            round((int(y) - self._origin.y()) / self._scale),
        )

    def to_local_rect(self, box: tuple[int, int, int, int]) -> QRect:
        x1, y1, x2, y2 = box
        return QRect(self.to_local(x1, y1), self.to_local(x2, y2)).normalized()

    def contains(self, x: int, y: int) -> bool:
        return self._global_geometry.contains(x, y)

    # ---------------------------------------------------------------- drawing commands

    def show_point(self, x: int, y: int, label: str = "") -> None:
        place = self.to_local(x, y)
        moved = place != self._ring
        self._ring = place
        self._label = label
        if moved:
            self._start_arrival()
        self._place_arrow()
        self._update_mask()
        self._start_pulse()
        self._appear()

    def show_box(self, box: tuple[int, int, int, int], label: str = "") -> None:
        x, y, width, height = box
        self._box = self.to_local_rect((x, y, x + width, y + height))
        if label:
            self._label = label
        self._update_mask()
        self._appear()

    def show_behind(self, behind: Behind, parts: Sequence[tuple[int, int, int, int]]) -> bool:
        """Show a covered control in a miniature, away from it, from the bar and from the mouse."""
        if self._shaped:
            return False  # Such a window has no place for a picture.
        free = getattr(self._screen, "availableGeometry", self._screen.geometry)()
        room = free.translated(-self._screen.geometry().topLeft())
        avoid = [
            self.to_local_rect((x, y, x + width, y + height))
            for x, y, width, height in (behind.box, *parts)
        ]
        mouse = self.mapFromGlobal(QCursor.pos())
        avoid.append(QRect(mouse.x() - 40, mouse.y() - 40, 80, 80))
        shown = self.miniature.show_behind(behind, room, avoid)
        if shown:
            self._appear()
        return shown

    def glide_time(self, x: int, y: int) -> int:
        """How many milliseconds the ghost cursor takes to a point."""
        way = QPointF(self.to_local(x, y)) - self._glide_start()
        length = math.hypot(way.x(), way.y())
        return min(
            theme.GHOST_GLIDE_MS,
            round(theme.GHOST_GLIDE_START_MS + theme.GHOST_GLIDE_MS_PER_POINT * length),
        )

    def glide_to(self, x: int, y: int, duration_ms: int) -> None:
        """Move the ghost cursor to a point over ``duration_ms``."""
        target = QPointF(self.to_local(x, y))
        start = self._glide_start()
        self._stop_anim("_glide")
        self._stop_press()
        self._stop_anim("_fade")
        self._linger.stop()
        self._ghost_alpha = 1.0
        if duration_ms <= 0 or motion_duration() == 0:
            self._move_ghost(target)
            self._update_mask()
            self.update()
            self._linger_then_fade()
            self.glide_finished.emit()
            return
        self._move_ghost(start)
        self._update_mask()
        anim = QVariantAnimation(self)
        anim.setDuration(duration_ms)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        way = target - start
        # A hand moves in a light arc. It bends to the other side every time.
        self._bend = -self._bend
        bow = self._bend * min(26.0, 0.13 * math.hypot(way.x(), way.y()))
        across = QPointF(-way.y(), way.x()) / (math.hypot(way.x(), way.y()) or 1.0)
        bend = start + way / 2 + across * bow
        anim.valueChanged.connect(
            lambda value: self._on_glide(start, bend, target, float(value))
        )
        anim.finished.connect(self.glide_finished)
        anim.finished.connect(self._linger_then_fade)
        self._glide = anim
        self._appear()
        anim.start()

    def press(self) -> None:
        """Let the ghost cursor press down where it is, with a ring that spreads out."""
        if self._ghost is None or self._ghost_alpha <= 0.0 or motion_duration() == 0:
            return
        self._stop_press()
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(theme.GHOST_PRESS_MS)
        anim.valueChanged.connect(self._on_press)
        self._pressing = anim
        anim.start()

    def _on_press(self, value: float) -> None:
        self._press_phase = float(value)
        self._move_ghost(self._ghost)
        self._update_mask()
        self.update()

    def _stop_press(self) -> None:
        self._stop_anim("_pressing")
        self._press_phase = 0.0

    def hold(self, held: bool) -> None:
        """Keep the ghost cursor on the screen while a task runs, and let it go afterwards."""
        if held == self._held:
            return
        self._held = held
        if held:
            self._linger.stop()
            if self._fade is not None:
                self._stop_anim("_fade")
                self._set_ghost_alpha(1.0)
        elif self._ghost is not None and self._glide_done:
            self._linger.start(theme.GHOST_STAY_MS)

    def rest(self) -> None:
        """Take the marks of a finished action away. The ghost cursor stays or leaves by itself."""
        if self._ghost is None or self._ghost_alpha <= 0.0:
            self.clear()
            return
        self._drop_marks()
        self._update_mask()
        self.update()

    @property
    def _glide_done(self) -> bool:
        return self._glide is None or self._glide.state() == QVariantAnimation.State.Stopped

    def _drop_marks(self) -> None:
        self._ring = None
        self._label = ""
        self._box = None
        self._stop_anim("_arrival")
        self._stop_pulse()
        self._place_arrow()

    def clear(self) -> None:
        self._ring = None
        self._label = ""
        self._box = None
        self._stop_press()
        self._move_ghost(None)
        self._left_at = None
        self._ghost_alpha = 0.0
        for name in ("_glide", "_fade", "_arrival"):
            self._stop_anim(name)
        self._stop_pulse()
        self._place_arrow()
        self._linger.stop()
        self._update_mask()
        if self.miniature.behind is None:
            self.hide()
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.isWindow() and not self._excluded:
            # The native window only exists once shown, so this runs on first show.
            self._excluded = exclude_from_capture(self)

    # ---------------------------------------------------------------- internals

    def _appear(self) -> None:
        self.show()
        if self.windowFlags() & Qt.WindowType.BypassWindowManagerHint:
            self.raise_()
        self.update()

    def _glide_start(self) -> QPointF:
        for place in (self._ghost, self._left_at):
            if place is not None:
                return place
        return self._cursor_start()

    def _cursor_start(self) -> QPointF:
        local = QPointF(self.mapFromGlobal(QCursor.pos()))
        return QPointF(
            min(max(local.x(), 0.0), float(self.width())),
            min(max(local.y(), 0.0), float(self.height())),
        )

    def _on_glide(
        self, start: QPointF, bend: QPointF, target: QPointF, progress: float
    ) -> None:
        if progress >= 1.0:
            self._move_ghost(target)
        else:
            along = theme.ease_like_a_hand(progress)
            left = 1.0 - along
            self._move_ghost(
                start * (left * left) + bend * (2.0 * left * along) + target * (along * along)
            )
        self._update_mask()
        self.update()

    def _move_ghost(self, pos: QPointF | None) -> None:
        """Move the ghost and rebuild its polygon outside the paint event.

        Building the polygon allocates several Python objects; doing it inside
        ``paintEvent`` lets those allocations trigger a cyclic collection in the
        middle of the native paint, so it happens here instead.
        """
        self._ghost = pos
        size = 1.0 - 0.18 * math.sin(math.pi * self._press_phase)
        self._ghost_poly = (
            QPolygonF([pos + offset * size for offset in _GHOST_ARROW])
            if pos is not None
            else None
        )

    def _linger_then_fade(self) -> None:
        if not self._held:
            self._linger.start(GHOST_LINGER_MS)

    def _fade_ghost(self) -> None:
        self._stop_anim("_fade")
        anim = QVariantAnimation(self)
        anim.setStartValue(1.0)
        anim.setEndValue(0.0)
        anim.setDuration(GHOST_FADE_MS if motion_duration() else 0)
        anim.valueChanged.connect(lambda value: self._set_ghost_alpha(float(value)))
        anim.finished.connect(self._ghost_left)
        self._fade = anim
        anim.start()

    def _hide_when_empty(self) -> None:
        if self._ring is None and self._box is None and self._ghost is None:
            self.hide()

    def _ghost_left(self) -> None:
        self._set_ghost_alpha(0.0)
        if self._ring is None and self._box is None:
            # The next task finds the ghost cursor where this one left it.
            left_at = self._ghost
            self.clear()
            self._left_at = left_at

    def _set_ghost_alpha(self, alpha: float) -> None:
        self._ghost_alpha = alpha
        if alpha <= 0.0:
            self._update_mask()
        self.update()

    def _start_pulse(self) -> None:
        self._stop_pulse()
        if motion_duration() == 0:
            self._pulse_phase = 0.0
            return
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(theme.PULSE_MS)
        anim.setLoopCount(-1)
        anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        anim.valueChanged.connect(self._on_pulse)
        self._pulse = anim
        anim.start()

    def _stop_pulse(self) -> None:
        if self._pulse is not None:
            self._pulse.stop()
            self._pulse.deleteLater()
            self._pulse = None
        self._pulse_phase = 0.0

    def _start_arrival(self) -> None:
        """Let the arrow come flying in from outside."""
        self._stop_anim("_arrival")
        self._arrow_entry = 1.0
        if motion_duration() == 0 or self._shaped:
            return
        self._arrow_entry = 0.0
        anim = QVariantAnimation(self)
        anim.setStartValue(0.0)
        anim.setEndValue(1.0)
        anim.setDuration(theme.ARROW_MS)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(self._on_arrival)
        self._arrival = anim
        anim.start()

    def _on_arrival(self, value: float) -> None:
        self._arrow_entry = float(value)
        self._place_arrow()
        self.update()

    def _place_arrow(self) -> None:
        """Build the arrow that points at the ring, outside the paint event like the ghost.

        It comes from below on the left. Where the screen has no room for that, it comes from
        the other side.
        """
        if self._ring is None:
            self._arrow_poly = None
            return
        reach = _ARROW_GAP + _ARROW_LENGTH + 16.0
        side = 1.0 if self._ring.x() - reach * _ARROW_X < 0 else -1.0
        below = -1.0 if self._ring.y() + reach * _ARROW_Y > self.height() else 1.0
        away = QPointF(side * _ARROW_X, below * _ARROW_Y)
        across = QPointF(-away.y(), away.x())
        # It nods towards the target once per pulse. A shaped window would need a mask per step.
        nod = 0.0 if self._shaped else 8.0 * math.sin(math.pi * self._pulse_phase)
        tip = QPointF(self._ring) + away * (_ARROW_GAP + nod + 60.0 * (1.0 - self._arrow_entry))
        self._arrow_poly = QPolygonF(
            [tip + away * along + across * wide for along, wide in _ARROW]
        )

    def _ring_geometry(self) -> tuple[float, float]:
        """Ring and halo radii for the current pulse phase.

        Shaped windows quantize both to whole pixels so the mask only has to
        change when the drawn ring actually moves to a new pixel ring.
        """
        radius = RING_RADIUS + 4.0 * self._pulse_phase
        halo = RING_RADIUS + 8.0 + 8.0 * self._pulse_phase
        if self._shaped:
            return float(round(radius)), float(round(halo))
        return radius, halo

    def _on_pulse(self, value: float) -> None:
        before = self._ring_geometry()
        self._pulse_phase = float(value)
        self._place_arrow()
        if self._shaped and self._ring_geometry() != before:
            self._update_mask()
        self.update()

    def _stop_anim(self, name: str) -> None:
        anim = getattr(self, name)
        if anim is not None:
            anim.stop()
            anim.deleteLater()
            setattr(self, name, None)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        # A shaped window has no alpha to blend with: anything translucent or
        # antialiased against the unpainted backing store comes out black or
        # stacks up frame after frame, so shaped marks are opaque and hard-edged
        # and the mask covers exactly the pixels drawn here.
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, not self._shaped)
        painter.setLayoutDirection(self.layoutDirection())
        if self._box is not None and not self._box.isEmpty():
            self._draw_box(painter)
        if self._ring is not None:
            self._draw_ring(painter)
            self._draw_arrow(painter)
            if self._label:
                self._draw_callout(painter, self._ring)
        if self._ghost is not None and self._ghost_alpha > 0.0:
            self._draw_ghost(painter)

    def _draw_box(self, painter: QPainter) -> None:
        ring_color = self._p.ring
        # Border only when shaped; the translucent fill has no alpha to blend with.
        painter.setBrush(Qt.BrushStyle.NoBrush if self._shaped else rgba(ring_color, 36))
        painter.setPen(QPen(ring_color, 2.0))
        painter.drawRoundedRect(QRectF(self._box), 8.0, 8.0)

    def _draw_ring(self, painter: QPainter) -> None:
        ring_color = self._p.ring
        radius, halo = self._ring_geometry()
        painter.setBrush(Qt.BrushStyle.NoBrush if self._shaped else rgba(ring_color, 44))
        painter.setPen(QPen(ring_color, 2.5))
        painter.drawEllipse(QPointF(self._ring), radius, radius)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        halo_color = (
            ring_color if self._shaped else rgba(ring_color, int(110 * (1.0 - self._pulse_phase)))
        )
        painter.setPen(QPen(halo_color, 2.0 if self._shaped else 1.0))
        painter.drawEllipse(QPointF(self._ring), halo, halo)

    def _draw_arrow(self, painter: QPainter) -> None:
        if self._arrow_poly is None:
            return
        painter.setOpacity(1.0 if self._shaped else self._arrow_entry)
        # A light and a dark edge keep it visible on every background.
        joined = (Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setBrush(self._p.ring)
        if not self._shaped:
            painter.setPen(QPen(QColor(10, 14, 22, 70), 9.0, *joined))
            painter.drawPolygon(self._arrow_poly)
        painter.setPen(QPen(QColor(255, 255, 255), 6.0, *joined))
        painter.drawPolygon(self._arrow_poly)
        painter.setPen(QPen(self._p.ring, 2.0, *joined))
        painter.drawPolygon(self._arrow_poly)
        painter.setOpacity(1.0)

    def _draw_ghost(self, painter: QPainter) -> None:
        painter.setOpacity(1.0 if self._shaped else self._ghost_alpha)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, not self._shaped)
        painter.setPen(QPen(QColor(20, 20, 24), 1.5))
        painter.setBrush(QColor(255, 255, 255))
        painter.drawPolygon(self._ghost_poly)
        if self._press_phase > 0.0 and not self._shaped:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(rgba(self._p.ring, round(230 * (1.0 - self._press_phase))), 2.5))
            reach = 4.0 + 16.0 * self._press_phase
            painter.drawEllipse(self._ghost, reach, reach)
        painter.setOpacity(1.0)

    def _update_mask(self) -> None:
        """Shaped-window fallback: clip the window to the pixels being drawn.

        Every unpainted pixel inside the mask shows as black (there is no
        alpha to blend with and nothing clears the backing store between
        frames), so the mask is built from the marks as actually rasterized
        -- ring and halo, box border, callout, ghost polygon -- never from
        their bounding shapes, which a geometric approximation cannot match
        pixel for pixel.
        """
        if not self._shaped:
            return
        region = QRegion()
        if self._box is not None and not self._box.isEmpty():
            box = self._box
            region += self._mask_region(
                ("box", box.x(), box.y(), box.width(), box.height()),
                box.adjusted(-2, -2, 2, 2),
                self._draw_box,
            )
        if self._ring is not None:
            radius, halo = self._ring_geometry()
            extent = int(halo) + 2
            region += self._mask_region(
                ("ring", self._ring.x(), self._ring.y(), radius, halo),
                QRect(
                    self._ring.x() - extent,
                    self._ring.y() - extent,
                    extent * 2,
                    extent * 2,
                ),
                self._draw_ring,
            )
            if self._arrow_poly is not None:
                bounds = self._arrow_poly.boundingRect().toAlignedRect().adjusted(-5, -5, 5, 5)
                region += self._mask_region(
                    ("arrow", bounds.x(), bounds.y(), bounds.width(), bounds.height()),
                    bounds,
                    self._draw_arrow,
                )
            if self._label:
                callout_box = self._callout_geometry(self._ring, self._label)[0]
                bounds = callout_box.toAlignedRect().adjusted(-1, -1, 1, 1)
                region += self._mask_region(
                    (
                        "callout",
                        bounds.x(),
                        bounds.y(),
                        bounds.width(),
                        bounds.height(),
                        self._label,
                        self.layoutDirection(),
                    ),
                    bounds,
                    lambda painter: self._draw_callout(painter, self._ring),
                )
        if self._ghost is not None and self._ghost_alpha > 0.0:
            bounds = QRect(round(self._ghost.x()) - 2, round(self._ghost.y()) - 2, 18, 24)
            region += self._mask_region(
                ("ghost", bounds.x(), bounds.y()),
                bounds,
                self._draw_ghost,
                cache=False,
            )
        if region.isEmpty():
            # X11 reads an empty mask as no mask, which would show the whole black window.
            self.hide()
            return
        self.setMask(region)

    def _mask_region(self, key, bounds: QRect, draw, *, cache: bool = True) -> QRegion:
        """Region of the pixels ``draw`` paints inside ``bounds``.

        The mark is rendered offscreen exactly as ``paintEvent`` draws it and
        the opaque pixels become the mask, so no unpainted pixel is included.
        """
        if cache and key in self._mask_cache:
            return self._mask_cache[key]
        image = QImage(bounds.size(), QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.setLayoutDirection(self.layoutDirection())
        painter.translate(-bounds.topLeft())
        draw(painter)
        painter.end()
        region = QRegion()
        for y in range(image.height()):
            run_start = None
            for x in range(image.width() + 1):
                opaque = x < image.width() and image.pixelColor(x, y).alpha() > 0
                if opaque and run_start is None:
                    run_start = x
                elif not opaque and run_start is not None:
                    region += QRect(bounds.x() + run_start, bounds.y() + y, x - run_start, 1)
                    run_start = None
        if cache:
            if len(self._mask_cache) > 64:
                self._mask_cache.clear()
            self._mask_cache[key] = region
        return region

    def _draw_callout(self, painter: QPainter, anchor: QPoint) -> None:
        box, label = self._callout_geometry(anchor, self._label)
        painter.setPen(Qt.PenStyle.NoPen)
        background = QColor(self._p.callout_bg)
        if self._shaped:
            background.setAlpha(255)
        painter.setBrush(background)
        painter.drawRoundedRect(box, LABEL_RADIUS, LABEL_RADIUS)
        painter.setPen(self._p.text)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, label)

    def _callout_geometry(self, anchor: QPoint, label: str) -> tuple[QRectF, str]:
        metrics = self.fontMetrics()
        margin = 8
        available = max(self.width() - 2 * margin, 1)
        text_rect = metrics.boundingRect(label)
        if text_rect.width() + 20 > available:
            # The label does not fit even with the margins; elide it to the measured space.
            elide = (
                Qt.TextElideMode.ElideLeft
                if self.layoutDirection() is Qt.LayoutDirection.RightToLeft
                else Qt.TextElideMode.ElideRight
            )
            label = metrics.elidedText(label, elide, available - 20)
            text_rect = metrics.boundingRect(label)
        width = text_rect.width() + 20
        height = text_rect.height() + 12
        right = anchor.x() + RING_RADIUS + 10
        left = anchor.x() - RING_RADIUS - 10 - width
        candidates = (
            (left, right)
            if self.layoutDirection() is Qt.LayoutDirection.RightToLeft
            else (right, left)
        )
        x = next(
            (
                candidate
                for candidate in candidates
                if margin <= candidate and candidate + width <= self.width() - margin
            ),
            min(max(candidates[0], margin), self.width() - margin - width),
        )
        y = anchor.y() - height - 8
        if y < 8:
            y = anchor.y() + RING_RADIUS + 8
        return QRectF(x, y, width, height), label


#: From the middle of the ring to the tip, and from the tip to the tail.
_ARROW_GAP = 38.0
_ARROW_LENGTH = 76.0
#: The direction from the target to the tail, of length 1.
_ARROW_X, _ARROW_Y = 0.6, 0.8
#: The outline from the tip: how far along the arrow, and how far to its side.
_ARROW = [
    (0.0, 0.0),
    (28.0, -18.0),
    (24.0, -7.0),
    (_ARROW_LENGTH, -4.0),
    (_ARROW_LENGTH, 4.0),
    (24.0, 7.0),
    (28.0, 18.0),
]

_GHOST_ARROW = [
    QPointF(0, 0),
    QPointF(0, 16),
    QPointF(4.6, 12.6),
    QPointF(7.6, 19),
    QPointF(10.2, 17.8),
    QPointF(7.3, 11.6),
    QPointF(12.4, 11.6),
]


# ---------------------------------------------------------------- capture exclusion


def exclude_from_capture(widget: QWidget) -> bool:
    """Keep a window out of screen captures where the platform supports that.

    Windows: SetWindowDisplayAffinity. macOS: NSWindow sharingType through pyobjc. Linux has
    no such API; the overlay hides for the capture frame instead.
    """
    # winId() is a real window only here. The offscreen platform of the tests counts 1, 2, 3, and
    # macOS ends the process when such a number is used as an address.
    native = QGuiApplication.platformName()
    if native == "windows":
        return _exclude_windows(widget)
    if native == "cocoa":
        return _exclude_macos(widget)
    return False


def _exclude_windows(widget: QWidget) -> bool:
    try:
        import ctypes

        set_affinity = ctypes.windll.user32.SetWindowDisplayAffinity
        set_affinity.restype = ctypes.c_int
        hwnd = ctypes.c_void_p(int(widget.winId()))
        for flag in (WDA_EXCLUDEFROMCAPTURE, WDA_MONITOR):
            if set_affinity(hwnd, flag):
                return True
    except Exception:
        return False
    return False


def _exclude_macos(widget: QWidget) -> bool:
    try:
        import objc
        from AppKit import NSWindowSharingNone

        view = objc.objc_object(c_void_p=int(widget.winId()))
        view.window().setSharingType_(NSWindowSharingNone)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- multi-screen routing


def screen_index(geometries: Sequence[QRect], x: int, y: int) -> int | None:
    """Index of the screen whose geometry contains a global point, or None."""
    for index, geometry in enumerate(geometries):
        if geometry.contains(x, y):
            return index
    return None


class PointerOverlay:
    """Routes global points to the layer of the screen they fall on."""

    def __init__(
        self,
        *,
        palette: Palette | None = None,
        screens: Sequence[QScreen] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        self._palette = palette
        self._parent = parent
        self._layout_direction = Qt.LayoutDirection.LeftToRight
        self._layers: list[PointerLayer] = []
        self._hidden = False
        self._held = False
        for screen in screens or ():
            self._layers.append(self._make_layer(screen))

    @property
    def layers(self) -> list[PointerLayer]:
        return list(self._layers)

    def sync_screens(self) -> None:
        """Create a layer for every screen that lacks one and drop layers without a screen."""
        wanted = list(QGuiApplication.screens())
        names = {screen.name() for screen in wanted}
        present = {layer.screen_name for layer in self._layers}
        for screen in wanted:
            if screen.name() not in present:
                self._layers.append(self._make_layer(screen))
        keep = []
        for layer in self._layers:
            if layer.screen_name in names:
                keep.append(layer)
            else:
                layer.clear()
                layer.deleteLater()
        self._layers = keep

    def _make_layer(self, screen: QScreen) -> PointerLayer:
        layer = PointerLayer(screen, self._palette, parent=self._parent)
        layer.setLayoutDirection(self._layout_direction)
        layer.hold(self._held)
        return layer

    def set_layout_direction(self, direction: Qt.LayoutDirection) -> None:
        self._layout_direction = direction
        for layer in self._layers:
            layer.setLayoutDirection(direction)

    def layer_for(self, x: int, y: int) -> PointerLayer | None:
        for layer in self._layers:
            if layer.contains(x, y):
                return layer
        return None

    def show_point(self, x: int, y: int, label: str = "") -> PointerLayer | None:
        layer = self.layer_for(x, y)
        if layer is not None:
            for other in self._layers:
                if other is not layer:
                    other.clear()
            layer.show_point(x, y, label)
        return layer

    def show_box(self, box: tuple[int, int, int, int], label: str = "") -> PointerLayer | None:
        x, y, width, height = box
        layer = self.layer_for(x + width // 2, y + height // 2)
        if layer is not None:
            layer.show_box(box, label)
        return layer

    def glide_to(self, x: int, y: int) -> PointerLayer | None:
        """Glide the ghost cursor to a point. A longer way takes longer, up to a limit."""
        layer = self.layer_for(x, y)
        if layer is None:
            return None
        layer.glide_to(x, y, layer.glide_time(x, y))
        return layer

    def show_behind(
        self, behind: Behind | None, parts: Sequence[tuple[int, int, int, int]] = ()
    ) -> None:
        """Show where a covered window is worked in. None takes the miniature away."""
        layer = None
        if behind is not None:
            x, y, width, height = behind.box
            layer = self.layer_for(x + width // 2, y + height // 2)
        for other in self._layers:
            if other is not layer:
                other.miniature.drop()
        if behind is not None and layer is not None:
            layer.show_behind(behind, parts)

    def press(self) -> None:
        for layer in self._layers:
            layer.press()

    def hold(self, held: bool) -> None:
        """Keep the ghost cursor on the screen between the actions of a task."""
        self._held = held
        for layer in self._layers:
            layer.hold(held)

    def rest(self) -> None:
        """Take the marks of a finished action away, but not the ghost cursor."""
        for layer in self._layers:
            layer.rest()

    def clear(self) -> None:
        self.hold(False)
        self.show_behind(None)
        for layer in self._layers:
            layer.clear()

    def hide(self) -> None:
        """Hide the pointer and discard its marks."""
        self.clear()

    def hide_for_capture(self, hidden: bool) -> None:
        """Linux fallback: hide the layers while a screenshot is taken, then restore them."""
        if hidden == self._hidden:
            return
        self._hidden = hidden
        for layer in self._layers:
            if hidden:
                layer.visible_before_hide = layer.isVisible()
                layer.hide()
            else:
                layer.setVisible(layer.visible_before_hide)

    @property
    def hidden_for_capture(self) -> bool:
        return self._hidden
