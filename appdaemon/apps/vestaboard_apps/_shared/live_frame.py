"""A board frame whose template is filled in with the values of the moment."""

from __future__ import annotations

from providers.vestaboard.character_encoding import detect_border_color, text_to_grid
from vestaboard_apps._shared.template_resolver import StateGetter, resolve_template


def fill_template(
    template: str,
    state_getter: StateGetter,
    grid: list[list[int]] | None,
) -> tuple[list[list[int]], str]:
    """The grid to show for *template*, and one line for the log.

    The text is centered.  A solid color border of *grid*, the frame as it was
    saved or last shown, is kept, and the text stays inside it.
    """
    border = detect_border_color(grid) if grid else None
    text, resolutions = resolve_template(template, state_getter)
    filled = text_to_grid(text, justify="center", align="center", border=border)
    return filled, f"resolutions={resolutions} resolved_text={text!r} border={'no' if border is None else 'yes'}"
