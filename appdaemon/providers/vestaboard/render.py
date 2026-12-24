"""Draw a 6x22 frame as a PNG, in the proportions and colors of the real board.

An AI that judges a picture has to see what the family will see: 132 upright tiles
with gaps between them, not a grid of numbers. Pure Python, because the image has no
imaging library and a picture of flat tiles needs none.

A letter is drawn as a plain light bar. Pictures have none, and nothing reads text
from this image.
"""

from __future__ import annotations

import struct
import zlib

from providers.vestaboard.character_encoding import COLS, ROWS

#: One cell is 1.72 times as tall as it is wide, and so is the space a tile stands for.
CELL_W = 24
CELL_H = 41
_GAP_X = 4
_GAP_Y = 8
_BETWEEN = 24  # the light band between two frames

BOARD = (16, 17, 18)
FLAP = (35, 36, 38)
PAPER = (200, 200, 200)
TILE_COLORS: dict[int, tuple[int, int, int]] = {
    63: (218, 41, 28),
    64: (250, 116, 0),
    65: (252, 184, 27),
    66: (31, 154, 68),
    67: (32, 131, 213),
    68: (112, 47, 138),
    69: (255, 255, 255),
    70: (0, 0, 0),
}


def _row_pixels(row: list[int], inside: bool) -> bytes:
    line = bytearray()
    for code in row:
        if not inside:
            line += bytes(BOARD) * CELL_W
            continue
        color = TILE_COLORS.get(code, FLAP)
        half = _GAP_X // 2
        if 0 < code < 63:
            bar = (CELL_W - _GAP_X) // 3
            tile = bytes(FLAP) * bar + bytes(PAPER) * (CELL_W - _GAP_X - 2 * bar) + bytes(FLAP) * bar
        else:
            tile = bytes(color) * (CELL_W - _GAP_X)
        line += bytes(BOARD) * half + tile + bytes(BOARD) * half
    return bytes(line)


def render_png(*grids: list[list[int]]) -> bytes:
    """The frames below each other, as an RGB PNG. One frame is 528 by 246 pixels."""
    width = COLS * CELL_W
    height = len(grids) * ROWS * CELL_H + (len(grids) - 1) * _BETWEEN
    raw = bytearray()
    for number, grid in enumerate(grids):
        if number:
            raw += (b"\x00" + bytes(PAPER) * width) * _BETWEEN
        for row in grid:
            gap = b"\x00" + _row_pixels(row, inside=False)
            tiles = b"\x00" + _row_pixels(row, inside=True)
            half = _GAP_Y // 2
            raw += gap * half + tiles * (CELL_H - _GAP_Y) + gap * half

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )
