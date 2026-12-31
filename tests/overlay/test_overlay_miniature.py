"""The small picture of a covered window: where it lies, what it shows, and when it goes away."""

import threading

import pytest
from PIL import Image
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QWidget

from conftest import wait_for
from ydev_pilot.interfaces import Behind
from ydev_pilot.overlay import theme
from ydev_pilot.overlay.app import SessionOverlay
from ydev_pilot.overlay.pointer import PointerLayer, PointerOverlay


class FakeScreen:
    def __init__(self, rect: QRect | None = None, name: str = "one") -> None:
        self._rect, self._name = rect or QRect(0, 0, 1200, 800), name

    def name(self) -> str:
        return self._name

    def geometry(self) -> QRect:
        return QRect(self._rect)

    def availableGeometry(self) -> QRect:  # noqa: N802
        return self._rect.adjusted(0, 30, 0, -70)

    def devicePixelRatio(self) -> float:  # noqa: N802
        return 1.0


def behind(box=(560, 380, 80, 40), pressed: bool = False) -> Behind:
    image = Image.new("RGB", (75, 50), (240, 240, 245))
    return Behind(image, (0.4, 0.4, 0.13, 0.1), box, "Calculator", pressed)


@pytest.fixture
def desk(qapp):
    QCursor.setPos(600, 400)
    widget = QWidget()
    widget.setFixedSize(1200, 800)
    widget.show()
    theme.set_reduced_motion(True)
    yield widget
    theme.set_reduced_motion(None)
    widget.close()


@pytest.fixture
def pointer(desk) -> PointerOverlay:
    return PointerOverlay(screens=[FakeScreen()], parent=desk)


def test_it_lies_in_a_free_corner(pointer) -> None:
    layer = pointer.layers[0]
    pointer.show_behind(behind())
    free = FakeScreen().availableGeometry()
    first = layer.miniature.geometry()
    assert free.contains(first)
    assert (first.center().x() < 600, first.center().y() > 400) == (True, True)

    # Neither on the control, nor on the bar, nor under the mouse.
    pointer.show_behind(None)
    QCursor.setPos(60, 100)
    pointer.show_behind(behind((40, 650, 60, 40)), [(900, 600, 280, 120)])
    last = layer.miniature.geometry()
    assert (last.center().x() > 600, last.center().y() < 400) == (True, True)


def test_without_a_free_corner_it_does_not_appear(pointer) -> None:
    pointer.show_behind(behind())
    pointer.show_behind(behind(), [(0, 0, 1200, 800)])
    layer = pointer.layers[0]
    assert layer.miniature.behind is None and not layer.isVisible()


def test_the_ring_is_on_the_control_and_inside_the_picture(pointer) -> None:
    small = pointer.layers[0].miniature
    pointer.show_behind(behind())
    inside, ring = small.picture_rect, small.ring_rect
    assert ring.center().x() == pytest.approx(inside.x() + 0.465 * inside.width(), abs=1)
    assert ring.center().y() == pytest.approx(inside.y() + 0.45 * inside.height(), abs=1)
    pointer.show_behind(Behind(behind().image, (0.99, 0.99, 0.3, 0.3), (560, 380, 9, 9), "A"))
    assert inside.contains(small.ring_rect)


def test_waiting_and_pressed_look_different_without_color(pointer) -> None:
    small = pointer.layers[0].miniature
    pointer.show_behind(behind())
    waits = small.grab().toImage().convertToFormat(small.grab().toImage().Format.Format_Grayscale8)
    pointer.show_behind(behind(pressed=True))
    done = small.grab().toImage().convertToFormat(waits.format())
    middle = small.ring_rect.center().toPoint()
    assert waits != done
    assert abs(waits.pixelColor(middle).value() - done.pixelColor(middle).value()) > 40


def test_a_click_goes_through(desk, pointer) -> None:
    pointer.show_behind(behind())
    layer = pointer.layers[0]
    for widget in (layer, layer.miniature):
        assert widget.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    assert desk.childAt(layer.miniature.geometry().center()) is None


def test_a_wait_stays_and_a_press_goes_away_with_its_picture(pointer, pump) -> None:
    layer = pointer.layers[0]
    small = layer.miniature
    pointer.show_behind(behind())
    assert not small._stay.isActive()
    small._stay.setInterval(30)
    pointer.show_behind(behind(pressed=True))
    # The end of the action takes the other marks away, but this one can still be seen.
    pointer.rest()
    assert layer.isVisible() and small.isVisible()
    wait_for(lambda: small.behind is None, pump, "it stayed")
    assert small._image.isNull() and not layer.isVisible()


def test_it_is_on_the_screen_of_the_control(desk) -> None:
    two = [FakeScreen(), FakeScreen(QRect(1200, 0, 1200, 800), "two")]
    pointer = PointerOverlay(screens=two, parent=desk)
    first, second = (layer.miniature for layer in pointer.layers)
    pointer.show_behind(behind())
    pointer.show_behind(behind((1800, 380, 80, 40)))
    assert first.behind is None and second.behind is not None
    # The places inside a layer count from its own corner.
    assert second.geometry().x() < 1200
    pointer.clear()
    assert second.behind is None


def test_a_layer_without_transparency_shows_none(desk) -> None:
    layer = PointerLayer(FakeScreen(), parent=desk, shaped=True)
    assert not layer.show_behind(behind(), ())
    assert layer.miniature.behind is None


def test_the_worker_does_not_wait_for_it(desk, pointer, pump) -> None:
    overlay = SessionOverlay(pointer, parent=desk)
    small = pointer.layers[0].miniature
    worker = threading.Thread(target=lambda: overlay.show_behind(behind()), daemon=True)
    worker.start()
    worker.join(1)
    assert not worker.is_alive()
    wait_for(lambda: small.behind is not None, pump, "it was not shown")
    overlay.show_behind(behind())
    overlay.show_behind(None)
    wait_for(lambda: small.behind is None, pump, "it was not taken away")
