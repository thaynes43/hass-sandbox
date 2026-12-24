"""Live camera video routes (OP1335, OP1353): admission, revocation, bounds, teardown.

Synthetic only: a fake authorizer for isolated failures, real gateway grants for
the mosaic, queue-driven fake readers and in-process ASGI calls.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Iterator, MutableMapping
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import FastAPI

from panel_gateway import camera_http
from panel_gateway import camera_video_http as cvh
from panel_gateway.camera_views import CameraViews
from panel_gateway.gateway import Gateway, Session
from tests import test_camera_http as camera_rig
from tests.harness import ORIGIN, async_test
from tests.test_camera_stills import BACK, FRONT, binding

ENTITY = "camera.synthetic_front"
SECRET = "synthetic-secret-token"
LINE = b"avc1.64001F,mp4a.40.2\n"
INIT = (24).to_bytes(4, "big") + b"ftypiso6" + bytes(12) + (16).to_bytes(4, "big") + b"moov" + bytes(8)
SEG1 = (16).to_bytes(4, "big") + b"moof" + bytes(8) + (12).to_bytes(4, "big") + b"mdat" + b"seg1"
SEG2 = (12).to_bytes(4, "big") + b"moof" + bytes(4) + (12).to_bytes(4, "big") + b"mdat" + b"seg2"
END = object()
Headers = list[tuple[str, str]]


class Refused(Exception):
    def __init__(self, status: object) -> None:
        super().__init__(status)
        self.status = status


class Grant:
    def __init__(self) -> None:
        self.entity_id = ENTITY
        self.ok = True
        self.checks = 0
        self.kept = 0

    def valid(self) -> bool:
        self.checks += 1
        return self.ok

    def keep(self) -> None:
        self.kept += 1


class Auth:
    def __init__(self) -> None:
        self.grant: Any = Grant()
        self.refuse: object = None
        self.crash = False
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, request: Any, gateway: Any, views: Any, key: str) -> Any:
        self.calls.append((key, request.headers.get("x-panel-epoch")))
        if self.crash:
            raise RuntimeError(f"boom {ENTITY} {SECRET}")
        if self.refuse is not None:
            raise Refused(self.refuse)
        return self.grant


class Reader:
    """Yields what the test puts on its queue: bytes, END, an exception, or anything else verbatim."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue[object] = asyncio.Queue()
        self.entities: list[str] = []
        self.closed = 0
        self.stubborn = False

    def feed(self, *items: object) -> None:
        for item in items:
            self.queue.put_nowait(item)

    def stream(self, entity: str) -> AsyncIterator[bytes]:
        self.entities.append(entity)
        return self._gen()

    async def _gen(self) -> AsyncIterator[bytes]:
        try:
            while True:
                try:
                    item = await self.queue.get()
                except asyncio.CancelledError:
                    if not self.stubborn:
                        raise
                    self.stubborn = False
                    await asyncio.sleep(3600)  # ignores the first cancel; the second ends it
                    raise
                if item is END:
                    return
                if isinstance(item, BaseException):
                    raise item
                yield item  # type: ignore[misc]
        finally:
            self.closed += 1


class Call:
    def __init__(self, app: FastAPI, headers: Headers, method: str = "GET", path: str = "/media/cameras/cam_front/live",
                 query: bytes = b"") -> None:
        self.sent: list[dict[str, Any]] = []
        self.gone = asyncio.Event()
        self.stall = asyncio.Event()
        self.stall.set()
        self._requested = False
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
            "scheme": "http", "path": path, "raw_path": path.encode(), "root_path": "",
            "query_string": query, "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
            "client": ("10.244.0.5", 50000), "server": ("panel.test", 80), "state": {},
        }
        self.task = asyncio.create_task(app(scope, self.receive, self.send))

    async def receive(self) -> MutableMapping[str, Any]:
        if not self._requested:
            self._requested = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await self.gone.wait()
        return {"type": "http.disconnect"}

    async def send(self, msg: MutableMapping[str, Any]) -> None:
        await self.stall.wait()
        self.sent.append(dict(msg))

    async def finish(self, timeout: float = 2.0) -> Call:
        async with asyncio.timeout(timeout):
            await self.task
        return self

    async def until_body(self, size: int, timeout: float = 2.0) -> None:
        async with asyncio.timeout(timeout):
            while len(self.body) < size:
                await asyncio.sleep(0.005)

    @property
    def status(self) -> int:
        return int(next(m for m in self.sent if m["type"] == "http.response.start")["status"])

    def header(self, name: str) -> list[str]:
        start = next(m for m in self.sent if m["type"] == "http.response.start")
        return [v.decode() for k, v in start["headers"] if k.decode().lower() == name]

    @property
    def body(self) -> bytes:
        return b"".join(m.get("body", b"") for m in self.sent if m["type"] == "http.response.body")

    @property
    def ended(self) -> bool:
        bodies = [m for m in self.sent if m["type"] == "http.response.body"]
        return bool(bodies) and not bodies[-1].get("more_body", False)


