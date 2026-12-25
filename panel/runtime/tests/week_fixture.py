"""Synthetic Home records and calendar replies for the connected browser checks."""

from datetime import date, datetime, timedelta
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/New_York")
PHOTO_FRAME = "sensor.wall_display_photo_frame_status"


def notice_attributes():
    return {
        "active_index": 0,
        "paused": False,
        "notifications": [
            {"text": "Recycling day", "icon": "NeverShow"},
            {"text": "NeverShow", "hidden": True},
            {"text": "Pool reopening"}, {"text": "Delivery expected"},
        ],
    }


def countdown_titles():
    """Six countdowns, with titles and dates of one line and of several. The first one is active."""
    rows = [{"title": title, "subtitle": more, "countdown_text": "12D 4H", "target_datetime": target} for title, more, target in (
        ("Fair", "", "2031-05-02T00:00"),
        ("The whole family drives to the snowy mountains and stays there for the holidays", "", ""),
        ("Trip", "With everyone from next door", "2031-09-24T18:45"),
        ("Grandparents arrive on the late evening train", "", ""),
        ("Swim", "", ""),
        ("A picnic by the lake with everyone from the old street and all of their children", "", "2031-11-26T10:15"),
    )]
    return {"active_countdown": rows[0], "countdowns": rows}


def lunch_schools(today: date, *, long: bool = False):
    def menus(first, last=None):
        sides = [
            "Roasted vegetable sandwich with basil dressing",
            "Brown rice pilaf with toasted pumpkin seeds",
            "Warm potato wedges with garlic and rosemary",
            "Steamed broccoli with lemon and cracked pepper",
            "Whole grain dinner roll with whipped honey butter",
            "Cucumber and tomato salad with fresh parsley",
            "Mixed greens with carrots and creamy herb dressing",
            "Fresh orange slices and chilled pineapple chunks",
            # Longer than the smallest type can show, so each school's menu scrolls by itself.
            "Black bean and corn salsa with baked tortilla strips",
            "Creamy macaroni with cheddar and toasted breadcrumbs",
            "Roasted butternut squash with maple and cinnamon",
            "Chilled pasta salad with peppers and olive dressing",
            "Turkey and cheese roll with lettuce and tomato",
            "Hummus with cucumber sticks and warm flatbread",
            "Three bean chili with sour cream and green onion",
            "Oatmeal raisin square with a cold glass of milk",
        ]
        days = []
        for i in range(7):
            day = today + timedelta(days=i)
            names = [f"{first} {i}"]
            if last is not None:
                names += sides + [f"{last} {i}"]
            days.append({
                "year": day.year, "month": day.month, "day": day.day,
                "items": [{"role": "option", "name": name} for name in names],
            })
        return days

    west = menus("Soup", "Fruit bowl" if long else None)
    schools = [
        {"name": "West", "days": west}, {"name": "NeverShow", "days": west, "hidden": True},
        # Nobody selected this one: it has a tab in the sheet and no part on Home.
        {"name": "Unselected", "days": menus("Dumplings")},
    ]
    if long:
        schools.append({"name": "East", "days": menus("Salad", "Yogurt cup")})
    return schools


