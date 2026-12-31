"""What went wrong in the real Safari, drawn again: the list of a choice on a web page."""

from typing import Any

import pytest
from PIL import Image

from fake_desktop import Control
from test_blocks import messenger  # noqa: F401
from test_bridge import Running, running  # noqa: F401
from test_only_window import start  # noqa: F401
from ydev_pilot.interfaces import Shot
from ydev_pilot.perception import only_window
from ydev_pilot.perception.windows import Window

MENU = 901


class Page:
    def __init__(self, call: Any, pane: Any) -> None:
        self.call, self.pane = call, pane

    def __call__(self, tool: str, **arguments: Any) -> dict[str, Any]:
        return self.call(tool, **arguments)  # type: ignore[no-any-return]


@pytest.fixture
def form(running: Running, messenger: Any, monkeypatch: Any) -> Any:  # noqa: F811
    """A page with a choice. macOS draws its list in a menu, which is no window of Safari."""
    pane, _, _, call = messenger
    menus: list[Window] = []
    chosen: list[str] = []

    def choose() -> None:
        chosen.append("Brasil")
        menus.clear()

    pane.app = pane.title = "Safari"
    pane.pid = 70
    box = (pane.box[0] + 20, pane.box[1] + 80, 120, 60)
    # The controls of a long page never tell that the list opened: they are only a part.
    pane.controls = [
        Control(
            "combobox", "País ou região", (20, 50, 120, 24),
            lambda: menus.append(Window(MENU, "", "Safari", 70, box)),
        ),
        Control("menuitem", "Brasil", (30, 90, 90, 20), choose),
        Control("button", "Broken", (200, 50, 80, 24), lambda: None),
    ]  # fmt: skip
    pane.focused = None
    alone = only_window.photograph

    def photograph(window: Window) -> Shot:
        if window.id != MENU:
            return alone(window)
        return Shot(Image.new("RGB", window.box[2:], "red"), 1, window.box[:2], 1.0)

    monkeypatch.setattr(only_window, "photograph", photograph)
    monkeypatch.setattr(running.desk, "menus", lambda one: list(menus), raising=False)
    assert call("look", program="Safari")["ok"]
    return Page(call, pane), menus, chosen


def test_a_choice_on_a_page_is_opened_and_made(form: Any) -> None:
    call, menus, chosen = form
    told = call("click", target="País ou região")
    assert told["ok"] and len(menus) == 1, told
    told = call("click", target="Brasil")
    assert told["ok"] and chosen == ["Brasil"] and menus == [], told


def test_a_click_beside_an_open_list_is_no_success(form: Any) -> None:
    call, menus, chosen = form
    pressed: list[str] = []
    page = call.pane
    page.controls[-1].act = lambda: pressed.append("beside")
    # This one lies under the list.
    under = Control("button", "Under", (40, 95, 20, 10), lambda: pressed.append("under"))
    page.controls.append(under)
    call("click", target="País ou região")
    for name in ("Broken", "Under"):
        told = call("click", target=name)
        assert (told["cause"], told["state"]) == ("menu_open", "not_done"), told
    assert pressed == [] and len(menus) == 1
    page.controls[1].box = (30, 900, 90, 20)
    told = call("click", target="Brasil")
    assert told["cause"] == "menu_open" and "first letters" in told["fix"] and chosen == [], told
    menus.clear()
    call("click", target="Broken")
    assert pressed == ["beside"]


def test_a_menu_that_fades_away_is_waited_for(form: Any, running: Running) -> None:  # noqa: F811
    call, menus, _ = form
    call.pane.controls[-1].act = menus.clear
    fading = [Window(MENU, "", "Safari", 70, (900, 700, 50, 50))]
    looks: list[int] = []

    def listed(_: Window) -> list[Window]:
        looks.append(1)
        return fading if len(looks) < 6 else []

    running.desk.menus = listed
    told = call("click", target="Broken")
    assert told["cause"] == "effect_unconfirmed", told


def test_a_name_with_a_word_of_the_title_is_the_whole_name(form: Any) -> None:
    pane = form[0].pane
    pane.title = "Teste Ydev Pilot"
    field = Control("textbox", "Nome de teste", (200, 90, 90, 24), value="")
    pane.controls.append(field)
    told = form[0]("type_text", text="abc", target="Nome de teste")
    assert told["ok"] and field.value == "abc", told


def test_a_click_without_an_effect_is_still_told(form: Any) -> None:
    told = form[0]("click", target="Broken")
    assert (told["cause"], told["state"]) == ("effect_unconfirmed", "uncertain"), told


def test_the_picture_shows_the_list_and_nothing_of_a_menu_beside_the_window(
    form: Any, monkeypatch: Any
) -> None:
    import base64
    import io

    call, menus, _ = form

    def colors() -> set[Any]:
        picture = base64.b64decode(call("look")["png_base64"])
        image = Image.open(io.BytesIO(picture)).convert("RGB")
        return {color for _, color in image.getcolors(1 << 24) or []}

    assert (255, 0, 0) not in colors()
    call("click", target="País ou região")
    assert (255, 0, 0) in colors()
    menus[0] = Window(MENU, "", "Safari", 70, (900, 700, 50, 50))
    taken: list[int] = []
    take = only_window.photograph
    monkeypatch.setattr(
        only_window, "photograph", lambda window: (taken.append(window.id), take(window))[1]
    )
    assert (255, 0, 0) not in colors()
    assert taken and MENU not in taken
