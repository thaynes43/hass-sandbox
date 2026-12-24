"""Everything the Lunch and Schedule sheets are sent is whole, bounded and plain (OP1449).

The display draws these rows as they come. This states the contract of each part and
holds it against hostile publications. Every school, menu, class and note is made up.
"""

from __future__ import annotations

import json
import random
import re
import unicodedata
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from typing import Any

from panel_gateway.lunch_week import lunch_menus, lunch_week
from panel_gateway.schedule_cycle import schedule_cycle
from panel_gateway.schedule_glance import KNOWN_ICONS, schedule_glance
from panel_gateway.schedule_week import schedule_week
from panel_gateway.school_card import add_school_cards

_NOW = datetime(2026, 12, 15, 17, tzinfo=UTC)
_TODAY = date(2026, 12, 15)
_TOKEN = re.compile(r"[a-z]+(-[a-z]+)*")


# --- the contract ----------------------------------------------------------------------

def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2  # Raises on half of a pair.


def _line(value: object, limit: int, *, empty: bool = False) -> None:
    """One line of plain text: no control, layout or direction characters."""
    assert type(value) is str and _units(value) <= limit
    assert empty or value.strip()
    assert not any(unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp") for char in value)


def _day(value: object) -> str:
    assert type(value) is str and len(value) == 10 and date.fromisoformat(value).isoformat() == value
    return value


def _week(rows: Any, group: str) -> None:
    assert len(rows) <= (28 if group == "lunch" else 8)
    for row in rows:
        extra = {"menuLines"} if group == "lunch" else {"note", "classes"}
        assert {"date", "title", "text", "status"} <= set(row) <= {"date", "title", "text", "status"} | extra
        _day(row["date"])
        _line(row["title"], 80)
        _line(row["text"], 512, empty=group == "schedule")
        assert row["status"] in ("normal", "stale" if group == "lunch" else "partial")
        if "menuLines" in row:
            assert _units(row["menuLines"]) <= 512 and len(row["menuLines"].split("\n")) <= 66
            for line in row["menuLines"].split("\n"):
                _line(line, 512)
        if "note" in row:
            _line(row["note"], 512)
        if "classes" in row:
            assert type(row["classes"]) is list and 1 <= len(row["classes"]) <= 32
            for block in row["classes"]:
                _class(block, {"time"})


def _class(block: dict[str, Any], extra: set[str]) -> None:
    """One class: its row from 1, a name, a known icon, and who gives it where. No period code."""
    assert {"name", "icon"} <= set(block) <= {"name", "icon", "period", "who", "quiet"} | extra
    _line(block["name"], 64)
    assert len(block["icon"]) <= 24 and _TOKEN.fullmatch(block["icon"])
    # Text: a client of the release before calls it a code.
    assert "period" not in block or (type(block["period"]) is str and 1 <= int(block["period"]) <= 192)
    assert block.get("quiet", True) is True
    if "who" in block:
        _line(block["who"], 131)
    if "course" in block:
        _line(block["course"], 64)
    if "time" in block:
        assert re.fullmatch(r"[0-9: APM–]{9,20}", block["time"])


def _menus(menus: Any) -> None:
    assert set(menus) == {"target", "schools"}
    _day(menus["target"])
    schools = menus["schools"]
    assert 1 <= len(schools) <= 32 and len({school["title"] for school in schools}) == len(schools)
    # The sheet reads these lists as they come.
    assert type(schools) is list and all(type(school["days"]) is list for school in schools)
    assert sum(len(school["days"]) for school in schools) <= 256
    for school in schools:
        assert {"title", "status", "days"} <= set(school) <= {"title", "status", "days", "other"}
        assert school["status"] in ("normal", "stale", "unavailable")
        assert school.get("other", True) is True and not ("other" in school and school["status"] == "unavailable")
        _line(school["title"], 80)
        dates = [_day(day["date"]) for day in school["days"]]
        assert dates == sorted(set(dates))
        for day in school["days"]:
            if "unreadable" in day:
                assert day == {"date": day["date"], "unreadable": True}
                continue
            assert {"date"} < set(day) <= {"date", "notice", "options", "includes"}
            if "notice" in day:
                _line(day["notice"], 1024)
            for texts in (day.get("options"), day.get("includes")):
                assert texts is None or (type(texts) is list and 1 <= len(texts) <= 64)
                for text in texts or ():
                    _line(text, 1024)


def _glance(rows: Any) -> None:
    assert 1 <= len(rows) <= 2
    dates = [_day(row["date"]) for row in rows]
    assert dates == sorted(set(dates))
    for row in rows:
        assert set(row) == {"date", "day", "note", "icons"}
        assert row["day"] is None or (type(row["day"]) is int and 1 <= row["day"] <= 6)
        _line(row["note"], 80, empty=True)
        assert len(row["icons"]) <= 9 and all(len(icon) <= 24 and _TOKEN.fullmatch(icon) for icon in row["icons"])
        assert row["day"] is not None or row["note"] or row["icons"]


def _cycle(cycle: Any) -> None:
    assert set(cycle) == {"status", "periods", "days"} and cycle["status"] in ("normal", "partial")
    assert type(cycle["days"]) is list and len(cycle["days"]) == 6 and any(cycle["days"])
    assert all(type(day) is list and len(day) <= 32 for day in cycle["days"])
    assert type(cycle["periods"]) is int
    for block in (block for day in cycle["days"] for block in day):
        _class(block, {"course"})
        assert 1 <= int(block["period"]) <= cycle["periods"]


def _sheet(sheet: dict[str, Any], row: dict[str, Any]) -> None:
    """The words of the Schedule sheet. It draws them as they come, and finds the rows of a day by its date."""
    assert set(sheet) == {"today", "days", "shown", "tags", "legend", "after"}
    dates = [day["date"] for day in sheet["days"]]
    assert dates == sorted(set(dates)) and all(date.fromisoformat(day).isoformat() == day for day in (*dates, sheet["shown"], sheet["today"]))
    if "schoolDays" in row:
        assert {day["date"] for day in row["schoolDays"]} <= set(dates) and sheet["shown"] in dates and len(dates) <= 7 + len(row["schoolDays"])
    else:
        assert not dates
    for day in sheet["days"]:
        assert set(day) == {"date", "when", "name", "heading"} and day["when"] in ("earlier", "today", "tomorrow", "later")
        assert re.fullmatch(r"\w{3,8} · [A-Z][a-z]{2} \d{1,2}", day["name"])
        assert re.fullmatch(r"(\w+ · )?[A-Z][a-z]+day, [A-Z][a-z]+ \d{1,2}", day["heading"])
    # The same dates for a display that is still without a link on another day. No word says how far away one is.
    assert set(sheet["after"]) == {"days", "shown", "tags"} and sheet["after"]["tags"] == []
    assert sheet["after"]["shown"] in dates or not dates
    assert [day["date"] for day in sheet["after"]["days"]] == dates
    for day in sheet["after"]["days"]:
        assert set(day) == {"date", "name", "heading"}
        assert re.fullmatch(r"(Mon|Tue|Wed|Thu|Fri|Sat|Sun) · [A-Z][a-z]{2} \d{1,2}", day["name"])
        assert re.fullmatch(r"[A-Z][a-z]+day, [A-Z][a-z]+ \d{1,2}", day["heading"])
    assert len(sheet["tags"]) == 6 and all(re.fullmatch(r"|Today|Tomorrow|[A-Z][a-z]+day|[A-Z][a-z]{2}, [A-Z][a-z]{2} \d{1,2}", tag) for tag in sheet["tags"])
    subjects = [(item["icon"], item["name"]) for item in sheet["legend"]]
    assert len(set(subjects)) == len(subjects) and all(set(item) <= {"icon", "name", "course", "quiet"} for item in sheet["legend"])
    # Nothing is explained that the rotation does not have, so its own rules hold here as well.
    assert set(subjects) == {(item["icon"], item["name"]) for day in row.get("scheduleCycle", {}).get("days", ()) for item in day}


# --- hostile publications --------------------------------------------------------------

_ODD: tuple[object, ...] = (
    "", " ", "\ufeff", "\u00a0", "a\nb", "a\tb", "a\r\nb", "a\0b", "a\x85b", "a\u202eb", "a\u2066b", "a\u2028b", "a\u2029b",
    "\ud800", "x\udfff", "<b>", "&amp;", "sensor.private", "https://synthetic.invalid",
    *("A" * size for size in (64, 65, 80, 81, 512, 513, 1024, 1025, 4097)),
    *("\U0001f3a8" * size for size in (32, 33, 40, 41, 256, 257, 512, 513)), "a" + "\U0001f3a8" * 256,
    None, 7, True, [], {},
)
_GOOD = ("Soup", "Rice & beans", "Early release", "No school", "Math", "Übung", "日本", "Crème brûlée, à la carte")


class _Source:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.hides = self.rng.random() < 0.3

    def word(self, odd: float = 0.05) -> object:
        if self.rng.random() < odd:
            return self.rng.choice(_ODD)
        return f"{self.rng.choice(_GOOD)} {self.rng.randint(1, 99)}"

    def flags(self) -> dict[str, object]:
        if not self.hides or self.rng.random() < 0.9:
            return {}
        return dict([self.rng.choice([("hidden", True), ("hidden", "false"), ("private", True), ("hide_on_calendars", "1")])])

    def menu_day(self) -> dict[str, object]:
        rng = self.rng
        stamp = _TODAY + timedelta(days=rng.randint(-40, 60)) if rng.random() < 0.97 else date(rng.choice([1, 999, 9999]), 1, 1)
        count = rng.choice([0, 1, 2, 4]) if rng.random() < 0.95 else rng.choice([64, 65])
        roles = ["option", "option", "includes"] if rng.random() < 0.98 else ["other"]
        day: dict[str, object] = {
            "year": stamp.year, "month": stamp.month, "day": stamp.day, "notice": rng.choice([None, "", self.word()]),
            "items": [{"name": self.word(0.02), "role": rng.choice(roles), **self.flags()} for _ in range(count)],
            **self.flags(),
        }
        if rng.random() < 0.03:
            day[rng.choice(list(day))] = rng.choice(_ODD)
        return day

    def lunch(self) -> tuple[dict[str, object], str]:
        rng = self.rng
        names = rng.sample(["North", "South", "East", "Selected school 1", "A" * 80, "A" * 81, "\U0001f3a8" * 40], rng.randint(1, 5))
        schools = [
            {
                "name": name, "days": [self.menu_day() for _ in range(rng.choice([0, 5, 40, 128, 129]))],
                "fetch_status": rng.choice(["ok", "ok", "error", None]), **self.flags(),
            }
            for name in rng.choices(names, k=rng.randint(1, 5))
        ]
        return {"schools": schools, "show_tomorrow_after": "13:00:00"}, json.dumps(names)

    def classes(self) -> object:
        rng = self.rng
        count = rng.randint(1, 6) if rng.random() < 0.9 else rng.choice([9, 10, 32, 33])
        return rng.choice([None, [], [{
            "short": rng.choice([None, "", self.word()]), "course": self.word(0.02),
            "period": rng.choice(["1", "6B1", "ADV", "B 3", "é", 4, None]),
            "teacher": rng.choice([None, "Alder, M", self.word()]), "room": rng.choice([None, "7", self.word()]),
            "start": rng.choice(["08:00", "12:30", "bad", None]), "end": rng.choice(["09:00", "13:10"]),
            "icon": rng.choice([*(f"mdi:{icon}" for icon in sorted(KNOWN_ICONS)), "mdi:<svg>", "flask", None, 3]), **self.flags(),
        } for _ in range(count)]])

    def date_row(self, stamp: str) -> dict[str, object]:
        days: list[object] = [None, 1, 3, 6] if self.rng.random() < 0.97 else [0, 7, 2.5, "3", True]
        note = self.rng.choice([None, "", "", self.word()])
        return {"date": stamp, "day": self.rng.choice(days), "note": note, "classes": self.classes(), **self.flags()}

    def schedule(self) -> dict[str, object]:
        stamps = [(_TODAY + timedelta(days=offset)).isoformat() for offset in range(12)]
        return {
            "days": {stamp: self.date_row(stamp) for stamp in self.rng.sample(stamps, self.rng.randint(0, 8))},
            "today": self.date_row(stamps[0]), "next": self.date_row(self.rng.choice(stamps[1:])),
            "cycle": {str(day): self.classes() or [] for day in range(1, 7)},
            "dates": {stamp: self.rng.choice([None, 1, 6, 7, "2"]) for stamp in self.rng.sample([*stamps, "2026-02-30"], 4)},
            "closures": self.rng.choice([None, {}, {self.rng.choice(stamps): self.word()}]),
        }


def test_whatever_is_published_the_sheets_get_only_whole_plain_bounded_parts() -> None:
    sent: Counter[str] = Counter()
    for seed in range(400):
        source = _Source(seed)
        attrs, selection = source.lunch()
        lunch: dict[str, Any] = {"selection": selection, "now": _NOW, "source_state": source.rng.choice(["ok", "error"]), "season": True}
        if rows := lunch_week(attrs, **lunch):
            sent["week"] += 1
            _week(rows, "lunch")
        if menus := lunch_menus(attrs, **lunch):
            sent["menus"] += 1
            _menus(menus)
        attrs, state = source.schedule(), source.rng.choice(["ok", "partial"])
        if dated := schedule_week(attrs, now=_NOW, source_state=state, season=True):
            sent["classes"] += 1
            _week(dated, "schedule")
        if glance := schedule_glance(attrs, now=_NOW, source_state=state):
            sent["glance"] += 1
            _glance(glance)
        if cycle := schedule_cycle(attrs, source_state=state):
            sent["cycle"] += 1
            _cycle(cycle)
        parts = {"schoolDays": dated, "scheduleGlance": glance, "scheduleCycle": cycle}
        row: dict[str, Any] = {"label": "Schedule", "group": "schedule", "kind": "sensor", "state": None, **{name: part for name, part in parts.items() if part}}
        add_school_cards({"plan": row}, now=_NOW)
        if "scheduleSheet" in row:
            sent["sheet"] += 1
            _sheet(row["scheduleSheet"], row)
    assert all(sent[part] > 30 for part in ("week", "menus", "classes", "glance", "cycle", "sheet")), sent
