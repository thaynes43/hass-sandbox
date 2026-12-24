"""The finished picture of one device's day: paths, places, words and times. Every reading is made up."""

from __future__ import annotations

import json
import random
import re
from datetime import datetime
from itertools import combinations, product
from math import dist
from pathlib import Path
from typing import Any

import pytest

from panel_gateway.history_view import (
    ACROSS,
    ALONE,
    BESIDE,
    LOOKS,
    Day,
    ago,
    amount,
    clock,
    hours,
    lasted,
    messages,
    picture,
    said,
    trace,
)
from panel_gateway.state_history import DAY, LATEST, Run, Series, timeline

NOW = datetime.fromisoformat("2031-01-06T12:00:00-05:00").timestamp()
START = int(NOW) - DAY
LOOK = {fill: look for look, (fill, _) in LOOKS.items()}


def row(kind: str, state: str = "on", **attributes: Any) -> dict[str, Any]:
    return {"kind": kind, "state": state, "attributes": attributes}


def drawn(day: Day, device: dict[str, Any], unit: str = "", *, now: float = NOW, changed: int | None = None, plain: bool = False) -> dict[str, Any]:
    return picture(day, lambda state: said(device, state), unit, now, changed=changed, from_zero=unit == "W", plain=plain)


def steps(*values: float | None, step: int = 300) -> Day:
    return Day(START, step, [*values, *[None] * (36 - len(values))])


def test_a_gap_breaks_the_line_a_lone_reading_is_a_dot_and_extremes_stay_real() -> None:
    values: Series = [0, 40, 10, *[None] * 7, 20, *[None] * 25]
    area, line = trace(values, [], from_zero=True)
    assert line.startswith("M0,96Q8.6,6 ") and line.count("M") == 2 and line.endswith("M85.7,51L85.7,51")
    assert area.count("Z") == 1
    assert drawn(steps(0, 40, 10), row("sensor"), "W")["note"] == "Low 0 W · High 40 W"


def test_an_interval_that_is_not_recorded_yet_leaves_no_gap_at_either_end() -> None:
    edge: Series = [None, *[5.0] * 4, None]
    area, line = trace(edge, [], from_zero=True)
    assert line.startswith("M0,") and line.endswith("L300,6") and area.endswith("V100H0Z")
    # Two of them are a gap.
    assert trace([None, *edge, None], [], from_zero=True)[1].startswith("M85.7,")


def test_a_steady_reading_is_a_level_line_power_on_the_floor_and_a_temperature_in_the_middle() -> None:
    assert trace([0.0] * 36, [], from_zero=True)[1].startswith("M0,96")
    assert trace([71.0] * 36, [], from_zero=False)[1].startswith("M0,51")
    heights = [float(y) for y in re.findall(r",([\d.]+)", trace([71.0] * 4 + [71.1] + [71.0] * 31, [], from_zero=False)[1])]
    assert max(heights) - min(heights) < 8


def test_a_target_is_drawn_in_steps_on_the_scale_of_the_line_and_is_no_extreme() -> None:
    assert trace([70.0] * 4, [[66, 66, None, 72]], from_zero=False)[2] == "M0,96H100V96H200M300,6H300"
    day = Day(START, 1200, [70.0] * 72, [[60.0] * 72], [(0, "heating"), (43_200, "idle")])
    found = drawn(day, row("climate"), "°")
    assert len(found["line"]) == 3 and found["note"] == "Low 70° · High 70°"
    assert [bar[2:] for bar in found["bars"]] == [("var(--high)", "Idle", "var(--ink)"), ("var(--warm)", "Heating", "var(--surface)")]
    # A touch reads the temperature and what the thermostat did.
    assert found["points"][0] == (1.389, "Sun 12:00 PM · 70° · Heating") and found["points"][-1][1].endswith("70° · Idle")


def test_numbers_carry_their_unit() -> None:
    assert [amount(71.26, "°F"), amount(1234.5, "W"), amount(48, "%"), amount(-0.04, ""), amount(-3, "°")] == [
        "71.3°F", "1,234 W", "48%", "0", "-3°",
    ]


@pytest.mark.parametrize(("device", "state", "expected"), [
    (row("binary_sensor", device_class="motion"), "on", ("Motion", "on")),
    (row("binary_sensor", device_class="door"), "off", ("Closed", "idle")),
    (row("lock") | {"pending": "unlocking"}, "locked", ("Locked", "idle")),
    (row("lock"), "unlocked", ("Unlocked", "on")),
    (row("sensor"), "running", ("Running", "on")),
    (row("sensor"), "power_off", ("Power off", "idle")),
    (row("sensor"), "Ready", ("Ready", "idle")),
    (row("sensor"), "Off", ("Off", "idle")),
    (row("sensor"), "12", ("12", "idle")),
    (row("sensor", device_class="timestamp"), "2031-01-06T15:05:00+00:00", ("Mon 10:05 AM", "idle")),
    (row("climate"), "heating", ("Heating", "on")),
    (row("climate"), "idle", ("Idle", "idle")),
    (row("weather"), "partlycloudy", ("Partly cloudy", "on")),
    (row("weather"), "clear-night", ("Clear night", "on")),
    (row("media_player"), "paused", ("Paused", "idle")),
    (row("light"), "on", ("On", "on")),
])
def test_the_words_are_those_of_the_tile_and_a_machine_at_rest_looks_like_it(
    device: dict[str, Any], state: str, expected: tuple[str, str],
) -> None:
    assert said(device, state) == expected


def test_a_device_has_a_bar_in_its_words_and_its_changes_the_newest_first() -> None:
    runs: list[Run] = [(0, "off"), (36_000, "on"), (72_000, "off"), (79_200, None), (82_800, "off")]
    found = drawn(Day(START, runs=runs), row("binary_sensor", device_class="door"), changed=int(NOW) - 3600)
    assert "line" not in found
    assert found["note"] == "Open 1 time, 10 h in all · Changed 1 hour ago"
    # A rest without a word looks like the bar behind it. Another state is drawn over a rest.
    rest, away, on = "var(--high)", LOOKS["na"][0], "var(--primary)"
    assert found["bars"] == [
        (0, 41.667, rest, "Closed", "var(--ink)"), (91.667, 4.167, away, "", "var(--ink)"), (41.667, 41.667, on, "Open", "var(--surface)"),
    ]
    assert found["rows"] == [
        (rest, "Closed", "11:00 AM · now"), (away, "Unavailable", "10:00 AM · 1 h"),
        (rest, "Closed", "8:00 AM · 2 h"), (on, "Open", "Sun 10:00 PM · 10 h"),
    ]
    assert found["points"] == [
        (41.667, "Closed · before – Sun 10:00 PM · over 10 h"), (83.333, "Open · Sun 10:00 PM – 8:00 AM · 10 h"),
        (91.667, "Closed · 8:00 AM – 10:00 AM · 2 h"), (95.833, "Unavailable · 10:00 AM – 11:00 AM · 1 h"),
        (100, "Closed · 11:00 AM – now · 1 h"),
    ]


def test_each_word_has_a_look_and_only_one_that_says_it_all_is_summed_up() -> None:
    washer = drawn(Day(START, runs=[(0, "end"), (10, "running"), (20, "rinsing"), (30, "running")]), row("sensor"))
    assert [LOOK[fill] for fill, *_ in washer["rows"]] == ["s0", "s1", "s0"] and washer["note"] == ""
    heat = drawn(Day(START, runs=[(0, "off"), (5, "heating"), (10, "cooling"), (20, "fan")]), row("climate"))
    assert [LOOK[fill] for fill, *_ in heat["rows"]] == ["s0", "cool", "warm"]
    still = drawn(Day(START, runs=[(0, "on")]), row("light"), changed=int(NOW) - 3 * DAY)
    assert (still["note"], still["rows"]) == ("Changed 3 days ago", [])
    away = drawn(Day(START, runs=[(0, None)]), row("light"))
    assert away["bars"] == [(0, 100, LOOKS["na"][0], "Unavailable", "var(--ink)")]


def test_a_word_that_does_not_fit_its_part_of_the_bar_is_left_out() -> None:
    # "Partly cloudy" has 13 letters and needs one more: 15 % of a sheet, 31 % of a device's sheet, 43 % side by side.
    for letters, begin, fits in ((ACROSS, 0.86, False), (ACROSS, 0.85, True), (ALONE, 0.7, False), (ALONE, 0.69, True), (BESIDE, 0.58, False), (BESIDE, 0.57, True)):
        day = Day(START, runs=[(0, "sunny"), (begin * DAY, "partlycloudy")])
        found = picture(day, lambda state: said(row("weather"), state), "", NOW, changed=None, from_zero=False, plain=False, letters=letters)
        assert [bar[3] for bar in found["bars"]] == ["Sunny", "Partly cloudy" if fits else ""], (letters, begin)


def test_an_older_reading_still_ends_now() -> None:
    found = drawn(Day(START, 1200, [70.0] * 72, runs=[(0, "idle"), (DAY - 60, "heating")]), row("climate"), "°", now=NOW + 240)
    assert found["rows"] == [("var(--warm)", "Heating", "11:59 AM · now")]
    assert found["points"][-1] == (100, "Heating · 11:59 AM – now · 5 min")
    assert found["line"][1].endswith("L299.2,51"), "the line ends where its readings do"


def test_a_tile_gets_the_line_alone_or_the_reason_there_is_none() -> None:
    assert list(drawn(steps(40, 41), row("sensor"), "W", plain=True)) == ["note", "line"]
    assert drawn(steps(), row("sensor"), "W", plain=True) == {"note": "No readings for the last 3 hours"}
    assert drawn(Day(START, 1200, [None] * 72), row("sensor"), "W")["note"] == "No readings"


def test_only_the_last_state_goes_on_even_right_after_a_change() -> None:
    # The house's clock may also be a moment ahead of the gateway's.
    for at, before in ((NOW, .3), (NOW + .123456, .3), (NOW, 0), (NOW, -.2)):
        found = drawn(Day(START, runs=[(0, "on"), (50_430, "off"), (at - START - before, "on")]), row("light"), now=at)
        assert [when.partition(" · ")[2] for _, _, when in found["rows"]] == ["now", "9 h 59 min"], at


_CSS = Path(__file__).resolve().parents[2] / "client/src/styles/app.css"
_ROLE = re.compile(r"var\(--([\w-]+)\)")


def _palettes() -> dict[str, dict[str, str]]:
    """The first colors of each palette, over those of the page root."""
    rules: dict[str, dict[str, str]] = {}
    for selector, body in re.findall(r"([^{}@]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", _CSS.read_text(), flags=re.DOTALL)):
        for name in selector.split(","):
            rules.setdefault(name.strip(), {}).update(re.findall(r"--([\w-]+):\s*([^;]+);", body))
    return {name: rules[":root"] | own for name, own in rules.items() if name.startswith("[data-palette=") and "primary" in own}


def _oklab(color: str, colors: dict[str, str], dark: bool) -> list[float]:
    """Where a fill or an ink ends up on the display."""
    if mixed := re.fullmatch(r"color-mix\(in oklab, (.+) (\d\d)%, (.+)\)", color):
        share = int(mixed[2]) / 100
        return [share * one + (1 - share) * other for one, other in
                zip(_oklab(mixed[1], colors, dark), _oklab(mixed[3], colors, dark), strict=True)]
    if named := _ROLE.fullmatch(color):
        return _oklab(colors[named[1]].strip(), colors, dark)
    if pair := re.fullmatch(r"light-dark\((.+), (.+)\)", color):
        return _oklab(pair[2 if dark else 1].strip(), colors, dark)
    parts = [int(color[at:at + 2], 16) / 255 for at in (1, 3, 5)]
    red, green, blue = [part / 12.92 if part <= .04045 else ((part + .055) / 1.055) ** 2.4 for part in parts]
    long = (.4122214708 * red + .5363325363 * green + .0514459929 * blue) ** (1 / 3)
    middle = (.2119034982 * red + .6806995451 * green + .1073969566 * blue) ** (1 / 3)
    short = (.0883024619 * red + .2817188376 * green + .6299787005 * blue) ** (1 / 3)
    return [
        .2104542553 * long + .793617785 * middle - .0040720468 * short, 1.9779984951 * long - 2.428592205 * middle + .4505937099 * short,
        .0259040371 * long + .7827717662 * middle - .808675766 * short,
    ]


