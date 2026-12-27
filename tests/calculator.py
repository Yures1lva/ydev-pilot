"""A pretend calculator that works like the one of macOS: its clear key changes with the display."""

from fake_desktop import Control, Pane

_ROWS = ("C%/", "789x", "456-", "123+", "0,=")


def calculator() -> Pane:
    pane = Pane(1, "Calculadora", app="Calculadora", box=(50, 40, 230, 330))
    shown = Control("text", "Visor", (20, 24, 190, 24), value="0")
    pane.controls.append(shown)
    clear: list[Control] = []

    def press(key: str) -> None:
        if key == "C":
            shown.value = "0"
        elif key == "=":
            left, _, right = (shown.value or "0").partition("+")
            shown.value = str(int(left) + int(right or 0))
        else:
            shown.value = key if shown.value == "0" else f"{shown.value}{key}"
        clear[0].name = "Limpar tudo" if shown.value == "0" else "Limpar"

    for row, keys in enumerate(_ROWS):
        for column, key in enumerate(keys):
            name = {"C": "Limpar tudo"}.get(key, key)
            box = (20 + 50 * column, 60 + 50 * row, 44, 44)
            control = Control("button", name, box, lambda key=key: press(key))
            pane.controls.append(control)
            if key == "C":
                clear.append(control)
    return pane


def display(pane: Pane) -> str:
    return pane.controls[0].value or ""
