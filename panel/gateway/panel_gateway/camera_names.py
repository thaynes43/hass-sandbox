"""The short names on the camera wall.

Home Assistant names a camera by its place, its model and the resolution of its channel. The
wall shows the place alone. Where two cameras share a place it adds the type, then the whole
model, then a number, so that no two tiles read alike. Only known suffixes are taken off: a
word like "High" inside a place has a meaning.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

NAME_KEY = "cameraName"
WALL = 9
"""The tiles on the wall. Cameras after these are never shown."""

_SPACE = re.compile("[\\s\ufeff]+")
_CHANNEL = re.compile(r"(?:^| (?:[-–—] )?)(?:low|medium|high) resolution channel\Z", re.ASCII | re.IGNORECASE)
_MODEL = re.compile(
    r"(?:^| (?:[-–—] )?)(?:G[3-6]|AI) (Doorbell(?: Pro)?(?: PoE)?|Pro(?: Bullet)?|PTZ|Turret|Dome|Instant|Bullet|Flex)\Z",
    re.ASCII | re.IGNORECASE,
)
_DOORBELL = re.compile(r"Doorbell(?: Pro)?(?: PoE)?", re.ASCII | re.IGNORECASE)


def _forms(label: str) -> tuple[str, str, str]:
    """The place, the place with the camera's type, and all of the name but the channel."""
    full = _CHANNEL.sub("", _SPACE.sub(" ", label).strip(" "), count=1) or "Camera"
    model = _MODEL.search(full)
    if model is None:
        return full, full, full
    place, kind = full[: model.start()], _DOORBELL.sub("Doorbell", model[1], count=1)
    if place:
        return place, f"{place} {kind}", full
    return (kind if kind.lower() == "doorbell" else full), kind, full


def camera_names(labels: Sequence[str]) -> tuple[str, ...]:
    """The wall's name for each label, in the order of its tiles.

    Every camera counts, also one with no picture, so a name does not depend on what is
    online or enlarged.
    """
    forms = [_forms(label) for label in labels]
    names = [form[0] for form in forms]

    def repeated(index: int) -> bool:
        return sum(name.lower() == names[index].lower() for name in names) > 1

    for longer in (1, 2):
        names = [forms[i][longer] if repeated(i) else name for i, name in enumerate(names)]
    # A name the owner gave may already end in a number.
    used = {name.lower() for name in names}
    result = []
    for index, name in enumerate(names):
        if repeated(index):
            number = index + 1
            while (name := f"{forms[index][0]} #{number}").lower() in used:
                number += 1
            used.add(name.lower())
        result.append(name)
    return tuple(result)
