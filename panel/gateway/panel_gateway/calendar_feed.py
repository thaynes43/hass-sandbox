"""Bounded seven-day calendar feed for the connected Home view (OP1156).

Home calendar items normally show the HA calendar entity's own state: the current or
next event only. When a fetcher is wired, the gateway also reads the events of the
current seven New York local dates (today included) through HA's read-only REST
endpoint ``GET /api/calendars/{entity_id}?start=...&end=...`` and replaces each such
item with one entry per active or future event, in the existing wire shape.

Rules:

* Only Home items with group ``calendar``, an HA ``calendar.*`` entity and all of
  ``message``, ``start_time`` and ``end_time`` declared are fed. Rooms never are.
* A source is read only while a display has Home open (the effective scope) and HA
  has sent a usable state for it on the current connection. A reading is served
  only while that is still true, on the same HA connection, for the same local day
  and within ``max_age``. On the way back to Home the last one of the day stands in,
  whatever its age, until the read that starts at once answers or fails: seconds.
  So does yesterday's after midnight on an open Home, within ``max_age``: it lacks
  only the last of the seven days. Otherwise the item falls back to its entity state.
* Home is sent anew at the moment an event begins or ends and at midnight, because
  the words on its calendar card depend on it.
* A failed read (transport, status, redirect, size, time, shape) drops the source's
  previous events, so the item falls back to its entity state; nothing old is shown.
* Event text is untrusted: a summary with markup, a URL, an entity ID or control
  characters is dropped and the entry keeps the configured label. Only ``summary``,
  ``start`` and ``end`` are read, plus whether ``rrule`` or ``recurrence_id`` is set:
  that becomes ``recurring: true`` and their values go nowhere. Every other field is ignored.
* Logs carry a fixed reason only: no entity ID, URL, credential or payload.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from panel_gateway.clock import Clock, wait_for
from panel_gateway.connected import ConnectedFeature, calendar_display_title

if TYPE_CHECKING:
    from panel_gateway.policy import Policy
    from panel_gateway.upstream import Upstream

log = logging.getLogger("panel_gateway.calendar")

HOME_ZONE = ZoneInfo("America/New_York")
WINDOW_DAYS = 7
CALENDAR_ATTRIBUTES = frozenset({"message", "start_time", "end_time"})
_NO_STATE = frozenset({"unavailable", "unknown"})
_FEATURE_ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_ENTITY_ID = re.compile(r"^calendar\.(?!_)[\da-z_]+(?<!_)$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_TIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})$")
_TOKEN = re.compile(r"^[\x21-\x7e]{1,4096}$")
_MAX_HEADER_LINE = 8192
_MAX_HEADERS = 64
_FAILURE_REASONS = frozenset({
    "content_type", "credential", "encoding", "entity", "event_time", "json", "redirect",
    "shape", "size", "status", "timeout", "too_many", "transport",
})


class CalendarFetchError(Exception):
    """A read failed. The message is a fixed reason, never data from the request or reply."""


class CalendarFetcher(Protocol):
    async def fetch(self, entity_id: str, start: str, end: str) -> bytes: ...


def _failure_reason(exc: Exception) -> str:
    if isinstance(exc, TimeoutError):
        return "timeout"
    if type(exc) is CalendarFetchError and len(exc.args) == 1:
        reason = exc.args[0]
        if type(reason) is str and reason in _FAILURE_REASONS:
            return reason
    return "fetch"


@dataclass(frozen=True)
class CalendarLimits:
    refresh_interval: float = 300.0  # successful source re-read
    retry_interval: float = 60.0  # failed source re-read
    poll_interval: float = 30.0  # rollover and refresh check without any wake-up
    fetch_timeout: float = 10.0
    max_age: float = 900.0  # never serve an older reading, except until the first read after a return
    max_response_bytes: int = 256 * 1024
    max_events_parsed: int = 500
    max_entries_per_source: int = 64  # including the overflow entry
    max_sources: int = 8


# -- production transport ----------------------------------------------------------------


class HttpCalendarFetcher:
    """Read-only HTTP(S) GET to the HA host of the configured WebSocket URL.

    Scheme, host and port are pinned to ``ws_url`` (``ws`` -> ``http``, ``wss`` ->
    ``https`` with certificate and host name verification). No proxy, no redirect, no
    keep-alive, no compression; the reply must be ``200`` JSON within ``max_bytes`` and
    ``timeout`` seconds. The credential is read per request and only sent as a header.
    """

    def __init__(
        self,
        ws_url: str,
        token: Callable[[], str],
        *,
        timeout: float = 10.0,
        max_bytes: int = 256 * 1024,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        url = urlsplit(ws_url)
        if url.scheme not in ("ws", "wss") or url.path != "/api/websocket":
            raise ValueError("calendar fetcher needs the ws(s)://host/api/websocket URL")
        if url.username or url.password or url.query or url.fragment or not url.hostname:
            raise ValueError("calendar fetcher URL must not carry credentials or parameters")
        self._tls = url.scheme == "wss"
        self._host = url.hostname
        self._port = url.port or (443 if self._tls else 80)
        self._authority = url.netloc
        self._token = token
        self._timeout = timeout
        self._max_bytes = max_bytes
        self._ssl = (ssl_context or ssl.create_default_context()) if self._tls else None

    async def fetch(self, entity_id: str, start: str, end: str) -> bytes:
        if not _ENTITY_ID.match(entity_id):
            raise CalendarFetchError("entity")
        return await self.get(f"/api/calendars/{quote(entity_id, safe='.')}?{urlencode({'start': start, 'end': end})}")

    async def get(self, path: str) -> bytes:
        """The JSON at one path of HA's own API. Only server code builds the path."""
        token = self._token()
        if not _TOKEN.match(token):
            raise CalendarFetchError("credential")
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {self._authority}\r\nAuthorization: Bearer {token}\r\n"
            "Accept: application/json\r\nAccept-Encoding: identity\r\nConnection: close\r\n"
            "User-Agent: panel-gateway\r\n\r\n"
        ).encode("ascii")
        try:
            async with asyncio.timeout(self._timeout):
                reader, writer = await asyncio.open_connection(
                    self._host,
                    self._port,
                    ssl=self._ssl,
                    server_hostname=self._host if self._tls else None,
                    limit=_MAX_HEADER_LINE,
                )
                try:
                    writer.write(request)
                    await writer.drain()
                    return await self._read_reply(reader)
                finally:
                    writer.close()
                    with contextlib.suppress(Exception):
                        await writer.wait_closed()
        except TimeoutError:
            raise CalendarFetchError("timeout") from None
        except CalendarFetchError:
            raise
        except (OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            raise CalendarFetchError("transport") from None

    async def _read_reply(self, reader: asyncio.StreamReader) -> bytes:
        status_line = (await reader.readline()).decode("latin-1")
        parts = status_line.split(" ", 2)
        if len(parts) < 2 or not parts[0].startswith("HTTP/1.") or not parts[1].isdigit():
            raise CalendarFetchError("status")
        status = int(parts[1])
        if 300 <= status < 400:
            raise CalendarFetchError("redirect")  # never followed
        if status != 200:
            raise CalendarFetchError("status")
        headers: dict[str, str] = {}
        for _ in range(_MAX_HEADERS + 1):
            line = (await reader.readline()).decode("latin-1")
            if not line.endswith("\n"):
                raise CalendarFetchError("transport")
            if line in ("\r\n", "\n"):
                break
            name, sep, value = line.partition(":")
            if not sep:
                raise CalendarFetchError("transport")
            headers[name.strip().lower()] = value.strip()
        else:
            raise CalendarFetchError("transport")
        if not headers.get("content-type", "").lower().startswith("application/json"):
            raise CalendarFetchError("content_type")
        if "transfer-encoding" in headers or headers.get("content-encoding", "identity").lower() != "identity":
            raise CalendarFetchError("encoding")
        length = headers.get("content-length")
        if length is not None:
            if not length.isdigit():
                raise CalendarFetchError("transport")
            if int(length) > self._max_bytes:
                raise CalendarFetchError("size")
            return await reader.readexactly(int(length))
        body = await reader.read(self._max_bytes + 1)
        while body and len(body) <= self._max_bytes:
            more = await reader.read(self._max_bytes + 1 - len(body))
            if not more:
                break
            body += more
        if len(body) > self._max_bytes:
            raise CalendarFetchError("size")
        return body


# -- parsing -----------------------------------------------------------------------------


@dataclass(frozen=True)
class CalendarEvent:
    message: str | None
    start: datetime  # aware; an all-day event starts at local midnight
    end: datetime  # aware and exclusive, as HA reports it
    start_text: str
    end_text: str
    recurring: bool = False


def window(now: datetime) -> tuple[date, datetime, datetime]:
    """Today's New York date and the aware bounds of today plus the next six dates."""
    today = now.astimezone(HOME_ZONE).date()
    start = datetime.combine(today, time(), HOME_ZONE)
    end = datetime.combine(today + timedelta(days=WINDOW_DAYS), time(), HOME_ZONE)
    # Callers compare against UTC instants, so the offsets (not wall clocks) decide.
    return today, start, end


def _point(value: object) -> tuple[datetime, str, bool]:
    if not isinstance(value, dict) or len(value) != 1:
        raise CalendarFetchError("event_time")
    ((kind, raw),) = value.items()
    if kind == "date" and isinstance(raw, str) and _DATE.match(raw):
        try:
            day = date.fromisoformat(raw)
        except ValueError:
            raise CalendarFetchError("event_time") from None
        # Instants are kept in UTC: same-zone arithmetic in Python is wall-clock, not elapsed.
        return datetime.combine(day, time(), HOME_ZONE).astimezone(UTC), day.isoformat(), True
    if kind == "dateTime" and isinstance(raw, str) and _DATE_TIME.match(raw):
        try:
            at = datetime.fromisoformat(raw)
        except ValueError:
            raise CalendarFetchError("event_time") from None
        local = at.astimezone(HOME_ZONE).replace(microsecond=0)
        return at.astimezone(UTC), local.isoformat(), False
    raise CalendarFetchError("event_time")


def _recurring(item: Mapping[str, object]) -> bool:
    """Whether HA names a rule or a series for the event. A value of another type is not a mark."""
    return any(isinstance(raw := item.get(name), str) and raw.strip() for name in ("rrule", "recurrence_id"))


def parse_events(body: bytes, start: datetime, end: datetime, max_events: int = 500) -> tuple[CalendarEvent, ...]:
    """The events of one reply that overlap ``[start, end)``, ordered. Any malformed event fails it."""

    def no_constants(_: str) -> None:
        raise ValueError("constant")

    try:
        data = json.loads(body.decode("utf-8"), parse_constant=no_constants)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise CalendarFetchError("json") from None
    if not isinstance(data, list):
        raise CalendarFetchError("shape")
    if len(data) > max_events:
        raise CalendarFetchError("too_many")
    events: list[CalendarEvent] = []
    for item in data:
        if not isinstance(item, dict) or "start" not in item or "end" not in item:
            raise CalendarFetchError("shape")
        s, s_text, s_day = _point(item["start"])
        e, e_text, e_day = _point(item["end"])
        if s_day != e_day or e < s or (s_day and e == s):
            raise CalendarFetchError("event_time")
        if not (s < end and (e > start or (e == s and s >= start))):
            continue  # outside the seven local dates
        events.append(CalendarEvent(calendar_display_title(item.get("summary")), s, e, s_text, e_text, _recurring(item)))
    events.sort(key=lambda ev: (ev.start, ev.end, ev.message or "", ev.recurring))
    return tuple(events)


# -- projection --------------------------------------------------------------------------


def _key(seed: str, used: set[str], taken: Mapping[str, object]) -> str:
    for salt in range(64):
        key = "cal_" + hashlib.sha256(f"{seed}\0{salt}".encode()).hexdigest()[:24]
        if key not in used and key not in taken:
            used.add(key)
            return key
    raise RuntimeError("calendar key space exhausted")  # 64 consecutive collisions: unreachable


def project_source(
    feature_key: str,
    label: str,
    events: tuple[CalendarEvent, ...],
    now: datetime,
    max_entries: int,
    taken: Mapping[str, object],
) -> dict[str, dict[str, Any]]:
    """Ordered active and future entries for one source, in the existing wire shape.

    An empty source keeps its own key, ``off`` and no message or times. More events
    than ``max_entries`` become ``max_entries - 1`` entries plus one honest overflow
    entry naming how many are not shown.
    """
    live = [ev for ev in events if ev.end > now or (ev.end == ev.start and ev.start >= now)]
    if not live:
        return {feature_key: {"label": label, "group": "calendar", "kind": "calendar", "state": "off", "attributes": {}}}
    shown = live if len(live) <= max_entries else live[: max_entries - 1]
    out: dict[str, dict[str, Any]] = {}
    used: set[str] = set()
    seen: dict[tuple[str, str, str], int] = {}
    for ev in shown:
        identity = (ev.start_text, ev.end_text, ev.message or "")
        dup = seen.get(identity, 0)
        seen[identity] = dup + 1
        attrs: dict[str, str | bool] = {"start_time": ev.start_text, "end_time": ev.end_text}
        if ev.message is not None:
            attrs["message"] = ev.message
        if ev.recurring:
            attrs["recurring"] = True
        key = _key("\0".join((feature_key, *identity, str(dup))), used, taken)
        state = "on" if ev.start <= now < ev.end else "off"
        out[key] = {"label": label, "group": "calendar", "kind": "calendar", "state": state, "attributes": attrs}
    hidden = len(live) - len(shown)
    if hidden:
        key = _key(f"{feature_key}\0overflow", used, taken)
        more = {"message": f"{hidden} more this week"}
        out[key] = {"label": label, "group": "calendar", "kind": "calendar", "state": "off", "attributes": more}
    return out


# -- feed --------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Source:
    entity: str
    features: tuple[tuple[str, str], ...]  # (feature key, label)


@dataclass(frozen=True)
class _Reading:
    day: date
    generation: int
    at: float
    events: tuple[CalendarEvent, ...]


@dataclass(frozen=True)
class _Attempt:
    day: date
    generation: int
    at: float
    ok: bool


class _ReadInvalidated(Exception):
    """A queued read was invalidated before it could start."""


def calendar_sources(policy: Policy) -> dict[str, _Source]:
    """Home calendar items eligible for the feed, by entity."""
    home = policy.views.get("home")
    found: dict[str, list[tuple[str, str]]] = {}
    for key in home.features if home else ():
        feature = policy.features[key]
        if (
            isinstance(feature, ConnectedFeature)
            and feature.group == "calendar"
            and feature.kind == "calendar"
            and CALENDAR_ATTRIBUTES <= feature.attributes
            and _ENTITY_ID.match(feature.entity)
            and _FEATURE_ID.match(key)
        ):
            found.setdefault(feature.entity, []).append((key, feature.label))
    return {entity: _Source(entity, tuple(items)) for entity, items in sorted(found.items())}


class CalendarFeed:
    """One shared, bounded reader for every display; owned by the gateway."""

    def __init__(
        self,
        fetcher: CalendarFetcher,
        policy: Policy,
        upstream: Upstream,
        clock: Clock,
        on_change: Callable[[], None],
        wall: Callable[[], datetime] | None = None,
        limits: CalendarLimits | None = None,
    ) -> None:
        self._fetcher = fetcher
        self._policy = policy
        self._upstream = upstream
        self._clock = clock
        self._on_change = on_change
        self._wall = wall or (lambda: datetime.now(UTC))
        self.limits = limits or CalendarLimits()
        self.sources = dict(list(calendar_sources(policy).items())[: self.limits.max_sources])
        self._wanted: frozenset[str] = frozenset()
        self._epochs: dict[str, object] = {}  # one token per continuously in-scope, usable source
        self._readings: dict[str, _Reading] = {}
        self._attempts: dict[str, _Attempt] = {}
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._stopped = False
        self.reads = 0
        self.failures = 0

    # -- lifecycle ----------------------------------------------------------------------

    async def start(self) -> None:
        if self._task is None and not self._stopped and self.sources:
            self._task = asyncio.ensure_future(self._run())

    async def stop(self) -> None:
        self._stopped = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        self._epochs.clear()
        self._readings.clear()
        self._attempts.clear()

    def set_scope(self, entities: frozenset[str]) -> None:
        """The entities active displays read; only calendar sources among them are fetched."""
        wanted = entities & frozenset(self.sources)
        if wanted != self._wanted:
            self._wanted = wanted
            self._sync_eligibility()

    def upstream_changed(self) -> None:
        self._sync_eligibility()

    def upstream_availability(self, available: bool) -> None:
        self._sync_eligibility()

    def _sync_eligibility(self) -> None:
        eligible = {entity for entity in self._wanted if self._usable(entity)}
        for entity in self._epochs.keys() - eligible:
            del self._epochs[entity]
            self._attempts.pop(entity, None)
        for entity, reading in list(self._readings.items()):
            # One that nobody reads now is kept for the way back to Home, which always reads again.
            # ``overlay`` checks its day and age.
            if reading.generation != self._upstream.generation or not self._upstream.available or (
                self._upstream.scope_ready(frozenset({entity})) and not self._usable(entity)
            ):
                del self._readings[entity]
        for entity in eligible - self._epochs.keys():
            self._epochs[entity] = object()
        self._wake.set()

    # -- reading ------------------------------------------------------------------------

    def _usable(self, entity: str) -> bool:
        upstream = self._upstream
        return upstream.scope_ready(frozenset({entity})) and upstream.states.get(entity) not in (None, *_NO_STATE)

    def _due(self, today: date) -> list[tuple[str, object]]:
        now = self._clock.now()
        due = []
        for entity, epoch in sorted(self._epochs.items()):
            last = self._attempts.get(entity)
            interval = self.limits.refresh_interval if last and last.ok else self.limits.retry_interval
            if (
                last is None
                or last.generation != self._upstream.generation
                or last.day != today
                or now - last.at >= interval
            ):
                due.append((entity, epoch))
        return due

    async def _run(self) -> None:
        turn: datetime | None = None
        while not self._stopped:
            self._wake.clear()
            now = self._wall()
            today = window(now)[0]
            self._readings = {e: r for e, r in self._readings.items() if self._of_day(e, r, today)}
            if turn is not None and turn <= now:
                self._on_change()
            turn = self._next_turn(now)
            for entity, epoch in self._due(today):
                await self._read(entity, epoch)
                turn = min(turn, self._next_turn(now))
            with contextlib.suppress(TimeoutError):
                # Never past a turn, also not past one that came during the reads.
                left = (turn - self._wall()).total_seconds()
                await wait_for(self._clock, self._wake.wait(), min(max(left, 0.0), self.limits.poll_interval))

    def _of_day(self, entity: str, reading: _Reading, today: date) -> bool:
        """Of today, or of yesterday while the first read of today has neither answered nor failed."""
        return reading.day == today or reading.day == today - timedelta(days=1) and entity in self._attempts

    def _next_turn(self, now: datetime) -> datetime:
        """When Home next says something else without news: an event begins or ends, or the day does."""
        midnight = datetime.combine(window(now)[0] + timedelta(days=1), time(), HOME_ZONE)
        return min([midnight, *(at for r in self._readings.values() for ev in r.events for at in (ev.start, ev.end) if at > now)])

    def _current(self, entity: str, epoch: object, generation: int, today: date) -> bool:
        return (
            not self._stopped
            and self._epochs.get(entity) is epoch
            and self._usable(entity)
            and self._upstream.generation == generation
            and window(self._wall())[0] == today
        )

    async def _read(self, entity: str, epoch: object) -> None:
        today, start, end = window(self._wall())
        generation = self._upstream.generation
        started = self._clock.now()

        async def fetch_current() -> bytes:
            # wait_for schedules this coroutine separately, so check just before the request.
            if not self._current(entity, epoch, generation, today):
                raise _ReadInvalidated
            self.reads += 1
            return await self._fetcher.fetch(entity, start.isoformat(), end.isoformat())

        reason = None
        try:
            body = await wait_for(self._clock, fetch_current(), self.limits.fetch_timeout)
            if not isinstance(body, bytes) or len(body) > self.limits.max_response_bytes:
                raise CalendarFetchError("size")
            events = parse_events(body, start, end, self.limits.max_events_parsed)
        except _ReadInvalidated:
            return
        except Exception as exc:  # noqa: BLE001 - every failure falls back to the entity state
            reason = _failure_reason(exc)
            events = ()
        if not self._current(entity, epoch, generation, today):
            return  # a late result never updates the reading or starts a retry interval
        self._attempts[entity] = _Attempt(today, generation, started, ok=reason is None)
        if reason is not None:
            self.failures += 1
            log.info("calendar read failed reason=%s", reason)
            if self._readings.pop(entity, None) is not None:
                self._on_change()
            return
        self._readings[entity] = _Reading(today, generation, started, events)
        self._on_change()

    # -- projection ---------------------------------------------------------------------

    def overlay(
        self, view_id: str, model: dict[str, Any], sources: dict[str, list[dict[str, Any]]] | None = None,
    ) -> dict[str, Any]:
        """Replace each Home source with a valid current reading by its dated entries, in ``sources`` as well."""
        if view_id != "home" or not self._readings:
            return model
        now = self._wall()
        today = window(now)[0]
        home = set(self._policy.views["home"].features)
        for entity, source in self.sources.items():
            reading = self._readings.get(entity)
            if (
                reading is None
                or entity not in self._wanted
                or not self._of_day(entity, reading, today)
                or reading.generation != self._upstream.generation
                or entity in self._attempts and self._clock.now() - reading.at > self.limits.max_age
                or not self._usable(entity)
            ):
                continue
            # Aliases authorize one source. Never multiply every event by the
            # number of keys that happen to expose the same calendar.
            aliases = [(k, label) for k, label in source.features if k in home and k in model]
            if not aliases:
                continue
            sources = {} if sources is None else sources
            for alias, _ in aliases:
                del model[alias]
                sources.pop(alias, None)
            key, label = aliases[0]
            taken = {**self._policy.features, **model}
            dated = project_source(key, label, reading.events, now, self.limits.max_entries_per_source, taken)
            sources[key] = list(dated.values())
            model.update(dated)
        return model
