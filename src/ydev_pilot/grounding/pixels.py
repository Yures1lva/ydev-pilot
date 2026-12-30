"""For models that point best in pixels of the picture they got, such as Claude."""

import math

from ydev_pilot.grounding.answer import NOT_FOUND, no_position, place, read_answer
from ydev_pilot.interfaces import Point, Shot

# The other schemas describe a grid from 0 to 1000, which would contradict the question.
SCHEMA = {
    "anyOf": [
        {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
            "additionalProperties": False,
        },
        {
            "type": "object",
            "properties": {"not_found": {"const": True}},
            "required": ["not_found"],
            "additionalProperties": False,
        },
    ]
}


def build_pixels_prompt(target: str, size: tuple[int, int]) -> str:
    return (
        f"The screenshot is {size[0]} pixels wide and {size[1]} pixels high.\n"
        f"Find this element in it: {target}\n"
        "Answer with one JSON object and nothing else. "
        'Use {"x": <integer>, "y": <integer>} for the middle of the element, in pixels from the '
        "top left corner of the screenshot. "
        'Use {"not_found": true} when the element is not in the screenshot.'
    )


def parse_pixels(text: str, shot: Shot, model_size: tuple[int, int]) -> Point:
    """Unlike on a grid, a small number here is a place near the corner and never a share."""
    values = read_answer(text)
    if values is None:
        return no_position(text, shot)
    if not values or min(values) < 0:
        return Point(*shot.origin, found=False, note=NOT_FOUND)
    shares = [value / model_size[index % 2] for index, value in enumerate(values)]
    if not all(math.isfinite(share) and share <= 1 for share in shares):
        return no_position(text, shot)
    return place(shares, shot)
