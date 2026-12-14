"""Synthetic Home records and calendar replies for the connected browser checks."""

from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/New_York")


def install_week(views, records):
    today = datetime.now(ZONE).date()
    home = views["home"]
    home[:] = [item for item in home if item["group"] not in {"lunch", "schedule", "calendar", "health"}]

    def add(key, entity, group, state, attrs, fields=()):
        records[entity] = {"s": state, "a": attrs}
        home.append({
            "entity": entity, "id": key, "label": key.title(), "group": group, "attributes": list(fields),
        })

    dates = [today + timedelta(days=i) for i in range(7)]
    menus = [
        {"year": d.year, "month": d.month, "day": d.day,
         "items": [{"role": "option", "name": f"Soup {i}"}]}
        for i, d in enumerate(dates)
    ]
    add("season", "binary_sensor.test_season", "lunch", "on", {})
    add("selection", "input_text.test_selection", "lunch", '["West"]', {})
    add("menu", "sensor.test_menu", "lunch", "error", {
        "schools": [{"name": "West", "days": menus}, {"name": "NeverShow", "days": menus}],
        "show_tomorrow_after": "14:00:00",
    })
    add("rotation", "sensor.test_classes", "schedule", "partial", {
        "today": {"date": today.isoformat(), "day": 1}, "next": {"date": dates[1].isoformat(), "day": 2},
        "days": {d.isoformat(): {
            "day": i + 1, "classes": [{"short": f"Lab {i}"}, {"short": "NeverShow", "hidden": "true"}],
        } for i, d in enumerate(dates)},
    })
    add("checks", "sensor.test_status", "health", "ok", {})
    add("pulse", "input_datetime.test_beat", "health", "2001-12-21 14:33:22", {})
    add("family", "calendar.test_family", "calendar", "off", {}, ("message", "start_time", "end_time"))


def calendar_events(path):
    url = urlsplit(path)
    assert url.path == "/api/calendars/calendar.test_family"
    query = parse_qs(url.query)
    first = datetime.fromisoformat(query["start"][0]).astimezone(ZONE).date()
    assert datetime.fromisoformat(query["end"][0]).astimezone(ZONE).date() == first + timedelta(days=7)

    def event(name, offset, length=1):
        return {
            "summary": name, "description": "NeverShow", "location": "NeverShow",
            "start": {"date": (first + timedelta(days=offset)).isoformat()},
            "end": {"date": (first + timedelta(days=offset + length)).isoformat()},
        }

    late = datetime.combine(first + timedelta(days=2), datetime.min.time(), ZONE).replace(hour=20, minute=30)
    return [
        event("Later in week", 4, 2),
        event("Early", 1),
        event("Second", 2),
        event("Third", 2),
        {"summary": "Late evening", "start": {"dateTime": late.astimezone(ZoneInfo("UTC")).isoformat()},
         "end": {"dateTime": (late + timedelta(hours=1)).isoformat()}},
    ]