def schedule_attributes(today: date):
    dates = [(today + timedelta(days=i)).isoformat() for i in range(7)]
    days = {stamp: {
        "day": i % 6 + 1, "classes": [{"short": f"Lab {i}"}],
    } for i, stamp in enumerate(dates)}
    days[dates[0]]["classes"] = [
        {"short": "Science", "icon": "mdi:flask", "period": "6B1", "start": "08:15", "end": "09:05"},
        {"short": "Lunch", "icon": "mdi:food", "hidden": "true", "teacher": "Lunch, SB"},
    ]
    days[dates[0]]["note"] = "Early release"
    for n, token in enumerate(("earth", "run", "music", "laptop", "cog", "trumpet", "library", "violin")):
        days[dates[0]]["classes"].append({
            "short": "Science" if n == 7 else f"Lab {n + 2}", "period": f"6B{n + 2}", "icon": f"mdi:{token}",
        })
    days[dates[1]]["classes"] = [
        {"short": "Art", "icon": "mdi:palette"},
        {"short": "NeverShowCalendarClass", "icon": "mdi:run", "hide_on_calendars": "1"},
        {"short": "NeverShowPrivateClass", "icon": "mdi:earth", "private": True},
    ]
    return {
        "today": {"date": dates[0], "day": 1}, "next": {"date": dates[1], "day": 2},
        "days": days, "school": "Sample West", "cycle_length": 6, "last_updated": f"{dates[0]}T05:00:03",
        "sources": {"day_cycle": {"status": "ok"}, "powerschool": {"status": "error", "error": "NeverShow"}},
        "cycle": {
            "1": [
                {"short": "Science", "period": "6B1", "icon": "mdi:flask", "teacher": "Alder, Mx", "room": "7",
                 "course": "Science of made-up things"},
                {"short": "Advisory", "icon": "mdi:account-group", "period": "ADV", "hidden": True},
                {"short": "NeverShowCycleMath", "icon": "mdi:calculator-variant", "period": "6B2", "private": True},
                {"short": "History", "period": "6B3", "icon": "mdi:earth"},
            ],
            "2": [
                {"short": "Art", "period": "6B1", "icon": "mdi:palette"},
                {"short": "Music", "period": "6B2", "icon": "mdi:music"},
                {"short": "Lunch", "period": "6B3", "icon": "mdi:food", "hidden": True},
            ],
            "6": [{"short": "Science", "period": "6B1", "icon": "mdi:flask"}],
        },
    }


