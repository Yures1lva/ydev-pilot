"""The Details button beside the end of a task."""

import pytest
from test_overlay_app import make_app

from conftest import wait_for  # same directory, placed on sys.path by pytest
from ydev_pilot import diagnostics
from ydev_pilot.overlay import theme
from ydev_pilot.overlay.pill import Pill


@pytest.fixture
def pill(qapp):
    pill = Pill(palette=theme.Palette.for_mode("dark"))
    pill.set_locale("pt-BR")
    pill.show_pill()
    yield pill
    pill.close()


def acting(pill: Pill, on: bool) -> None:
    pill.set_session_state(
        listening=False, speaking=False, acting=on, mic_muted=False, reply_voice=True
    )


def run(pill: Pill, route: str = "act", status: str = "failed") -> None:
    pill.set_transcript("ChatGPT: clicar Enviar", final=True)
    pill.begin_response("r1", route)
    acting(pill, True)
    pill.append_response_text("Not done.")
    pill.finish_response(status)


def test_the_caption_offers_details_only_at_the_end(pill: Pill) -> None:
    caption, pressed = pill._caption, []
    pill.details_requested.connect(lambda: pressed.append(True))
    pill.accompany()
    pill.begin_response("r1", "act")
    acting(pill, True)
    assert caption.stop.isVisible() and not caption.details.isVisible()
    pill.append_response_text("Not done.")
    pill.finish_response("failed")
    acting(pill, False)
    assert caption.details.isVisible() and not caption.stop.isVisible()
    assert caption.details.text() == "Detalhes"
    assert not caption.details.geometry().intersects(caption.label.geometry())
    assert caption.rect().contains(caption.details.geometry())
    caption.details.click()
    assert pressed == [True] and pill.is_brief  # the bar stays folded
    pill.set_takeover(True)
    assert not caption.details.isVisible()
    pill.set_takeover(False)
    pill.begin_response("r2", "act")
    assert not caption.details.isVisible()


def test_the_open_card_has_the_button_too_but_an_answer_has_none(pill: Pill) -> None:
    pill.expand_from_orb()
    run(pill)
    assert pill.reply.details.isVisible()
    pill.begin_response("r2", "answer")
    assert not pill.reply.details.isVisible()
    pill.finish_response("completed")
    assert not pill.reply.details.isVisible()


def test_the_end_waits_for_a_mouse_that_points_at_it(pill: Pill) -> None:
    pill.accompany()
    run(pill)
    pill.reply.pointed_at = lambda: True
    pill.reply.retention_timer.timeout.emit()
    assert pill.is_brief and pill._caption.isVisible() and pill.reply.retention_timer.isActive()
    pill.reply.pointed_at = lambda: False
    pill.reply.retention_timer.timeout.emit()
    assert not pill.is_brief


def test_details_open_the_newest_entries_and_never_close_them(
    qapp, backdrop, pump, monkeypatch
) -> None:
    steps = [{"ok": True}, {"ok": False, "cause": "menu_open"}]
    monkeypatch.setattr(diagnostics, "recent", lambda: steps)
    app, session = make_app(backdrop)
    panel = app.timeline_panel
    try:
        for number in range(30):
            session.emit("input_text", item_id="i", text=f"request {number}")
        wait_for(lambda: len(app.timeline.entries) == 30, pump, "the events did not arrive")
        app.pill.details_requested.emit()
        bar = panel.scroll.verticalScrollBar()
        wait_for(lambda: bar.maximum() > 0 and bar.value() == bar.maximum(), pump, "not at the end")
        assert panel.isVisible() and "1 of 2 steps" in panel.week.text() and panel.week.isVisible()
        bar.setValue(0)
        app.pill.details_requested.emit()
        wait_for(lambda: bar.value() == bar.maximum(), pump, "not back at the end")
        steps.clear()
        app.pill.details_requested.emit()
        assert panel.isVisible() and not panel.week.isVisible()
    finally:
        app.close()
