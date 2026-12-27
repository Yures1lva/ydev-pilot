"""The bar steps aside when it lies on what the agent wants to click."""

import threading

import pytest
from PySide6.QtCore import QRect
from PySide6.QtWidgets import QWidget

from conftest import wait_for  # same directory, placed on sys.path by pytest
from ydev_pilot.overlay.app import SessionOverlay
from ydev_pilot.overlay.pill import Pill


@pytest.fixture
def bar(qapp, monkeypatch):
    pill = Pill()
    screen = qapp.primaryScreen()
    monkeypatch.setattr(type(screen), "geometry", lambda _: QRect(0, 0, 1470, 956), raising=False)
    monkeypatch.setattr(
        type(screen), "availableGeometry", lambda _: QRect(0, 33, 1470, 843), raising=False
    )
    monkeypatch.setattr(pill, "screen", lambda: screen)
    pill.place(screen)
    pill.show()
    pill._arrange()
    yield pill
    pill.close()


def shown(pill: Pill) -> QRect:
    return pill._shape.boundingRect().translated(pill.pos())


def test_it_leaves_a_small_window_free(bar) -> None:
    y = bar.y()
    assert bar.step_aside((174, 326, 230, 550), (346, 780, 48, 48))
    assert not shown(bar).intersects(QRect(174, 326, 230, 550))
    assert bar.x() >= 404 and bar.x() + bar.width() <= 1470 and bar.y() == y
    # The agent, on its own thread, reads the new place.
    assert bar.places.window[0] == bar.x()


def test_it_stays_when_nothing_is_under_it(bar) -> None:
    before = bar.geometry()
    assert bar.step_aside((10, 40, 200, 200))
    assert bar.geometry() == before


def test_with_a_window_as_wide_as_the_screen_it_leaves_the_control_free(bar) -> None:
    control = QRect(700, shown(bar).center().y(), 40, 20)
    assert bar.step_aside((0, 33, 1470, 843), control.getRect())
    assert not shown(bar).intersects(control)
    assert QRect(0, 33, 1470, 843).contains(shown(bar))
    assert shown(bar).top() < 100


def test_the_thread_of_the_agent_waits_until_the_bar_is_gone(bar, pump) -> None:
    owner = QWidget()
    overlay = SessionOverlay(None, parent=owner, pill=bar)
    seen = []

    def work() -> None:
        overlay.step_aside((174, 326, 230, 550))
        seen.append(overlay.bar().window[0])

    worker = threading.Thread(target=work)
    worker.start()
    wait_for(lambda: bool(seen), pump, "the agent kept waiting")
    worker.join()
    assert seen[0] >= 404
    overlay.close()