def install_week(views, records):
    today = datetime.now(ZONE).date()
    home = views["home"]
    replaced = {"lunch", "schedule", "calendar", "health", "weather", "notifications", "timers", "countdown",
                "garage", "locks", "climate", "movies", "music", "photos"}
    home[:] = [item for item in home if item["group"] not in replaced]

    def add(key, entity, group, state, attrs, fields=(), *, label=None):
        records[entity] = {"s": state, "a": attrs}
        home.append({
            "entity": entity, "id": key, "label": label or key.title(), "group": group, "attributes": list(fields),
        })

    add("outside", "weather.test_outside", "weather", "cloudy", {"temperature": 53}, ("temperature",))
    add("speaker", "media_player.test_speaker", "music", "playing", {
        "media_title": "Paper Sails", "media_artist": "Test Artist", "volume_level": 0.25,
    }, ("media_title", "media_artist", "volume_level"))
    room_player = "media_player.test_room"
    records[room_player] = {"s": "playing", "a": {"media_title": "The Tide", "volume_level": 1}}
    views["rooms/kitchen-dining"].append({
        "entity": room_player, "id": "room_player", "label": "Kitchen speaker", "group": "media",
        "attributes": ["media_title", "volume_level"],
    })
    # Mix single-line and wrapping names. checkRoomLines scrolls this room at every size up to 1920x1080, where
    # 16 rows of four tiles fit, so it needs more than 64 devices with the others.
    for index in range(64):
        entity = f"scene.test_window_{index}"
        records[entity] = {"s": "2026-02-14T20:30:00Z" if index % 3 else "unknown", "a": {}}
        label = "Lower west-facing shades" if index % 2 else "Open"
        views["rooms/kitchen-dining"].append({
            "entity": entity, "id": f"window_{index:02d}", "label": f"{label} {index}", "group": "scenes", "attributes": [],
        })
    add("catalog", "sensor.media_dashboard_status", "movies", "ok", {
        "categories": {
            "in_theaters": [{"title": "Paper Birds", "year": 2026, "runtime_min": 94, "poster": "NeverShow"}],
            "plex_movies": [{"title": "Blue Friday"}, {"title": "NeverShow", "hidden": True}],
            "plex_shows": [{"title": "A small world"}],
            "coming_soon": [{"title": "The Jetty"}, {"title": "NeverShow", "private": True}],
        },
        "hidden_eligible": {"in_theaters": [{"title": "NeverShow"}]},
    })
    add("frame", PHOTO_FRAME, "photos", "playing", {
        "displaying_filter_name": "Sea & Sky",
        "image_url": "/local/NeverShowPhoto.jpg",
        "cache_bust": 42,
        "current_gen": "NeverShowGeneration",
    })
    add("fetcher", "sensor.immich_fetcher_status", "photos", "idle", {
        "last_fetch": "2026-11-03T17:15:20+00:00", "last_fetch_count": 12,
        "next_fetch": "2026-11-05T17:15:20+00:00", "last_fetch_filter": "NeverShowFetchedAlbum",
    })
    add("bulletin", "sensor.test_notices", "notifications", "3", notice_attributes())
    add("left", "cover.test_left", "garage", "opening", {"current_position": 42}, ("current_position",),
        label="Main Workshop Garage Door")
    records["cover.test_left"]["lc"] = 1735835400.25
    add("right", "cover.test_right", "garage", "closed", {}, label="Passenger Side Garage Door")
    add("ambiguous", "cover.test_other", "garage", "Closed", {}, label="Side Entrance Garage Door")
    for n, state in enumerate(("locked", "unlocked", "jammed", "unavailable", "unknown"), 1):
        add(f"lock_{n}", f"lock.test_lock_{n}", "locks", state, {})
    # The auto range comes first so the compact Home card lists it above the single-target zone.
    add("dual", "climate.test_range", "climate", "heat_cool", {
        "current_temperature": 68.5, "target_temp_low": 62.5, "target_temp_high": 78.5,
    }, ("current_temperature", "target_temp_low", "target_temp_high"))
    for n, state in enumerate(("heat", "off"), 1):
        add(f"zone_{n}", f"climate.test_zone_{n}", "climate", state, {
            "temperature": 70, "current_temperature": 65 + n,
            "current_humidity": 38, "hvac_action": "heating" if n == 1 else "off",
        }, ("temperature", "current_temperature", "hvac_action", "current_humidity"))
    add("window", "binary_sensor.test_window", "climate", "off", {"device_class": "window"}, ("device_class",))
    trip = {"title": "Day trip", "countdown_text": "2D", "prompt": "NeverShow", "target_datetime": "2027-01-02T09:15"}
    add("next", "sensor.test_countdown", "countdown", "2D", {
        "active_countdown": trip,
        "countdowns": [
            {"title": "NeverShow", "countdown_text": "1D", "hidden": True},
            trip, {"title": "Birthday", "countdown_text": "NOW"},
            {"title": "NeverShow", "countdown_text": ""},
        ],
    })
    for n, name in enumerate(("Bread", "Pasta", "Tea"), 1):
        add(f"cook_{n}", f"timer.kitchen_timer_{n}", "timers", "idle", {"remaining": "0:05:00"}, ("remaining",))
        add(f"title_{n}", f"input_text.kitchen_timer_{n}_name", "timers", name, {})
        add(f"alarm_{n}", f"input_boolean.kitchen_timer_{n}_ringing", "timers", "off", {})

    add("season", "binary_sensor.test_season", "lunch", "on", {})
    add("selection", "input_text.test_selection", "lunch", '["West", "East"]', {})
    add("menu", "sensor.test_menu", "lunch", "error", {
        "schools": lunch_schools(today),
        "show_tomorrow_after": "14:00:00",
    })
    add("rotation", "sensor.test_classes", "schedule", "partial", schedule_attributes(today))
    add("checks", "sensor.health_check_status", "health", "warning", {
        "checkers": {
            "zigbee": {
                "status": "ok", "name": "NeverShow", "last_check": "2001-12-21T14:32:54",
                "checks_summary": {"total": 3, "ok": 3, "non_ok": 0},
                "checks": [
                    {"name": "Web UI", "status": "ok", "detail": "200 OK"},
                    {"name": "Integration Status", "status": "ok", "detail": "https://NeverShow.example/config token=NeverShow"},
                    {"name": "Coordinator Ping", "status": "ok", "detail": "12ms",
                     "last_changed": "2001-12-20T11:10:09"},
                ],
            },
            "mqtt_broker": {
                "status": "degraded", "last_check": "2001-12-21T14:33:00",
                "checks": [
                    {"name": "Broker Connectivity", "status": "critical", "detail": "timeout"},
                    {"name": "Made-up side door", "status": "warning", "detail": "timeout (partial failure)"},
                    {"name": "Retained topics", "status": "warning", "detail": "At 192.0.2.7 " + "a reading that goes on, " * 12},
                ],
                "alert_history": [
                    {"timestamp": "2001-12-21T14:30:00", "check": "Broker Connectivity", "from_status": "ok",
                     "to_status": "critical", "previous_state_duration_s": 3600},
                    {"timestamp": "2001-12-21T14:31:00", "is_note_event": True, "check": "agent",
                     "detail": "Restarted the made-up broker, see https://NeverShow.example/42"},
                    *({"timestamp": f"2001-12-20T{hour:02}:00:00", "check": "Broker Connectivity", "from_status": "critical",
                       "to_status": "ok"} for hour in range(23)),
                ],
            },
            "ups": {"status": "ok", "checks": [], "checks_summary": {"total": 24, "ok": 24, "non_ok": 0}},
            "printer": {
                "status": "warning", "supports_repair": True,
                "repair_state": {
                    "status": "failed", "detail": "Did not recover after 300s (attempt 2; retry at 14:55)",
                    "last_repair_attempt": "2001-12-21T14:20:00", "auto_repair_enabled": True, "auto_repair_delay_min": 5,
                    "auto_repair_delay_bounds": {"min": 1, "max": 60, "step": 1}, "auto_repair_deadline": None,
                    "device_repairs": {"NeverShow": {"status": "failed", "detail": "NeverShow"}},
                },
            },
            "voice": {"status": "not_reported"},
        },
    })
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
        event("School orchestra rehearsal in the main hall", 2),
        event("Third", 2),
        {"summary": "Late evening", "start": {"dateTime": late.astimezone(ZoneInfo("UTC")).isoformat()},
         "end": {"dateTime": (late + timedelta(hours=1)).isoformat()}},
        {"summary": "Night walk", "start": {"dateTime": (late + timedelta(hours=1)).isoformat()},
         "end": {"dateTime": (late + timedelta(hours=2)).isoformat()}},
    ]

def sun_record():
    """Always day, so the browser checks see the same icons at any hour."""
    now = datetime.now(ZONE)
    return {"s": "above_horizon", "a": {
        "next_setting": (now + timedelta(days=2)).isoformat(), "next_rising": (now + timedelta(days=3)).isoformat(),
        "azimuth": "NeverShow",
    }}


def forecast_event(kind="daily"):
    if kind == "hourly":
        # Like met.no: the first hour is the one after the answer.
        hour = datetime.now(ZONE).replace(minute=0, second=0, microsecond=0)
        return {"type": "hourly", "forecast": [
            {"datetime": (hour + timedelta(hours=n)).isoformat(), "condition": "snowy", "temperature": 50 + n % 9,
             "precipitation": 0.1, "wind": "NeverShow"}
            for n in range(1, 49)
        ]}
    first = datetime.now(ZONE).date()
    return {"type": "daily", "forecast": [
        {"datetime": first.isoformat(), "condition": "fog"} if n == 0 else
        {"datetime": (first + timedelta(days=n)).isoformat(), "condition": "snowy",
         "temperature": 60 + n, "templow": 42, "precipitation_probability": 43, "wind": "NeverShow"}
        for n in range(7)
    ]}
