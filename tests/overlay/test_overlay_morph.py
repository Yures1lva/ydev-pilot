"""The icons, and the bar that grows out of the floating icon."""

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QColor
from PySide6.QtTest import QTest

from ydev_pilot.overlay import icons, morph, theme
from ydev_pilot.overlay.pill import Pill


class Screen:
    def availableGeometry(self) -> QRect:  # noqa: N802
        return QRect(0, 0, 1440, 860)


@pytest.fixture
def pill(qapp) -> Pill:
    theme.set_reduced_motion(False)
    widget = Pill(palette=theme.Palette.for_mode("dark"))
    widget.place(Screen())
    widget._room = lambda _point: Screen().availableGeometry()
    widget.show()
    QTest.qWait(20)
    yield widget
    widget.hide()
    widget.deleteLater()
    theme.set_reduced_motion(None)


def finish(pill: Pill) -> None:
    motion = pill._bar._fade
    if motion is not None:
        motion.setCurrentTime(motion.duration())
    assert pill._bar._fade is None


@pytest.mark.parametrize("name", icons.NAMES)
def test_every_icon_is_drawn_inside_its_box(qapp, name: str) -> None:
    image = icons.pixmap(name, QColor("#FF0000"), 24, 2).toImage()
    ink = [
        (x, y) for x in range(48) for y in range(48) if image.pixelColor(x, y).alpha() > 40
    ]
    assert len(ink) > 60
    assert all(1 <= value <= 46 for point in ink for value in point)


def test_the_two_states_of_the_microphone_and_the_voice_look_different(qapp) -> None:
    for on, off in (("mic", "mic_off"), ("speaker", "speaker_off")):
        red = QColor("#FF0000")
        assert icons.pixmap(on, red).toImage() != icons.pixmap(off, red).toImage()


def test_the_bar_grows_out_of_the_icon(pill: Pill) -> None:
    pill.collapse_to_orb()
    finish(pill)
    assert pill._orb.isVisible() and not pill._bar.isVisible()

    pill.expand_from_orb()
    effect = pill._bar.graphicsEffect()
    assert isinstance(effect, morph.Morph)
    face = pill._orb.geometry().center() - pill._bar.pos()
    assert effect.shape().toRect().contains(face)
    widths = []
    motion = pill._bar._fade
    motion.pause()
    for part in (0.0, 0.2, 0.5, 1.0):
        motion.setCurrentTime(min(motion.duration() - 1, round(part * motion.duration())))
        widths.append(effect.shape().width())
        pill._bar.grab()
    assert widths == sorted(widths) and widths[0] < 60 and widths[-1] > 700

    motion.resume()
    finish(pill)
    assert pill._bar.isVisible() and not pill._orb.isVisible()
    assert pill._bar.graphicsEffect() is None and not pill._dot.travels


def test_turning_back_half_way_starts_from_there(pill: Pill) -> None:
    pill.collapse_to_orb()
    pill._bar._fade.setCurrentTime(120)
    effect = pill._bar.graphicsEffect()
    half = effect.open
    assert 0.0 < half < 1.0

    pill.expand_from_orb()
    assert pill._bar.graphicsEffect() is effect
    assert effect.open == pytest.approx(half, abs=0.05)
    finish(pill)
    assert pill._bar.isVisible() and pill._bar.graphicsEffect() is None


def test_one_can_type_while_the_bar_still_opens(pill: Pill) -> None:
    pill.collapse_to_orb()
    finish(pill)
    pill.expand_from_orb(focus=True)

    assert pill._bar._fade is not None
    QTest.keyClicks(pill._field, "abre")
    assert pill._field.text() == "abre"
    assert pill._shape.contains(pill._orb.pos() + QPoint(40, 40))


def test_the_glass_keeps_its_strength_while_the_controls_come_in(pill: Pill) -> None:
    pill.collapse_to_orb()
    finish(pill)
    pill.expand_from_orb()
    motion = pill._bar._fade
    motion.pause()
    effect = pill._bar.graphicsEffect()
    # Glass without a control on it, between the text and the field.
    spot = QPoint(pill._field.x() - 5, pill._bar.height() // 2)
    seen = []
    for value in (0.7, 0.8, 0.9, 1.0):
        effect.set_open(value)
        image = pill.grab(pill._bar.geometry()).toImage()
        seen.append(image.pixelColor(spot * image.devicePixelRatio()).alpha())
    assert max(seen) - min(seen) <= 4, seen
