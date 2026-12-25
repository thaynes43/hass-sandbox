"""What cannot be done, and what went wrong."""

from __future__ import annotations


class Not(Exception):
    """It cannot be done, with the reason in words for people."""


def named(error: Exception) -> str:
    """What went wrong and where. Not what it says, because that may have the title of an event in it."""
    place = error.__traceback__
    while place is not None and place.tb_next is not None:
        place = place.tb_next
    where = f" in {place.tb_frame.f_code.co_filename.rpartition('/')[2]}, line {place.tb_lineno}" if place else ""
    return f"{type(error).__name__}{where}"