def headers(epoch: str = "7", **override: str | None) -> Headers:
    base: dict[str, str | None] = {"sec-fetch-site": "same-origin", "x-panel-epoch": epoch, "x-forwarded-for": "192.168.77.10"}
    base.update({k.replace("_", "-"): v for k, v in override.items()})
    return [(k, v) for k, v in base.items() if v is not None]


def gateway(lan: bool = True) -> Gateway:
    config = SimpleNamespace(lan_displays={"192.168.77.10": object()} if lan else {}, allowed_origins=frozenset({ORIGIN}))
    return cast(Gateway, SimpleNamespace(config=config))


def views_for(gw: Gateway) -> CameraViews:
    return cast(CameraViews, SimpleNamespace(_gw=gw))


@pytest.fixture
def auth(monkeypatch: pytest.MonkeyPatch) -> Iterator[Auth]:
    fake = Auth()
    monkeypatch.setattr(camera_http, "authorize_camera", fake, raising=False)
    monkeypatch.setattr(camera_http, "CameraRefused", Refused, raising=False)
    for name, value in (("REVOKE_POLL", 0.02), ("CLOSE_TIMEOUT", 0.5), ("FIRST_TIMEOUT", 1.0),
                        ("CHUNK_TIMEOUT", 1.0), ("SEND_TIMEOUT", 0.5)):
        monkeypatch.setattr(cvh, name, value)
    yield fake
    assert cvh._STREAMS.open == 0


def app_with(reader: Reader) -> FastAPI:
    app = FastAPI()
    gw = gateway()
    cvh.mount_camera_video(app, gw, views_for(gw), reader)
    return app


def refused(call: Call, status: int) -> None:
    assert call.status == status
    assert call.header("cache-control") == ["no-store"]
    assert call.header("x-content-type-options") == ["nosniff"]
    assert call.body == b"" and call.ended
    assert not call.header("content-type") and not call.header("location")


def no_leak(call: Call, caplog: pytest.LogCaptureFixture) -> None:
    for secret in (ENTITY.encode(), SECRET.encode(), b"camera.", b"ha.invalid"):
        assert secret not in call.body
    text = caplog.text
    assert ENTITY not in text and SECRET not in text and "ha.invalid" not in text


async def streaming(app: FastAPI, reader: Reader) -> Call:
    call = Call(app, headers())
    reader.feed(LINE + INIT[:5], INIT[5:])
    await call.until_body(len(LINE + INIT))
    return call


# --- happy path -------------------------------------------------------------------


