"""Requests that write something down in Notes: "Escreve comprar pão no Notas"."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ydev_pilot.actions.installed import path_of, plain
from ydev_pilot.agent.commands import Command

#: The button that starts a new note, in the languages the names of programs are known in.
NEW_NOTE = {"nova nota", "new note"}
_FRESH = {"nota nova", "nova nota", "new note"}
# "Escreve no Notas comprar pão". "Nas notas" needs a colon: it can also begin the text itself.
_BEFORE = re.compile(
    r"^(?:(?:no|in)\s+(?:app\s+)?(?:notas|notes)\b[\s:,]*|nas\s+notas\s*:\s*)(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_AFTER = re.compile(r"^(.+?)\s+nas\s+notas$", re.IGNORECASE | re.DOTALL)


_APP = r"(?:no|nas|na|em|in|on)\s+(?:o\s+)?(?:app\s+|aplicativo\s+)?(?:notas|notes)"
_LEAD = (
    r"(?:(?:bora|vamos|vamo|ent[aã]o|a[ií]|e\s+a[ií]|por\s+favor|quero|queria|preciso|pode|poderia"
    r"|consegue|eu|voc[eê]|me|agora)[\s,]+)*"
)
_LINK = (
    r"\s*(?::|\bpara\b|\bpra\b|\bde\b|\bque\b|\bdizendo(?:\s+que)?\b|\bcom\s+(?:o\s+)?(?:texto|t[ií]tulo)\b"
    r"|\be\s+(?:escrev[ea]|escrever|coloca|coloque|bota)\b)[\s:,]*"
)
# "Bora adicionar anotação de regar as plantas no Notas", "Cria uma nota nova: comprar pão".
_MAKE = re.compile(
    rf"^{_LEAD}(?:adicion(?:a|e|ar)|cri(?:a|e|ar)|faz(?:er)?|fa[cç]a|coloc(?:a|ar)|coloque"
    rf"|bot(?:a|e|ar)|p[oõ]e|registr(?:a|e|ar)|inclu(?:i|a|ir)|escrev(?:e|a|er))\s+(?:a[ií]\s+)?"
    rf"(?:uma\s+|a\s+|mais\s+uma\s+)?(?:nova\s+)?(?:anota[cç][aã]o|nota)(?:\s+nova)?"
    rf"(?:\s+{_APP})?{_LINK}(.+)$",
    re.IGNORECASE | re.DOTALL,
)
# "Anota no Notas regar as plantas". Without the program it can mean the window in front.
_JOT = re.compile(
    rf"^{_LEAD}anot(?:a|e|ar)\s+(?:a[ií]\s+)?(?:({_APP})[\s:,]*)?(?:que\s+)?(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_AT_END = re.compile(rf"^(.+?)[\s,]+{_APP}[\s.!]*$", re.IGNORECASE | re.DOTALL)
#: More than the note was asked for, so the model has to plan it.
_MORE = re.compile(
    r"\be\s+(?:depois|em\s+seguida|a[ií]|abr[ea]|mand[ae]|envi[ae]|cli(?:ca|que)|fech[ae]|copi[ae]"
    r"|compartilh[ae])\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Note:
    """A text for Notes. fresh asks for a new note, open for the program itself."""

    text: str
    fresh: bool = False
    open: bool = False


def _notes(name: str) -> bool:
    return (path_of(name) or "").endswith("/Notes.app")


def for_notes(commands: list[Command] | None) -> Note | None:
    """What to write in Notes, or None when the request is about something else."""
    if not commands or len(commands) > 2 or commands[-1].action != "type":
        return None
    text, target = commands[-1].text, commands[-1].target
    if len(commands) == 2:
        first = commands[0]
        if first.action == "open" and _notes(first.target) and (not target or _notes(target)):
            return Note(text, fresh=True, open=True)
        return None
    if plain(target).strip().removeprefix("uma ").removeprefix("a ") in _FRESH:
        return Note(text, fresh=True)
    if target:
        return Note(text) if _notes(target) else None
    found = _BEFORE.match(text) or _AFTER.match(text)
    return Note(found[1].strip()) if found and _notes("notes") else None


def spoken_note(request: str) -> Note | None:
    """The same for the ways people say it. Only what is plain: anything else goes to the model."""
    if _MORE.search(request) or not _notes("notes"):
        return None
    said = " ".join(request.split())
    if re.match(r"(?:voc[eê]\s+)?(?:pode|poderia|consegue)\b", said, re.IGNORECASE):
        said = said.rstrip(" ?")  # The question is whether I can, not part of the note.
    if found := _MAKE.match(said):
        text = found[1]
        ended = _AT_END.match(text)
        return Note((ended[1] if ended else text).strip(), fresh=True)
    if found := _JOT.match(said):
        ended = _AT_END.match(found[2])
        if found[1] or ended:
            return Note((ended[1] if ended else found[2]).strip(), fresh=True)
    return None
