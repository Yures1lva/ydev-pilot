"""A plain sum for the Calculator: "Calcule 30 + 12 na calculadora". It needs no model."""

from __future__ import annotations

import re

from ydev_pilot.agent.notes import _LEAD

#: The clear key, in the languages the names of programs are known in.
CLEAR = {"limpar", "limpar tudo", "clear", "all clear", "c", "ac"}
DECIMAL = {"ponto", "virgula", "decimal", "point", "comma"}
_SIGNS = {
    "+": r"\+|mais|plus",
    "-": r"[-−–]|menos|minus",
    "×": r"[*x×]|vezes|multiplicado\s+por|times",
    "÷": r"[/÷]|dividido\s+por|divided\s+by",
}
_SIGN = "|".join(_SIGNS.values())
# "1.500" is a thousand and a half. "1.5" can mean two things, so the model gets it.
_NUMBER = r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?(?![\d.,]*\d)"
_SUM = rf"(?P<sum>{_NUMBER}(?:\s*(?:{_SIGN})\s*{_NUMBER})+)"
_VERB = (
    r"(?:calcul(?:a|e|ar)|faz(?:er)?|fa[cç]a|som(?:a|e|ar)|resolv(?:e|a|er)"
    r"|quanto\s+(?:[eé]|d[aá]|fica)|what\s+is|calculate)"
    r"(?:\s+(?:a[ií]|pra\s+mim|para\s+mim|a\s+conta(?:\s+de)?|o\s+c[aá]lculo(?:\s+de)?|a\s+soma(?:\s+de)?))*"
)
_NAME = r"(?:(?:app|aplicativo)\s+)?(?:calculadora|calculator)"
_IN = rf"(?:na|pela|no|in|on)\s+(?:the\s+)?{_NAME}"
_REQUESTS = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"{_LEAD}{_VERB}[\s:]+{_SUM}[\s,]+{_IN}",
        rf"{_LEAD}{_VERB}\s+{_IN}[\s,:]+{_SUM}",
        rf"{_LEAD}{_IN}[\s,:]+(?:{_VERB}[\s:]+)?{_SUM}",
        rf"{_LEAD}(?:abr(?:e|a|ir)|open)\s+(?:a\s+|the\s+)?{_NAME}(?:\s+e|,|\s+and)\s+{_VERB}[\s:]+{_SUM}",
    )
]
_PIECE = re.compile(rf"(?P<number>{_NUMBER})|(?P<sign>{_SIGN})", re.IGNORECASE)
_MOST_KEYS = 40


def spoken_sum(request: str) -> list[str] | None:
    """The keys of the sum without the equals key, or None when the request is anything else."""
    said = " ".join(request.split()).rstrip(" .!?")
    found = next((hit for each in _REQUESTS if (hit := each.fullmatch(said))), None)
    if found is None:
        return None
    keys: list[str] = []
    for piece in _PIECE.finditer(found["sum"]):
        if number := piece["number"]:
            whole, comma, rest = number.replace(".", "").partition(",")
            whole = whole.lstrip("0") or "0"
            if whole == "0" and not keys:
                return None  # The display shows this zero already, so the key proves nothing.
            keys += [*whole, *comma, *rest]
        else:
            keys.append(
                next(s for s, said in _SIGNS.items() if re.fullmatch(said, piece["sign"], re.I))
            )
    return keys if len(keys) <= _MOST_KEYS else None


def same_sum(keys: list[str], shown: str) -> bool:
    """Whether the calculator shows the sum of these keys. Every country groups digits its way."""
    signs = str.maketrans({"−": "-", "–": "-", "*": "×", "/": "÷"})
    return re.sub(r"[^\d+×÷-]", "", shown.translate(signs)) == "".join(keys).replace(",", "")


def written(keys: list[str]) -> str:
    """The sum the way people write it: 30 + 12."""
    return "".join(f" {key} " if key in _SIGNS else key for key in keys)