def _light(color: list[float]) -> float:
    lightness, a, b = color
    long, middle, short = [
        part ** 3 for part in (lightness + .3963377774 * a + .2158037573 * b, lightness - .1055613458 * a - .0638541728 * b,
                               lightness - .0894841775 * a - 1.291485548 * b)
    ]
    return -.0405 * long + 1.1123 * middle - .0718 * short


def test_a_word_is_readable_on_its_fill_and_no_fill_passes_for_another_in_any_palette() -> None:
    palettes = _palettes()
    assert len(palettes) >= 7
    for (name, colors), dark in product(palettes.items(), (False, True)):
        found: dict[str, list[float]] = {}
        for look, (fill, ink) in LOOKS.items():
            # Of a hatched fill each of the two stripes has to carry the word.
            stripes = re.findall(r"color-mix\([^%]+%, var\([^)]+\)\)|var\([^)]+\)", fill) if "gradient" in fill else [fill]
            assert len(stripes) == (2 if look == "na" else 1), look
            for stripe in stripes:
                found[look] = _oklab(stripe, colors, dark)
                high, low = sorted((_light(found[look]), _light(_oklab(ink, colors, dark))), reverse=True)
                assert (high + .05) / (low + .05) >= 4.45, (name, dark, look, stripe)
        for one, other in combinations(("idle", "s0", "s1", "s2", "s3"), 2):
            assert dist(found[one], found[other]) >= .075, (name, dark, one, other)


