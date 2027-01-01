"""Fields for a date or a time, which a browser builds from one small box for each part."""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date, time, timedelta

_MONTHS = (
    "january janeiro enero",
    "february fevereiro febrero",
    "march marco marzo",
    "april abril",
    "may maio mayo",
    "june junho junio",
    "july julho julio",
    "august agosto",
    "september setembro septiembre",
    "october outubro octubre",
    "november novembro noviembre",
    "december dezembro diciembre",
)
#: Longest first, so that "may" does not take a part of "mayo".
_MONTH = {
    name: number
    for number, names in enumerate(_MONTHS, start=1)
    for full in names.split()
    for name in (full, full[:3])
}
_NAMED = "|".join(sorted(_MONTH, key=len, reverse=True))
_DAYS = {"hoje": 0, "today": 0, "amanha": 1, "tomorrow": 1, "ontem": -1, "yesterday": -1}
_TIME = re.compile(
    r"\b(\d{1,2})(?:[:h](\d{2})\b|h(?:oras?)?\b|(?= ?[ap]\.?m\b))(?: ?min)?(?: ?([ap])\.?m\b\.?)?"
)


def _plain(text: str) -> str:
    marks = unicodedata.normalize("NFKD", text.casefold())
    return " ".join("".join(c for c in marks if not unicodedata.combining(c)).split())


def entries(text: str, kinds: Sequence[str], today: date | None = None) -> list[str] | None:
    """What goes into each part of the field, or None when the text does not say all of it.

    Nothing is guessed: a date without its year, or 31/02, is not written at all.
    """
    left = _plain(text)
    found: dict[str, str] = {}
    if "hour" in kinds:
        clock = _TIME.search(left)
        if clock is None:
            return None
        hour, minute, half = int(clock[1]), int(clock[2] or 0), clock[3]
        if half and not 1 <= hour <= 12:
            return None
        if half:
            hour = hour % 12 + (12 if half == "p" else 0)
        try:
            time(hour, minute)
        except ValueError:
            return None
        found["half"] = "p" if hour >= 12 else "a"
        found["hour"] = f"{(hour - 1) % 12 + 1 if 'half' in kinds else hour:02}"
        found["minute"], found["second"] = f"{minute:02}", "00"
        left = left[: clock.start()] + left[clock.end() :]
    if "day" in kinds:
        day = _date(re.sub(r"\b(?:as|at|on|em|dia|no|o|the)\b", " ", left), kinds, today)
        if day is None:
            return None
        found |= {"day": f"{day.day:02}", "month": f"{day.month:02}", "year": f"{day.year:04}"}
    elif re.sub(r"\b(?:as|at)\b|\W", "", left):
        return None
    return [found[kind] for kind in kinds] if all(kind in found for kind in kinds) else None


def _date(text: str, kinds: Sequence[str], today: date | None) -> date | None:
    text = text.strip(" ,.;")
    if text in _DAYS:
        return (today or date.today()) + timedelta(days=_DAYS[text])
    if match := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text):
        year, month, day = map(int, match.groups())
    elif match := re.fullmatch(r"(\d{1,2})([/.-])(\d{1,2})\2(\d{4})", text):
        # 03/04 is read in the order that the field itself shows.
        first, second, year = int(match[1]), int(match[3]), int(match[4])
        in_order = kinds.index("day") < kinds.index("month")
        day, month = (first, second) if in_order else (second, first)
    elif match := re.fullmatch(
        rf"(\d{{1,2}})[ºo]?(?: de)? ({_NAMED})\.?(?: de)?,? (\d{{4}})", text
    ):
        day, month, year = int(match[1]), _MONTH[match[2]], int(match[3])
    elif match := re.fullmatch(rf"({_NAMED})\.? (\d{{1,2}})(?:st|nd|rd|th)?,? (\d{{4}})", text):
        month, day, year = _MONTH[match[1]], int(match[2]), int(match[3])
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None
