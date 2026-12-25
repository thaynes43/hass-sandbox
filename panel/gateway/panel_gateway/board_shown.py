"""What the Vestaboard's flaps show, read back from the board itself.

``current_frame`` of the configuration publisher is the frame the controller chose. The board
can show another one: while it sleeps, after a write that failed, or when somebody used its own
app. HA's Vestaboard integration reads the board every 15 seconds and reports it as
``sensor.vestaboard_message``: 6 lines of 22 characters, with an emoji for each coloured flap.

The sensor is fixed here and belongs to the publisher that Home's Board binds. It is no item of
a view. It is read beside Home (``Upstream.optional``), so Home never waits for it, and while it
is missing the controller's frame stands in.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from panel_gateway.board_frame import CELLS, COLUMNS, ROWS
from panel_gateway.connected import BOARD_PUBLISHER, ConnectedFeature
from panel_gateway.policy import Policy

SHOWN = "sensor.vestaboard_message"
# The squares red, orange, yellow, green, blue, violet, white and black, and a full flap, which is drawn white on the
# board's own colour. The heart takes the degree sign's place on a Note. They are read here and never drawn as text.
_CELLS = str.maketrans({
    **dict(zip("\U0001f7e5\U0001f7e7\U0001f7e8\U0001f7e9\U0001f7e6\U0001f7ea\u2b1c\u2b1b\u25a0", "abcdefghg", strict=True)), "\u2764": "°", "\ufe0f": None,
    **{letter: "\0" for letter in "abcdefgh"},  # no lower case on the flaps, so none may pass for a colour
})
# The alphabet of ``board_frame`` and the degree sign, which has a flap but no key on the card.
_FRAME = re.compile(r"[ A-Z0-9!@#$()\-+&=;:'\"%,./?a-h°]{" + str(CELLS) + "}")


def shown_frame(state: object) -> str | None:
    """The board's own text as 132 cells, or ``None`` when it is not exactly one board."""
    if not isinstance(state, str) or len(state) > 2 * CELLS:
        return None
    rows = state.translate(_CELLS).split("\n")
    frame = "".join(rows)
    return frame if len(rows) == ROWS and all(len(row) == COLUMNS for row in rows) and _FRAME.fullmatch(frame) else None


def board_item(policy: Policy) -> str | None:
    """The one Home item that stands for the board."""
    home = policy.views.get("home")
    found = [
        key for key in (home.features if home else ())
        if isinstance(feature := policy.features[key], ConnectedFeature)
        and feature.group == "board" and feature.entity == BOARD_PUBLISHER
    ]
    return found[0] if len(found) == 1 else None


def overlay_board(model: dict[str, Any], item: str | None, optional: Mapping[str, tuple[str, int | None]]) -> None:
    """Put the flaps in place of the controller's frame. A display draws none while the controller is away."""
    row = model.get(item) if item is not None else None
    if row is not None and row["state"] == "ok" and SHOWN in optional and (frame := shown_frame(optional[SHOWN][0])) is not None:
        row["boardFrame"] = frame
        # These flaps do hang there, whatever the controller has chosen since. Emptied and not left out: it goes with the
        # write, and so a display hears of that.
        if "waits" in (status := row.get("boardStatus", {})):
            row["boardStatus"] = {**status, "waits": ""}