def test_every_answer_is_whole_and_bounded_because_the_display_draws_it_as_it_comes() -> None:
    paths = re.compile(r"(?:[MLQVH,. \-0-9]|Z)*", re.ASCII)
    # A color is always a role of the theme, whole or as a part over the card it lies on.
    one = r"var\(--(?:primary|muted|warm|cool|high|ink|surface)\)"
    part = rf"(?:{one}|color-mix\(in oklab, {one} \d\d%, {one}\))"
    role = re.compile(rf"{part}|repeating-linear-gradient\(135deg, {part} 0 4px, {part} 4px 9px\)")
    kinds = {
        "light": ["on", "off"], "lock": ["locked", "unlocking", "jammed"], "climate": ["heating", "idle", "off"], "weather": ["sunny", "snowy-rainy"],
        "sensor": ["Ready", "a_b", "<b>", "x" * 255, " ", "2031-01-06T01:00:00+00:00"], "media_player": ["playing", "idle"],
    }
    seen: set[str] = set()
    for seed in range(300):
        rng = random.Random(seed)
        kind = rng.choice(sorted(kinds))
        size, plain = rng.choice([0, 36, 72]), rng.random() < .2
        line: Series = [None if rng.random() < .2 else rng.choice([0, -3.25, 71, 1e6]) * rng.random() for _ in range(size)]
        starts = sorted({0, *(rng.randrange(DAY + 30) for _ in range(rng.choice([0, 1, 40])))})
        runs: list[Run] = [(at, rng.choice([*kinds[kind], None])) for at in starts] if rng.random() < .8 or not size else []
        aims: list[Series] = [[rng.choice([None, 66.0, 72.0]) for _ in line]] if size and rng.random() < .5 else []
        day = Day(START, DAY // size if size else 0, line, aims, runs)
        found = json.loads(json.dumps(drawn(day, row(kind), rng.choice(["", "°F", "W"]), changed=rng.choice([None, int(NOW)]), plain=plain), allow_nan=False))
        assert set(found) <= ({"note", "line"} if plain else {"note", "line", "bars", "marks", "points", "rows"}), seed
        assert type(found["note"]) is str and len(found["note"]) < 200
        assert all(paths.fullmatch(path) for path in found.get("line", [])) and len(found.get("line", [""] * 2)) in (2, 3)
        for left, width, fill, word, ink in found.get("bars", []):
            assert 0 <= left <= 100 and 0 <= width <= 100.001 - left and role.fullmatch(fill) and type(word) is str and role.fullmatch(ink)
        # The display takes a text of 132 characters for a frame of the Board.
        assert all(len(word) < 132 and role.fullmatch(fill) and when for fill, word, when in found.get("rows", []))
        for name in ("marks", "points"):  # each place is there once, from the left
            places = [place for place, _ in found.get(name, [])]
            assert places == sorted(set(places)) and all(0 < place <= 100.05 for place in places), (seed, name)
        seen |= {name for name, value in found.items() if value}
    assert seen == {"note", "line", "bars", "marks", "points", "rows"}


@pytest.mark.parametrize("times", [1, 150, 199, 200, 250, 400, 900])
def test_a_busy_day_says_how_often_it_really_was_and_lists_only_changes_that_were(times: int) -> None:
    said = [run for i in range(times) for run in ((300 + i * (DAY - 600) / times, "on"), (345 + i * (DAY - 600) / times, "off"))]
    runs, counts, exact = timeline([(0, "off"), *said])
    found = drawn(Day(START, runs=runs, counts=counts, exact=exact), row("binary_sensor", device_class="motion"))
    assert found["note"].startswith(f"Motion {times} time{'' if times == 1 else 's'}, ")
    assert (exact > 0) == (times >= 200)
    rows, last = found["rows"], found["rows"][-1]
    if exact:
        rows = rows[:-1]
        # The oldest of the newest can go on from a merged one with the same word. It then counts among those.
        assert LATEST - 1 <= len(rows) <= LATEST and last == ("", f"{2 * times - len(rows)} earlier changes", "")
    else:
        assert len(rows) == 2 * times
    assert all(when.endswith((" · 45 s", " · now")) for _, word, when in rows if word == "Motion")
    # A finger on the merged part reads the word and about when, and no length that nothing had.
    merged = [text for end, text in found["points"] if end <= exact / DAY * 100]
    assert all(re.fullmatch(r"(Motion|Clear) · around (Sun )?\d+:\d\d [AP]M", text) for text in merged) and bool(merged) == bool(exact)
    assert "around" not in found["points"][-1][1]


def test_a_busy_board_counts_every_message() -> None:
    runs, counts, exact = timeline([(at * 100.0, f"{at}".ljust(132)) for at in range(800)])
    found = messages(Day(START, runs=runs, counts=counts, exact=exact), NOW, changed=None)
    assert found["note"] == "799 messages" and len(found["rows"]) == LATEST + 1
    assert found["rows"][0][1].strip() == "799" and found["rows"][-1] == ("", "759 earlier messages", "")


def test_the_board_answers_with_its_frames() -> None:
    frame = "HI".ljust(132)
    found = messages(Day(START, runs=[(0, " " * 132), (3600, frame), (7200, None)]), NOW + 100, changed=int(NOW) - 60)
    assert found["rows"] == [("", "Not reported", "Sun 2:00 PM · now"), ("", frame, "Sun 1:00 PM · 1 h")]
    assert found["note"] == "2 messages · Changed 2 minutes ago" and list(found) == ["note", "rows"]
    for word, note in ((frame, "No new messages"), (None, "No messages recorded")):
        assert messages(Day(START, runs=[(0, word)]), NOW, changed=None) == {"note": note, "rows": []}


def test_ages_and_lengths_read_as_words() -> None:
    assert [ago(NOW - seconds, NOW) for seconds in (-5, 59, 60, 3540, 3600, 7300, DAY, 3 * DAY)] == [
        "just now", "just now", "1 minute ago", "59 minutes ago", "1 hour ago", "2 hours ago", "1 day ago", "3 days ago",
    ]
    assert [lasted(seconds) for seconds in (0.2, 59.4, 60, 3599, 3600, 11_100)] == ["1 s", "59 s", "1 min", "59 min", "1 h", "3 h 5 min"]


def test_the_clock_is_the_houses_and_names_12_and_6_also_on_the_days_it_changes() -> None:
    def marks(since: str) -> list[str]:
        start = datetime.fromisoformat(since).timestamp()
        return [f"{text} {place:.1f}" for place, text in hours(start, start + DAY)]

    assert marks("2031-01-06T12:20:00-05:00") == ["6 PM 23.6", "12 AM 48.6", "6 AM 73.6"]
    assert marks("2031-03-08T12:00:00-05:00") == ["6 PM 25.0", "12 AM 50.0", "6 AM 70.8", "12 PM 95.8"]
    assert marks("2031-11-01T12:00:00-04:00") == ["6 PM 25.0", "12 AM 50.0", "6 AM 79.2"]
    assert (clock(NOW - 60, NOW), clock(NOW - DAY, NOW)) == ("11:59 AM", "Sun 12:00 PM")