@async_test
async def test_stream_relays_reader_output_unchanged_and_in_order(auth: Auth, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    reader = Reader()
    app = app_with(reader)
    reader.feed(LINE[:6], LINE[6:] + INIT[:3], INIT[3:], b"", bytearray(SEG1), memoryview(SEG2), END)
    call = await Call(app, headers()).finish()
    assert call.status == 200
    assert call.header("content-type") == ["application/octet-stream"]
    assert call.header("cache-control") == ["no-store"]
    assert call.header("x-content-type-options") == ["nosniff"]
    assert not call.header("content-length") and not call.header("location")
    assert call.body == LINE + INIT + SEG1 + SEG2 and call.ended
    assert reader.entities == [ENTITY] and reader.closed == 1
    assert auth.calls == [("cam_front", "7")]
    no_leak(call, caplog)


@async_test
async def test_old_seconds_at_the_start_are_named_before_the_picture(auth: Auth) -> None:
    for skip, header in ((7.32, ["7.3"]), (0.0, [])):
        reader = Reader()

        class Stream:
            def __init__(self, items: AsyncIterator[bytes]) -> None:
                self.items, self.aclose = items, items.aclose  # type: ignore[attr-defined]
                self.skip = 0.0

            def __aiter__(self) -> AsyncIterator[bytes]:
                return self

            async def __anext__(self, skip: float = skip) -> bytes:
                item = await anext(self.items)
                self.skip = skip if item == INIT else self.skip  # known only then
                return item

        class Source:
            def stream(self, entity: str, reader: Reader = reader) -> AsyncIterator[bytes]:
                return Stream(reader.stream(entity))

        app = app_with(Source())  # type: ignore[arg-type]
        reader.feed(LINE, INIT, SEG1, END)
        call = await Call(app, headers()).finish()
        assert (call.header("x-panel-skip"), call.body) == (header, LINE + INIT + SEG1) and reader.closed == 1


@async_test
async def test_async_authorizer_is_awaited(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    async def authorize(request: Any, gw: Any, views: Any, key: str) -> Any:
        return auth.grant

    monkeypatch.setattr(camera_http, "authorize_camera", authorize)
    reader = Reader()
    app = app_with(reader)
    reader.feed(LINE, INIT, END)
    call = await Call(app, headers()).finish()
    assert call.status == 200 and call.body == LINE + INIT


@async_test
async def test_segments_are_relayed_as_they_arrive_not_buffered(auth: Auth) -> None:
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    assert call.status == 200 and not call.ended
    reader.feed(SEG1)
    await call.until_body(len(LINE + INIT + SEG1))
    assert not call.ended and auth.grant.checks >= 3
    reader.feed(END)
    await call.finish()
    assert call.body == LINE + INIT + SEG1 and reader.closed == 1


# --- admission --------------------------------------------------------------------


@pytest.mark.parametrize(("status", "method", "hdrs", "path", "query"), [
    (405, "POST", headers(), None, b""),
    (405, "HEAD", headers(), None, b""),
    (405, "DELETE", headers(), None, b""),
    (400, "GET", headers(), None, b"entity=camera.x"),
    (403, "GET", headers(sec_fetch_site=None), None, b""),
    (403, "GET", headers(sec_fetch_site="same-site"), None, b""),
    (403, "GET", headers(sec_fetch_site="cross-site"), None, b""),
    (400, "GET", headers() + [("sec-fetch-site", "same-origin")], None, b""),
    (403, "GET", headers(origin="http://evil.test"), None, b""),
    (400, "GET", headers(content_length="5"), None, b""),
    (400, "GET", headers(transfer_encoding="chunked"), None, b""),
    (403, "GET", headers(x_panel_epoch=None), None, b""),
    (403, "GET", headers(epoch="0"), None, b""),
    (403, "GET", headers(epoch="07"), None, b""),
    (403, "GET", headers(epoch="+7"), None, b""),
    (403, "GET", headers(epoch="7, 8"), None, b""),
    (403, "GET", headers(epoch="1" * 17), None, b""),
    (400, "GET", headers() + [("x-panel-epoch", "7")], None, b""),
    (404, "GET", headers(), "/media/cameras/cam.front/live", b""),
    (404, "GET", headers(), "/media/cameras/" + "k" * 65 + "/live", b""),
])
@async_test
async def test_request_refusals_never_authorize_or_read(
    auth: Auth, status: int, method: str, hdrs: Headers, path: str | None, query: bytes,
) -> None:
    reader = Reader()
    app = app_with(reader)
    call = await Call(app, hdrs, method, path or "/media/cameras/cam_front/live", query).finish()
    refused(call, status)
    assert call.header("allow") == (["GET"] if status == 405 else [])
    assert auth.calls == [] and reader.entities == []


@async_test
async def test_same_origin_with_allowed_origin_is_accepted(auth: Auth) -> None:
    reader = Reader()
    app = app_with(reader)
    reader.feed(LINE, INIT, END)
    call = await Call(app, headers(origin=ORIGIN)).finish()
    assert call.status == 200


@pytest.mark.parametrize(("raised", "status"), [
    (403, 403), (404, 404), (429, 429), (503, 503), (200, 403), (302, 403), ("404", 403), (None, None),
])
@async_test
async def test_authorizer_refusal_status_is_relayed_without_detail(
    auth: Auth, raised: object, status: int | None, caplog: pytest.LogCaptureFixture,
) -> None:
    reader = Reader()
    app = app_with(reader)
    if raised is None:
        auth.crash, status = True, 500
    else:
        auth.refuse = raised
    call = await Call(app, headers()).finish()
    assert status is not None
    refused(call, status)
    assert reader.entities == []
    no_leak(call, caplog)


@pytest.mark.parametrize("grant", [
    SimpleNamespace(entity_id="", valid=lambda: True, keep=lambda: None),
    SimpleNamespace(entity_id=None, valid=lambda: True, keep=lambda: None),
    SimpleNamespace(entity_id=ENTITY, keep=lambda: None),
    SimpleNamespace(entity_id=ENTITY, valid=lambda: True),
    None,
])
@async_test
async def test_malformed_grant_fails_closed(auth: Auth, grant: object) -> None:
    reader = Reader()
    app = app_with(reader)
    auth.grant = grant
    refused(await Call(app, headers()).finish(), 500)
    assert reader.entities == []


@async_test
async def test_grant_already_revoked_never_opens_reader(auth: Auth) -> None:
    reader = Reader()
    app = app_with(reader)
    auth.grant.ok = False
    refused(await Call(app, headers()).finish(), 403)
    assert reader.entities == []


@async_test
async def test_grant_check_that_raises_is_a_revocation(auth: Auth) -> None:
    reader = Reader()
    app = app_with(reader)

    def broken() -> bool:
        raise RuntimeError(SECRET)

    auth.grant = SimpleNamespace(entity_id=ENTITY, valid=broken, keep=lambda: None)
    refused(await Call(app, headers()).finish(), 403)
    assert reader.entities == []


# --- streams side by side ---------------------------------------------------------


@async_test
async def test_streams_run_side_by_side_up_to_the_limit_over_every_mount(auth: Auth) -> None:
    readers = [Reader() for _ in range(cvh.MAX_STREAMS)]
    calls = [await streaming(app_with(reader), reader) for reader in readers]
    extra = Reader()
    app = app_with(extra)
    refused(await Call(app, headers()).finish(), 503)
    assert not extra.entities
    readers[1].feed(END)
    await calls.pop(1).finish()
    late = await streaming(app, extra)  # a stream that ended makes room, whichever it was
    refused(await Call(app_with(Reader()), headers()).finish(), 503)
    for call in (*calls, late):
        call.gone.set()
        await call.finish()


@async_test
async def test_only_what_the_display_took_keeps_its_demand(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "SEND_TIMEOUT", 0.05)
    reader = Reader()
    call = await streaming(app_with(reader), reader)
    assert auth.grant.kept == 1  # the prefix
    reader.feed(SEG1)
    await call.until_body(len(LINE + INIT + SEG1))
    await asyncio.sleep(0)
    assert auth.grant.kept == 2
    call.stall.clear()
    reader.feed(SEG2)
    await call.finish()
    assert auth.grant.kept == 2


# --- nine-camera wall with real LAN session, epoch and demand checks ----------------

# The binding puts front and back first. The client sorts keys, and the
# corresponding entity IDs deliberately follow neither alphabetical nor binding order.
WALL_KEYS = (*(f"cam_{i}" for i in range(7)), "cam_back", "cam_front")
WALL_ENTITIES = (*(f"camera.synthetic_{6-i}" for i in range(7)), BACK, FRONT)
WALL_HEADER = ",".join(WALL_KEYS)


class Wall:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.source = Reader()

    def stream(self, entities: tuple[str, ...]) -> AsyncIterator[bytes]:
        self.calls.append(entities)
        return self.source._gen()


@pytest.fixture
def wall(monkeypatch: pytest.MonkeyPatch) -> Wall:
    extra: list[dict[str, Any]] = [
        {"id": key, "entity": entity, "group": "cameras", "label": key, "attributes": []}
        for key, entity in zip(WALL_KEYS[:-2], WALL_ENTITIES[:-2], strict=True)
    ]
    monkeypatch.setattr(camera_rig, "binding", lambda: binding(extra))
    for entity in WALL_ENTITIES[:-2]:
        monkeypatch.setitem(camera_rig.STATES, entity, "idle")
    return Wall()


async def mount_wall(r: camera_rig.Rig, wall: Wall, selected: Reader | None = None) -> Session:
    cvh.mount_camera_video(r.app, r.gateway, r.views, selected or Reader(), wall=wall)
    _, session = await r.display(camera_rig.IP_A)
    assert (await camera_rig.post(r, {"epoch": session.epoch, "keys": WALL_KEYS})).status == 204
    return session


def wall_headers(session: Session) -> Headers:
    return headers(str(session.epoch), x_panel_keys=WALL_HEADER)


@async_test
async def test_mosaic_uses_only_home_entities_in_ascii_key_order(wall: Wall, caplog: pytest.LogCaptureFixture) -> None:
    async with camera_rig.rig() as r:
        session = await mount_wall(r, wall)
        wall.source.feed(LINE, INIT, SEG1, SEG2, END)
        call = await Call(r.app, wall_headers(session), path="/media/cameras/wall/mosaic").finish()
        assert call.status == 200 and call.body == LINE + INIT + SEG1 + SEG2 and call.ended
        assert call.header("content-type") == ["application/octet-stream"]
        assert call.header("cache-control") == ["no-store"]
        assert call.header("x-content-type-options") == ["nosniff"]
        assert wall.calls == [WALL_ENTITIES] and wall.source.closed == 1
        no_leak(call, caplog)


@async_test
async def test_mosaic_requires_opt_in_and_exactly_nine_policy_cameras() -> None:
    async with camera_rig.rig() as r:
        cvh.mount_camera_video(r.app, r.gateway, r.views, Reader())
        refused(await Call(r.app, headers(x_panel_keys=WALL_HEADER), path=cvh.WALL_PATH).finish(), 404)
    async with camera_rig.rig() as r:
        reader = Wall()
        cvh.mount_camera_video(r.app, r.gateway, r.views, Reader(), wall=reader)
        _, session = await r.display(camera_rig.IP_A)
        r.views.demand(session, session.epoch, WALL_KEYS[-2:])
        hdrs = headers(str(session.epoch), x_panel_keys="cam_back,cam_front")
        refused(await Call(r.app, hdrs, path=cvh.WALL_PATH).finish(), 403)
        assert not reader.calls


@async_test
async def test_mosaic_rejects_partial_duplicate_misordered_and_other_invalid_headers(wall: Wall) -> None:
    async with camera_rig.rig() as r:
        session = await mount_wall(r, wall)
        epoch = str(session.epoch)
        for value in (
            None, "", ",".join(WALL_KEYS[:-1]), ",".join(reversed(WALL_KEYS)), WALL_HEADER + ",cam_extra",
            ",".join(("cam_front", "cam_back", *WALL_KEYS[:-2])),  # declaration order
            WALL_HEADER.replace("cam_back", "cam_front"), WALL_HEADER.replace("cam_back", BACK),
            WALL_HEADER.replace(",", ", "), "a" * 4096,
        ):
            hdrs = headers(epoch, x_panel_keys=value)
            refused(await Call(r.app, hdrs, path=cvh.WALL_PATH).finish(), 400)
        good = wall_headers(session)
        for duplicate in [("X-Panel-Keys", WALL_HEADER), ("X-Panel-Epoch", epoch)]:
            refused(await Call(r.app, good + [duplicate], path=cvh.WALL_PATH).finish(), 400)
        refused(await Call(r.app, good, method="POST", path=cvh.WALL_PATH).finish(), 405)
        refused(await Call(r.app, good, path=cvh.WALL_PATH, query=b"keys=x").finish(), 400)
        for name, value, status in (
            ("origin", "http://evil.test", 403), ("sec_fetch_site", "same-site", 403),
            ("content_length", "5", 400), ("x_forwarded_for", camera_rig.IP_B, 403),
            ("x_panel_epoch", "0" + epoch, 403),
        ):
            hdrs = headers(epoch, x_panel_keys=WALL_HEADER, **{name: value})
            refused(await Call(r.app, hdrs, path=cvh.WALL_PATH).finish(), status)
        assert not wall.calls


@async_test
async def test_mosaic_cannot_combine_demand_across_sessions_sharing_an_ip(wall: Wall) -> None:
    async with camera_rig.rig() as r:
        a = await mount_wall(r, wall)
        _, b = await r.display(camera_rig.IP_A)
        r.views.demand(a, a.epoch, WALL_KEYS[:-1])
        r.views.demand(b, b.epoch, WALL_KEYS[-1:])
        assert r.stills.scope == set(WALL_KEYS)
        for session in (a, b):
            refused(await Call(r.app, wall_headers(session), path=cvh.WALL_PATH).finish(), 403)
        assert not wall.calls


@async_test
async def test_mosaic_opens_and_plays_on_while_cameras_are_off(wall: Wall, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "REVOKE_POLL", 0.02)
    async with camera_rig.rig() as r:
        session = await mount_wall(r, wall)
        r.ha.set_state(WALL_ENTITIES[0], "unavailable")
        await r.clock.advance(0)
        wall.source.feed(LINE, INIT)
        call = Call(r.app, wall_headers(session), path=cvh.WALL_PATH)
        await call.until_body(len(LINE + INIT))
        # The one that is off is refused by itself, as a still and as a picture of its own.
        one = headers(str(session.epoch))
        refused(await Call(r.app, one, path=f"/media/cameras/{WALL_KEYS[0]}/live").finish(), 503)
        for entity, state in ((WALL_ENTITIES[0], "idle"), (WALL_ENTITIES[3], "unavailable"), (WALL_ENTITIES[4], "unknown")):
            r.ha.set_state(entity, state)
            await r.clock.advance(0)
            await asyncio.sleep(0.05)
            assert not call.ended
        wall.source.feed(SEG1, END)
        assert (await call.finish()).body == LINE + INIT + SEG1
        assert wall.calls == [WALL_ENTITIES]


@pytest.mark.parametrize("blocked", [True, False])
@async_test
async def test_losing_one_wall_grant_stops_a_blocked_or_active_reader(
    wall: Wall, monkeypatch: pytest.MonkeyPatch, blocked: bool,
) -> None:
    monkeypatch.setattr(cvh, "REVOKE_POLL", 0.02 if blocked else 60.0)
    async with camera_rig.rig() as r:
        session = await mount_wall(r, wall)
        wall.source.feed(LINE, INIT)
        call = Call(r.app, wall_headers(session), path=cvh.WALL_PATH)
        await call.until_body(len(LINE + INIT))
        r.views.demand(session, session.epoch, WALL_KEYS[:-1])
        r.views.demand(session, session.epoch, WALL_KEYS)  # re-adding cannot revive a grant
        if not blocked:
            wall.source.feed(SEG1)
        await call.finish()
        assert call.body == LINE + INIT and call.ended
        assert wall.source.closed == 1 and cvh._STREAMS.open == 0


@async_test
async def test_a_wall_left_open_leaves_the_other_display_its_cameras(wall: Wall) -> None:
    async with camera_rig.rig() as r:
        selected = Reader()
        session = await mount_wall(r, wall, selected)
        wall.source.feed(LINE, INIT)
        mosaic = Call(r.app, wall_headers(session), path=cvh.WALL_PATH)
        await mosaic.until_body(len(LINE + INIT))
        _, other = await r.display(camera_rig.IP_B)
        assert (await camera_rig.post(r, {"epoch": other.epoch, "keys": WALL_KEYS}, ip=camera_rig.IP_B)).status == 204
        selected.feed(LINE, INIT)
        live = Call(r.app, headers(str(other.epoch), x_forwarded_for=camera_rig.IP_B))
        await live.until_body(len(LINE + INIT))
        assert selected.entities == [FRONT] and not mosaic.ended
        for call in (mosaic, live):
            call.gone.set()
            await call.finish()
        assert wall.source.closed == selected.closed == 1 and cvh._STREAMS.open == 0


@async_test
async def test_a_wall_nobody_touches_plays_on_and_stops_once_the_display_takes_no_more(
    wall: Wall, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(cvh, "REVOKE_POLL", 0.01)
    async with camera_rig.rig() as r:
        now = [1000.0]
        monkeypatch.setattr(r.views, "_clock", lambda: now[0])
        session = await mount_wall(r, wall)
        wall.source.feed(LINE, INIT)
        call = Call(r.app, wall_headers(session), path=cvh.WALL_PATH)
        body = LINE + INIT
        await call.until_body(len(body))
        for _ in range(30):  # over an hour, past the old limits of two, five and fifteen minutes
            now[0] += 149
            wall.source.feed(SEG1)
            body += SEG1
            await call.until_body(len(body))
            await asyncio.sleep(0)
        assert call.body == body and not call.ended and r.views.displays == 1
        now[0] += 150
        await call.finish()
        assert call.ended and wall.source.closed == 1
        r.views.refresh()
        assert r.views.displays == 0


# --- revocation -------------------------------------------------------------------


@async_test
async def test_revocation_cancels_a_reader_blocked_mid_stream(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    loop = asyncio.get_running_loop()
    began = loop.time()
    auth.grant.ok = False
    await call.finish(timeout=1.0)
    assert loop.time() - began < 0.5
    assert call.status == 200 and call.body == LINE + INIT and call.ended
    assert reader.closed == 1


@async_test
async def test_revocation_is_checked_before_relaying_each_chunk(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "REVOKE_POLL", 60.0)  # only the per-chunk recheck can stop it
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    auth.grant.ok = False
    reader.feed(SEG1)
    await call.finish()
    assert SEG1 not in call.body and call.body == LINE + INIT and call.ended
    assert reader.closed == 1


@async_test
async def test_revocation_before_first_bytes_answers_403(auth: Auth) -> None:
    reader = Reader()
    app = app_with(reader)
    call = Call(app, headers())
    await asyncio.sleep(0.05)
    assert reader.entities == [ENTITY] and call.sent == []
    auth.grant.ok = False
    await call.finish(timeout=1.0)
    refused(call, 403)
    assert reader.closed == 1


@async_test
async def test_revocation_while_client_stalls_is_prompt(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "SEND_TIMEOUT", 30.0)
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    call.stall.clear()
    reader.feed(SEG1)
    await asyncio.sleep(0.05)
    auth.grant.ok = False
    await asyncio.sleep(0.2)
    assert reader.closed == 1 and cvh._STREAMS.open == 0  # torn down although the send never completed
    call.task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call.task


# --- bad content ------------------------------------------------------------------


@pytest.mark.parametrize("items", [
    [b"x" * 96],
    [b"avc1.64001F," * 8 + b"\n", INIT],
    [b"avc1;64001F\n", INIT],
    [b"\n", INIT],
    [b"avc1.64001F,mp4a.40.2,avc1.1,avc1.2,avc1.3\n", INIT],
    ["avc1.64001F\n"],
    [b"avc1.64001F\r\n", INIT],
    ["avc1.64001Fé\n".encode(), INIT],
    [LINE, b"\x00\x00\x00\x18moov" + bytes(16)],
    [LINE, b"\x00\x00\x00\x04ftyp" + bytes(16)],
    [LINE, INIT[:7], END],
    [END],
    [LINE, 42],
    [RuntimeError(f"GET http://ha.invalid/api/hls/{SECRET}/init.mp4 {ENTITY}")],
    [LINE + INIT[:2], b"z" * (4 * 1024 * 1024 + 1)],
])
@async_test
async def test_bad_prefix_is_refused_before_any_byte(
    auth: Auth, items: list[object], caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    reader = Reader()
    app = app_with(reader)
    reader.feed(*items)
    call = await Call(app, headers()).finish()
    refused(call, 502)
    assert reader.closed == 1
    no_leak(call, caplog)


@async_test
async def test_reader_that_fails_to_open_answers_502(auth: Auth, caplog: pytest.LogCaptureFixture) -> None:
    class Broken:
        def stream(self, entity: str) -> AsyncIterator[bytes]:
            raise RuntimeError(f"{SECRET} {entity}")

    app = FastAPI()
    gw = gateway()
    cvh.mount_camera_video(app, gw, views_for(gw), Broken())
    call = await Call(app, headers()).finish()
    refused(call, 502)
    no_leak(call, caplog)


@async_test
async def test_reader_error_mid_stream_ends_body_without_detail(auth: Auth, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    reader.feed(SEG1, RuntimeError(f"{SECRET} {ENTITY} http://ha.invalid"))
    await call.finish()
    assert call.status == 200 and call.body == LINE + INIT + SEG1 and call.ended
    assert reader.closed == 1
    no_leak(call, caplog)


@async_test
async def test_oversize_chunk_mid_stream_is_not_relayed(auth: Auth) -> None:
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    reader.feed(b"m" * (cvh.MAX_CHUNK + 1))
    await call.finish()
    assert call.body == LINE + INIT and call.ended and reader.closed == 1


# --- deadlines and rate -----------------------------------------------------------


@async_test
async def test_first_bytes_deadline(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "FIRST_TIMEOUT", 0.05)
    reader = Reader()
    app = app_with(reader)
    reader.feed(LINE)  # the init segment never comes
    refused(await Call(app, headers()).finish(), 504)
    assert reader.closed == 1


@async_test
async def test_gap_between_chunks_deadline(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "CHUNK_TIMEOUT", 0.05)
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    await call.finish()
    assert call.body == LINE + INIT and call.ended and reader.closed == 1


@async_test
async def test_byte_rate_cap(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "BURST", len(LINE + INIT) + 2 * len(SEG1))
    monkeypatch.setattr(cvh, "RATE", 1)
    reader = Reader()
    app = app_with(reader)
    reader.feed(LINE, INIT, *([SEG1] * 10), END)
    call = await Call(app, headers()).finish()
    assert call.status == 200 and call.ended and reader.closed == 1
    assert call.body == LINE + INIT + SEG1 + SEG1


@async_test
async def test_slow_client_is_dropped(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "SEND_TIMEOUT", 0.05)
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    call.stall.clear()
    reader.feed(SEG1)
    await call.finish(timeout=1.0)
    assert reader.closed == 1


@async_test
async def test_client_disconnect_stops_reading(auth: Auth) -> None:
    reader = Reader()
    app = app_with(reader)
    call = await streaming(app, reader)
    sent = len(call.sent)
    call.gone.set()
    await call.finish(timeout=1.0)
    assert reader.closed == 1 and len(call.sent) == sent  # nothing written after the client left


@async_test
async def test_reader_that_ignores_cancel_is_still_bounded(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cvh, "CLOSE_TIMEOUT", 0.05)
    reader = Reader()
    reader.stubborn = True
    app = app_with(reader)
    call = await streaming(app, reader)
    auth.grant.ok = False
    await call.finish(timeout=1.0)
    assert call.ended and cvh._STREAMS.open == 0
    for task in asyncio.all_tasks():
        if task is not asyncio.current_task():
            task.cancel()
    await asyncio.sleep(0.01)
    assert reader.closed == 1


# --- mounting ---------------------------------------------------------------------


def test_mount_refusals(auth: Auth, monkeypatch: pytest.MonkeyPatch) -> None:
    app = FastAPI()
    with pytest.raises(ValueError):
        no_lan = gateway(lan=False)
        cvh.mount_camera_video(app, no_lan, views_for(no_lan), Reader())
    with pytest.raises(ValueError):
        cvh.mount_camera_video(app, gateway(), views_for(gateway()), Reader())
    with pytest.raises(TypeError):
        gw = gateway()
        cvh.mount_camera_video(app, gw, views_for(gw), cast(cvh.VideoReader, object()))
    with pytest.raises(TypeError):
        gw = gateway()
        cvh.mount_camera_video(app, gw, views_for(gw), Reader(), wall=cast(cvh.WallReader, object()))
    monkeypatch.setattr(camera_http, "CameraRefused", "not a class")
    with pytest.raises(TypeError):
        gw = gateway()
        cvh.mount_camera_video(app, gw, views_for(gw), Reader())
    monkeypatch.delattr(camera_http, "authorize_camera")
    with pytest.raises(RuntimeError):
        gw = gateway()
        cvh.mount_camera_video(app, gw, views_for(gw), Reader())
    assert not [r for r in app.router.routes if getattr(r, "path", "") == cvh.LIVE_PATH]


@async_test
async def test_route_wins_over_the_camera_http_catch_all(auth: Auth) -> None:
    async with camera_rig.rig() as r:
        reader = Reader()
        cvh.mount_camera_video(r.app, r.gateway, r.views, reader)
        reader.feed(LINE, INIT, END)
        call = await Call(r.app, headers()).finish()
        assert call.status == 200 and call.body == LINE + INIT
        other = await Call(r.app, headers(), path="/media/cameras/cam_front/other").finish()
        refused(other, 404)
        assert auth.calls == [("cam_front", "7")]
