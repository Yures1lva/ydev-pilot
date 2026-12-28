"""The programs on this Mac under every name a person may use: "Calculator" and "Calculadora"."""

from __future__ import annotations

import plistlib
import re
import sys
import unicodedata
from functools import cache
from pathlib import Path

_FOLDERS = (
    "/Applications", "/Applications/Utilities", "/System/Applications",
    "/System/Applications/Utilities", "~/Applications",
)  # fmt: skip
#: Before the name of a program: "na calculadora", "in the calculator".
_INSIDE = "no|na|nos|nas|pelo|pela|in|in the|on|on the"
_OPENING = "abre|abra|abrir|open|start"
#: "Clica no Preview" means a button with that name, not the program.
_PRESSING = re.compile(
    r" (?:clica|clique|clicar|aperta|aperte|apertar|seleciona|selecione|toca|toque|click|press)\b"
)


def plain(text: str) -> str:
    """Lower case words without accents, with a space on both sides."""
    split = unicodedata.normalize("NFKD", text.casefold())
    bare = "".join(sign for sign in split if not unicodedata.combining(sign))
    words = " ".join(re.findall(r"[^\W_]+", bare))
    return f" {words} "


def _names(app: Path) -> set[str]:
    # Nobody says "Google Chrome" or "Microsoft Word" in full.
    names = {app.stem, re.sub(r"^(?:Google|Microsoft) ", "", app.stem)}
    try:
        with (app / "Contents/Resources/InfoPlist.loctable").open("rb") as file:
            table = plistlib.load(file)
    except (OSError, plistlib.InvalidFileException, ValueError):
        return names
    for language in ("pt_BR", "pt", "en"):
        words = table.get(language)
        if isinstance(words, dict):
            names |= {str(words[k]) for k in ("CFBundleDisplayName", "CFBundleName") if k in words}
    return names


@cache
def programs() -> dict[str, tuple[str, str]]:
    """The plain name of each program, with the name to show and the path. Read once."""
    if sys.platform != "darwin":
        return {}
    found: dict[str, tuple[str, str]] = {}
    for folder in _FOLDERS:
        for app in sorted(Path(folder).expanduser().glob("*.app")):
            for name in _names(app):
                found.setdefault(plain(name).strip(), (name, str(app)))
    found.pop("", None)
    return found


def path_of(name: str) -> str | None:
    known = programs().get(plain(name).strip())
    return known[1] if known else None


def other_program(name: str, app: str) -> bool:
    """Whether app is for sure another program. The title of a chat can say "Calculadora"."""
    wanted, its = path_of(name), path_of(app)
    return wanted is not None and its is not None and wanted != its


def named_in(request: str) -> str | None:
    """The program that a request wants to work in, or None when it names none for sure."""
    said = plain(request)
    if _PRESSING.search(said):
        return None
    hits = [
        name
        for key, (name, _) in programs().items()
        if re.search(rf" (?:(?:{_INSIDE})|(?:{_OPENING})(?: (?:o|a|the))?) {re.escape(key)} ", said)
    ]
    return max(hits, key=len, default=None)
