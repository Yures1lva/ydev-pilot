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
            # The first press removes only the last number: "15+20" becomes "15+".
            kept = (shown.value or "").rpartition("+")
            shown.value = (
                "0"
                if clear[0].name == "Limpar tudo" or not kept[2]
                else (f"{kept[0]}{kept[1]}" or "0")
            )
        elif key == "=":
            shown.value = str(sum(int(part or 0) for part in (shown.value or "0").split("+")))
        else:
            shown.value = key if shown.value == "0" else f"{shown.value}{key}"
        cleared = key == "C" or shown.value == "0"
        clear[0].name = "Limpar tudo" if cleared else "Limpar"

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
