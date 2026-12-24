"""Synthetic controls for browser_server; imported only by PANEL_TEST_CONTROLS=1.

No production boundary is replaced: the fixture is Home Assistant's loopback
WebSocket peer. Service acknowledgements and authoritative events are separate.
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from datetime import UTC, datetime

from panel_gateway.photo_form import PHOTO_FORM
from panel_gateway.room_power import item_key

ROOM = "rooms/kitchen-dining"
OTHER_ROOM = "rooms/living-room"
LAMP = "light.downstairs_kitchen_lights"
OTHER_LAMP = "light.fixture_other_lamp"
UNGRANTED_LAMP = "light.downstairs_dining_room_table_light"
SHADE = "cover.kitchen_shade"
THERMOSTAT = "climate.fixture_thermostat"
LOCK = "lock.fixture_entry"
GARAGE = "cover.fixture_garage"
GARAGE_ROOM = "rooms/driveway-garage"
FAN_ROOM = "rooms/shed"
FAN = "fan.fixture_room_fan"
MEDIA = "media_player.kitchen"
# With the Home card actions there is a second speaker that the kitchen's can play together with.
STUDY = "media_player.study"
STUDY_ROOM = "rooms/study-foyer"
SPEAKERS = frozenset({MEDIA, STUDY})
TIMERS = frozenset(name for n in (1, 2, 3) for name in (f"timer.kitchen_timer_{n}", f"input_boolean.kitchen_timer_{n}_ringing"))
# A room as `PANEL_ROOM_DETAILS` serves it: a shade that is up and tilts, and a TV on a sound bar.
DETAIL_ROOM = "rooms/primary"
TILTING = "cover.1_5"
TV = "media_player.primary_bedroom_lg_tv"
WALL = "10.254.123.10"
CHIME_TRACKER = "device_tracker.test_display"
SPECTATOR = "10.254.123.12"
CONTEXT_LIFE = 5.0  # HA forgets a call's context after this, however long the device still moves
AGENTS = {b"panel-controls-wall": WALL.encode(), b"panel-controls-spectator": SPECTATOR.encode()}


class ControlsFixture:
    def __init__(self, views: dict, records: dict, card_actions: bool = False) -> None:
        self.records = records
        self.card_actions = card_actions
        self.calls: list[dict] = []
        self.pending: list[dict] = []
        self.refuse = False
        self.called: dict[str, tuple[str, float]] = {}  # per device its last call: HA's context, and when
        self.own = 0
        self.observed = asyncio.Event()
        for room, entities in ((ROOM, (LAMP, UNGRANTED_LAMP)), (OTHER_ROOM, (OTHER_LAMP,))):
            views[room] = [
                {"id": item_key(room, entity), "entity": entity, "label": label,
                 "group": "lights", "attributes": ["brightness"]}
                for entity, label in zip(entities, ("Reading lamp", "Unapproved lamp"), strict=False)
            ]
            for entity in entities:
                records[entity] = {"s": "off", "a": {"brightness": 128}}
        for entity, label, group, state, attrs in (
            (SHADE, "Kitchen shade", "covers", "closed", {"current_position": 0, "device_class": "shade"}),
            (THERMOSTAT, "Thermostat", "climate", "heat", {"temperature": 70, "current_temperature": 68}),
            (MEDIA, "Kitchen speaker", "media", "paused", {"volume_level": 0.25, "media_title": "Synthetic song"}),
        ):
            views[ROOM].append({"id": item_key(ROOM, entity), "entity": entity,
                                "label": label, "group": group, "attributes": list(attrs)})
            records[entity] = {"s": state, "a": attrs}
        views[FAN_ROOM].append({"id": item_key(FAN_ROOM, FAN), "entity": FAN,
                                "label": "Room fan", "group": "fans", "attributes": ["percentage", "percentage_step"]})
        records[FAN] = {"s": "on", "a": {"percentage": 16, "percentage_step": 16.6667}}
        for entity, label, group, state, attrs, bound in (
            (TILTING, "Bed shade", "covers", "open", {
                "current_position": 100, "device_class": "shade", "supported_features": 255, "current_tilt_position": 0,
            }, ("current_position", "device_class")),
            (TV, "Fixture TV", "media", "on", {
                "volume_level": 0.25, "supported_features": 24377, "is_volume_muted": False,
            }, ("volume_level",)),
        ):
            views[DETAIL_ROOM].append({"id": item_key(DETAIL_ROOM, entity), "entity": entity,
                                       "label": label, "group": group, "attributes": list(bound)})
            records[entity] = {"s": state, "a": attrs}
        if card_actions:
            attrs = {"volume_level": 0.4, "supported_features": 1 << 19 | 1 | 4, "group_members": []}
            views[STUDY_ROOM].append({"id": item_key(STUDY_ROOM, STUDY), "entity": STUDY, "label": "Study speaker",
                                      "group": "media", "attributes": ["volume_level"]})
            records[STUDY] = {"s": "idle", "a": attrs}
        home = views["home"]
        home[:] = [row for row in home if row["group"] not in {"locks", "garage"}]
        # The music sheet binds its opening player to the compiled Home key.
        for row in home:
            if row["group"] == "music":
                row["id"] = item_key("home", row["entity"])
        for entity, label, group, state, attrs in (
            (LOCK, "Entry lock", "locks", "locked", {}),
            (GARAGE, "Garage door", "garage", "closed", {"current_position": 0, "device_class": "garage"}),
        ):
            home.append({"id": item_key("home", entity), "entity": entity,
                         "label": label, "group": group, "attributes": list(attrs)})
            records[entity] = {"s": state, "a": attrs}
        # The same door again in its room, as in the house.
        views[GARAGE_ROOM].append({"id": item_key(GARAGE_ROOM, GARAGE), "entity": GARAGE, "label": "Garage door",
                                   "group": "covers", "attributes": ["current_position", "device_class"]})

    @property
    def config(self) -> dict:
        grant = {"view": ROOM, "key": item_key(ROOM, LAMP), "entity": LAMP}
        return {"enabled": True, "display_addresses": [WALL],
                "power_grants": [grant], "level_grants": [grant, {"view": FAN_ROOM, "key": item_key(FAN_ROOM, FAN), "entity": FAN}],
                "device_grants": [
                    {"view": ROOM, "key": item_key(ROOM, SHADE), "entity": SHADE,
                     "actions": ["shade_open", "shade_close", "shade_stop"]},
                    {"view": ROOM, "key": item_key(ROOM, THERMOSTAT), "entity": THERMOSTAT,
                     "actions": ["temperature"]},
                    {"view": ROOM, "key": item_key(ROOM, MEDIA), "entity": MEDIA,
                     "actions": ["play", "pause", "volume"]},
                    {"view": DETAIL_ROOM, "key": item_key(DETAIL_ROOM, TILTING), "entity": TILTING,
                     "actions": ["shade_open", "shade_close", "shade_stop"]},
                    {"view": DETAIL_ROOM, "key": item_key(DETAIL_ROOM, TV), "entity": TV,
                     "actions": ["play", "pause", "volume"]},
                    *([{"view": STUDY_ROOM, "key": item_key(STUDY_ROOM, STUDY), "entity": STUDY,
                        "actions": ["play", "pause", "volume"]}] if self.card_actions else []),
                ],
                "entry_grants": [{"view": view, "key": item_key(view, entity), "entity": entity}
                                 for view, entity in (("home", LOCK), ("home", GARAGE), (GARAGE_ROOM, GARAGE))]}

    @property
    def description(self) -> dict:
        return {"room": ROOM, "otherRoom": OTHER_ROOM, "entity": LAMP,
                "key": item_key(ROOM, LAMP), "otherKey": item_key(OTHER_ROOM, OTHER_LAMP),
                "ungrantedKey": item_key(ROOM, UNGRANTED_LAMP),
                "wallAgent": "panel-controls-wall", "spectatorAgent": "panel-controls-spectator",
                # The scenes answer for Photo settings themselves, with the gateway's own form.
                "photoForm": PHOTO_FORM,
                "shade": {"key": item_key(ROOM, SHADE), "entity": SHADE},
                "thermostat": {"key": item_key(ROOM, THERMOSTAT), "entity": THERMOSTAT},
                "fan": {"view": FAN_ROOM, "key": item_key(FAN_ROOM, FAN), "entity": FAN},
                "media": {"key": item_key(ROOM, MEDIA), "entity": MEDIA},
                "detailed": {"view": DETAIL_ROOM, "shade": item_key(DETAIL_ROOM, TILTING), "shadeEntity": TILTING,
                             "tv": item_key(DETAIL_ROOM, TV), "tvEntity": TV},
                "garage": {"entity": GARAGE, "key": item_key("home", GARAGE),
                           "room": GARAGE_ROOM, "roomKey": item_key(GARAGE_ROOM, GARAGE)},
                "entries": [{"key": item_key("home", entity), "entity": entity, "group": group,
                             "action": action, "domain": domain, "service": service, "state": state}
                            for entity, group, action, domain, service, state in (
                                (LOCK, "locks", "unlock", "lock", "unlock", "unlocked"),
                                (GARAGE, "garage", "open_door", "cover", "open_cover", "open"),
                            )]}

    def stats(self) -> dict:
        return {"controlCalls": self.calls, "controlPending": len(self.pending),
                "controlState": self.records[LAMP]["s"],
                "controlBrightness": self.records[LAMP]["a"]["brightness"],
                "controlReadings": {entity: self.records[entity] for entity in (LAMP, SHADE, THERMOSTAT, LOCK, GARAGE, FAN, MEDIA, TILTING, TV)}}

    def context(self, entity: str) -> str:
        """What HA gives a report: the context of the device's last call, and after 5 s one of its own."""
        context, at = self.called.get(entity, ("", -math.inf))
        if time.monotonic() - at <= CONTEXT_LIFE:
            return context
        self.own += 1
        return f"synthetic-own-{self.own}"

    def match_scope(self, ids: object, views: dict) -> list[str]:
        """Accept whole-view unions when two production clients show different views."""
        if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids):
            return []
        requested = set(ids)
        matching = [view for view, rows in views.items() if {row["entity"] for row in rows} <= requested]
        union = {row["entity"] for view in matching for row in views[view]}
        # With the Home card actions the gateway reads the other speakers beside a speaker's room, and the timers beside each.
        beside = SPEAKERS | TIMERS if self.card_actions else frozenset()
        return ["+".join(matching)] if matching and len(ids) == len(requested) and requested - union <= beside else []

    async def acknowledge(self, ws, msg: dict) -> None:
        assert msg["type"] == "call_service"
        entity = msg["target"].get("entity_id")
        assert msg["target"] == {"entity_id": entity}
        allowed = {
            LAMP: ("light", {"turn_on", "turn_off"}),
            SHADE: ("cover", {"open_cover", "close_cover", "stop_cover"}),
            THERMOSTAT: ("climate", {"set_temperature"}),
            LOCK: ("lock", {"lock", "unlock"}),
            GARAGE: ("cover", {"open_cover", "close_cover", "stop_cover"}),
            FAN: ("fan", {"turn_off", "set_percentage"}),
            MEDIA: ("media_player", {"media_play", "media_pause", "volume_set", "media_seek", "join", "select_source"}),
            STUDY: ("media_player", {"unjoin"}),
            TILTING: ("cover", {"open_cover_tilt", "close_cover_tilt"}),
            TV: ("media_player", {"turn_off", "volume_mute", "volume_up"}),
        }
        assert entity in allowed
        domain, services = allowed[entity]
        assert msg["domain"] == domain and msg["service"] in services
        assert set(msg) <= {"type", "id", "domain", "service", "target", "service_data"}
        if "service_data" in msg:
            data = msg["service_data"]
            if entity == LAMP:
                assert msg["service"] == "turn_on" and set(data) == {"brightness"}
                assert type(data["brightness"]) is int and 1 <= data["brightness"] <= 255
            elif entity == THERMOSTAT:
                assert set(data) == {"temperature"}
                assert type(data["temperature"]) in (float, int) and 60 <= data["temperature"] <= 80
            elif entity == FAN:
                assert msg["service"] == "set_percentage" and set(data) == {"percentage"}
                assert type(data["percentage"]) is int and 1 <= data["percentage"] <= 100
            elif msg["service"] == "media_seek":
                assert set(data) == {"seek_position"} and type(data["seek_position"]) is int and data["seek_position"] >= 0
            elif msg["service"] == "join":
                assert data == {"group_members": [STUDY]}
            elif msg["service"] == "select_source":
                assert set(data) == {"source"} and data["source"] in self.records[MEDIA]["a"]["source_list"]
            elif msg["service"] == "unjoin":
                assert data == {}
            elif entity == MEDIA:
                assert msg["service"] == "volume_set" and set(data) == {"volume_level"}
                assert type(data["volume_level"]) in (int, float) and 0 <= data["volume_level"] <= 1
            elif entity == TV:
                assert msg["service"] == "volume_mute" and data == {"is_volume_muted": True}
            else:
                raise AssertionError("unexpected service data")
        elif msg["service"] in ("set_temperature", "set_percentage", "volume_set", "volume_mute", "media_seek", "join", "select_source"):
            raise AssertionError("service requires exact data")
        context = f"synthetic-controls-{len(self.calls) + 1}"
        self.calls.append(dict(msg))
        self.called[entity] = context, time.monotonic()
        if self.refuse:
            self.refuse = False
            await ws.send(json.dumps({"type": "result", "id": msg["id"], "success": False,
                                      "error": {"code": "home_assistant_error", "message": "synthetic"}}))
        else:
            if entity == GARAGE and msg["service"] != "stop_cover":
                self.pending.clear()  # A door that is sent back gives no answer to the first way.
            self.pending.append({"call": dict(msg)})
            await ws.send(json.dumps({"type": "result", "id": msg["id"], "success": True,
                                      "result": {"context": {"id": context}}}))
        self.observed.set()

    async def command(self, args: list[str], active: dict) -> dict:
        assert args and args[0] in ("stats", "wait", "confirm", "door", "lock", "speaker", "refuse", "settled", "forget")
        if args[0] == "forget":
            self.called.clear()  # as if every call were more than 5 s ago
        if args[0] == "refuse":
            self.refuse = True  # the next call fails
        if args[0] == "settled":
            # The lock was already there, so HA has nothing to report after its yes.
            assert self.pending.pop()["call"]["service"] == self.records[LOCK]["s"].removesuffix("ed")
        if args[0] == "speaker":
            # As a speaker reports: `speaker kitchen playing {"media_position": 61}`, with the position's own time.
            entity = {"kitchen": MEDIA, "study": STUDY}[args[1]]
            await self.report(active, entity, args[2], json.loads(" ".join(args[3:]) or "{}"))
        if args[0] in ("door", "lock"):
            # They report on their own: `door opening 35`, `lock unlocked`. HA sends only what changed.
            entity = GARAGE if args[0] == "door" else LOCK
            record = self.records[entity]
            seen = {"s": args[1], "a": {"current_position": int(args[2])} if entity == GARAGE else {}}
            if args[1] in ("open", "closed") and record["s"] in ("opening", "closing") and len(self.pending) == 1 and (
                self.pending[0]["call"]["service"] in ("open_cover", "close_cover")
            ):
                self.pending.pop()  # The door gets there by itself. That answers its command.
            change: dict = {"c": self.context(entity)}
            if record["s"] != seen["s"]:
                change["s"] = record["s"] = seen["s"]
            if not seen["a"].items() <= record["a"].items():
                change["a"] = seen["a"]
                record["a"].update(seen["a"])
            if len(change) > 1:
                await self.deliver(active, entity, change)
        if args[0] == "wait":
            expected = int(args[1])
            async with asyncio.timeout(5):
                while len(self.calls) < expected:
                    self.observed.clear()
                    await self.observed.wait()
        if args[0] == "confirm":
            if len(self.pending) == 2 and self.pending[1]["call"]["service"] == "stop_cover":
                # The motion it ends gets no answer of its own.
                assert self.pending.pop(0)["call"]["target"] == self.pending[0]["call"]["target"]
            assert len(self.pending) == 1
            pending = self.pending.pop(0)
            call = pending["call"]
            entity = call["target"]["entity_id"]
            record = self.records[entity]
            if call["service"] in ("media_seek", "join", "unjoin"):
                if call["service"] == "media_seek":
                    await self.report(active, entity, record["s"], {"media_position": call["service_data"]["seek_position"]})
                for speaker in SPEAKERS if call["service"] != "media_seek" else ():
                    together = [MEDIA, STUDY] if call["service"] == "join" else []
                    await self.report(active, speaker, self.records[speaker]["s"], {"group_members": together})
                return self.stats()
            record["s"] = {
                "turn_on": "on", "turn_off": "off", "open_cover": "open", "close_cover": "closed",
                "stop_cover": "open", "set_temperature": "heat", "lock": "locked", "unlock": "unlocked",
                "set_percentage": "on", "media_play": "playing", "media_pause": "paused",
            }.get(call["service"], record["s"])
            if len(args) > 1:
                # `confirm closed`: the door got there before its Stop did.
                assert call["service"] == "stop_cover" and args[1] in ("open", "closed")
                record["s"] = args[1]
                record["a"]["current_position"] = 100 if args[1] == "open" else 0
            record["a"].update(call.get("service_data", {}))
            if entity in (SHADE, GARAGE) and call["service"] != "stop_cover":
                record["a"]["current_position"] = 100 if record["s"] == "open" else 0
            if entity == TILTING:
                record["s"] = "closed"  # it came down to tilt
                record["a"].update(current_position=0, current_tilt_position=98 if call["service"] == "open_cover_tilt" else 0)
            change = {"s": record["s"], "a": dict(record["a"]), "c": self.context(entity)}
            assert await self.deliver(active, entity, change) > 0
        return self.stats()

    async def report(self, active: dict, entity: str, state: str, attributes: dict) -> None:
        if "media_position" in attributes:
            attributes["media_position_updated_at"] = datetime.now(UTC).isoformat()
        record = self.records[entity]
        record["s"] = state
        record["a"].update(attributes)
        await self.deliver(active, entity, {"s": state, "a": attributes, "c": self.context(entity)})

    @staticmethod
    async def deliver(active: dict, entity: str, change: dict) -> int:
        delivered = 0
        for (ws, mid), ids in list(active.items()):
            if entity in ids:
                await ws.send(json.dumps({"type": "event", "id": mid,
                                          "event": {"c": {entity: {"+": change}}}}))
                delivered += 1
        return delivered
