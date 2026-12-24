"""Makes src/styles/Roboto.woff2 from the font as published. The README says when and why.

    curl -LO https://registry.npmjs.org/@fontsource-variable/roboto/-/roboto-5.3.1.tgz
    tar xzf roboto-5.3.1.tgz package/files/roboto-latin-wght-normal.woff2
    uv run --with fonttools==4.69.1 --with brotli==1.2.0 python scripts/make-font.py \\
        package/files/roboto-latin-wght-normal.woff2 src/styles/Roboto.woff2
"""

import hashlib
import io
import sys
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.ttLib.scaleUpem import scale_upem
from fontTools.ttLib.tables.TupleVariation import TupleVariation
from fontTools.varLib.instancer import instantiateVariableFont
from fontTools.varLib.iup import iup_delta, iup_delta_optimize

SOURCE = "1404ca348bd75ef836f4dd8b6f2cc719458642d1237c368296b2fc652dca47dc"

# The weather value alone uses a weight below 400.
WEATHER = "0123456789.-°,"
# What stands beside it keeps the width it has at 400, corrected by this much.
BESIDE = {"F": 10, "C": -1, "K": 4, " ": -4, "\u2212": -1}

# Signs that neither the panel nor the Board has. The display's own font draws them, which on the
# wall is a Roboto as well. Letters with accents, fractions, °, ™, ® and © stay.
# A letter with two accents, as in Vietnamese, has no form of its own here and comes from there too.
UNUSED = "¡¿«»‚„¢£¤¥€§¶¦±¬⁄ªº¹¨¯´¸\u02bc\u02c6\u02da\u02dc\u0303\u0309\u0323"


def leave_out_points(font: TTFont, steps: int) -> None:
    """Between two points that move with the weight, a browser works out the points in between itself.

    Leave out each point for which it comes within so many steps of the grid. The last four numbers of a
    form hold its width and stay exactly as they are, so no letter, line or digit takes more or less room.
    """
    outlines, widths = font["glyf"], font["hmtx"].metrics
    for name, deltas in font["gvar"].variations.items():
        points, form = outlines._getCoordinatesAndControls(name, widths)
        if outlines[name].numberOfContours <= 0:
            continue
        for delta in deltas:
            whole = iup_delta(delta.coordinates, points, form.endPts)
            fewer = iup_delta_optimize([(round(x), round(y)) for x, y in whole], points, form.endPts, tolerance=steps)
            delta.coordinates = [*fewer[:-4], *whole[-4:]]


def make(source: bytes) -> bytes:
    if hashlib.sha256(source).hexdigest() != SOURCE:
        raise SystemExit("This is not the font of @fontsource-variable/roboto 5.3.1.")
    font = TTFont(io.BytesIO(source), recalcTimestamp=False)
    subsetter = subset.Subsetter(subset.Options(hinting=False, layout_features=["kern", "liga"]))
    subsetter.populate(unicodes=font.getBestCmap().keys() - {ord(sign) for sign in UNUSED})
    subsetter.subset(font)

    # The weights the panel uses: 400 to 800, and 350 for the weather value.
    instantiateVariableFont(font, {"wght": (350, 800)}, inplace=True)
    names = font.getBestCmap()
    weather = {names[ord(sign)] for sign in WEATHER}
    variations = font["gvar"].variations
    for glyph, deltas in variations.items():
        if glyph not in weather:
            variations[glyph] = [delta for delta in deltas if delta.axes["wght"][1] >= 0]
    for sign, width in BESIDE.items():
        deltas = variations.setdefault(names[ord(sign)], [])
        points = len(deltas[0].coordinates) - 4 if deltas else 0
        moved = [None] * points + [(0, 0), (width, 0), (0, 0), (0, 0)]
        deltas.append(TupleVariation({"wght": (-1.0, -1.0, 0.0)}, moved))

    # What a browser does not read. `gvar` gives the same widths as `HVAR`.
    font["fvar"].instances = []
    del font["HVAR"], font["STAT"]
    font["name"].names = [name for name in font["name"].names if name.nameID in (1, 2)]

    # Half the steps of the original grid: no outline moves by more than a thousandth of the text size.
    scale_upem(font, 1024)
    leave_out_points(font, 2)

    font.flavor = "woff2"
    made = io.BytesIO()
    font.save(made)
    return made.getvalue()


if __name__ == "__main__":
    Path(sys.argv[2]).write_bytes(make(Path(sys.argv[1]).read_bytes()))
