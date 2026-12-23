"""How one countdown's title and time are set on its picture, as its editor saves them.

The Home rows and the editor read the same published ``text_style``. AppDaemon stores what
an older editor sent, so a number can be text and a switch can be "true" or "false".
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

_COLOR = re.compile(r"#[a-fA-F0-9]{6}")
# Panel name, published field, least, most, and what the wall card uses without one.
SLIDERS: Final = (
    ("size", "font_size", 20, 80, 50),
    ("titleSize", "title_size", 10, 40, 24),
    ("position", "position_y", 0, 100, 70),
    ("titlePosition", "title_position_y", 0, 100, 8),
)
STYLE_KEYS: Final = frozenset({"color", "shadow", *(name for name, *_ in SLIDERS)})


def integer(value: object, low: int, high: int, *, published: bool = False) -> int:
    """A whole number within its range; published text such as "24" counts as one."""
    if published and isinstance(value, str) and re.fullmatch("[0-9]{1,3}", value):
        value = int(value)
    if type(value) is not int or not low <= value <= high:
        raise ValueError("rejected")
    return value


def countdown_style(value: object, *, published: bool) -> dict[str, Any]:
    """The complete, checked style of one entry. Raises ``ValueError`` for anything else."""
    if not isinstance(value, Mapping) or (not published and value.keys() != STYLE_KEYS):
        raise ValueError("rejected")
    color = value.get("color", "#ffd24a")
    if not isinstance(color, str) or not _COLOR.fullmatch(color):
        raise ValueError("rejected")
    shadow = value.get("text_shadow", True) if published else value["shadow"]
    if published and shadow in ("true", "false"):
        shadow = shadow == "true"
    if type(shadow) is not bool:
        raise ValueError("rejected")
    style: dict[str, Any] = {"color": color.lower(), "shadow": shadow}
    for name, field, low, high, default in SLIDERS:
        raw = value.get(field, default) if published else value[name]
        style[name] = integer(raw, low, high, published=published)
    return style


def home_style(value: object) -> dict[str, Any] | None:
    """The style a Home row carries, or ``None`` when the card should use its own.

    Without a saved title position the wall card keeps the title at the top edge, so the
    row leaves it out instead of naming the editor's starting value.
    """
    if not isinstance(value, Mapping):
        return None
    given = {name: item for name, item in value.items() if item is not None and item != ""}
    if not given:
        return None
    try:
        style = countdown_style(given, published=True)
    except ValueError:
        return None
    if "title_position_y" not in given:
        del style["titlePosition"]
    return style
