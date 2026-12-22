"""School Lunch Menu AppDaemon app.

Fetches daily lunch menus from the School Nutrition and Fitness API for
multiple configured schools, publishes structured menu data to a virtual
sensor, and handles card commands for school selection and month navigation.

All external HTTP calls are delegated to ``providers/school_menu/client.py``
(security rule S2 — no HTTP in app code).
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlparse

# AppDaemon only adds `appdaemon/apps` to sys.path. Our shared libraries
# live at `appdaemon/providers`, so add the AppDaemon root directory.
sys.path.append(str(Path(__file__).resolve().parents[2]))

import hassapi as hass

from providers.school_menu.client import SchoolMenuClient
from providers.school_menu.types import MenuMonth
from providers.secrets import resolve_arg_secret

logger = logging.getLogger(__name__)

SENSOR_ENTITY_ID = "sensor.school_lunch_menu"
SELECTION_ENTITY_ID = "input_text.school_lunch_selected_schools"


def sid_from_menu_url(menu_url: str) -> str:
    """Extract the district site ID (``sid``) from a menu URL.

    The School Nutrition and Fitness menu page looks like
    ``https://www.schoolnutritionandfitness.com/index.php?sid=<sid>&page=menus``;
    the ``sid`` query parameter identifies the district and is the only part
    the client needs. Returns ``""`` when the URL carries no ``sid``.
    """
    if not menu_url:
        return ""
    values = parse_qs(urlparse(menu_url.strip()).query).get("sid") or []
    return values[0].strip() if values else ""


def mask_sid(sid: str) -> str:
    """Mask a site ID for logging (``****1234``) — security rule S6."""
    if not sid:
        return "<unset>"
    return f"****{sid[-4:]}"


class SchoolLunchApp(hass.Hass):
    """AppDaemon app that fetches and publishes school lunch menus."""

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def initialize(self) -> None:
        args = self.args or {}

        # Config from apps.yaml. The district site ID identifies the school
        # district, so it is kept out of the repo: ``menu_url_env`` names the
        # env var holding the district's menu URL (SCHOOL_LUNCH in prod), and
        # the sid is parsed from it. A plain ``sid`` arg remains as a dev/test
        # fallback.
        self._sid: str = self._resolve_sid(args)
        self._menus: List[Dict[str, str]] = args.get("menus", [])
        self._default_selected: List[str] = args.get("default_selected", [])
        self._show_tomorrow_after: str = args.get("show_tomorrow_after", "15:00:00")

        # State: resolved menus {name: {download_id, mongo_id, site_code}}
        self._resolved_menus: Dict[str, Dict[str, str]] = {}

        # State: last good school data for sensor (list of school dicts)
        self._school_data: List[Dict[str, Any]] = []
        # Only a full refresh changes this outcome; month browsing does not
        # establish that the daily refresh window is healthy again.
        self._refresh_state: str = "ok"

        # State: per school, the (year, month) pairs the last successful
        # refresh published. fetch_month keeps these months' days so browsing
        # never evicts what the refresh loaded, even when the refresh is
        # behind the calendar (summer break, a late-publishing school).
        self._refresh_windows: Dict[str, Set[Tuple[int, int]]] = {}

        # Serialises every `async with self._client` block. The client shares
        # one session and its __aexit__ closes and nulls it, so two
        # overlapping uses (two quick month taps, a tap during the 05:00
        # refresh) would close the session under the other one.
        self._client_lock = asyncio.Lock()

        self.log(
            f"SchoolLunchApp initialising: sid={mask_sid(self._sid)}, "
            f"schools={[m['name'] for m in self._menus]}, "
            f"default_selected={self._default_selected}",
            level="INFO",
        )

        # Defer async provisioning + data fetching to startup wrapper
        self.run_in(self._on_startup, 0)

    def _resolve_sid(self, args: Dict[str, Any]) -> str:
        """Resolve the district site ID from config.

        Order: ``menu_url_env`` / ``menu_url`` (sid parsed from the URL query),
        then ``sid_env`` / ``sid``. Returns ``""`` after logging an error when
        nothing usable is configured; startup then skips the network work
        instead of hammering the API with a malformed URL.
        """
        try:
            menu_url = str(resolve_arg_secret(args, "menu_url", default="") or "")
            if menu_url:
                sid = sid_from_menu_url(menu_url)
                if not sid:
                    self.log(
                        "menu_url is set but carries no 'sid' query parameter — "
                        "expected .../index.php?sid=<district-id>&page=menus",
                        level="ERROR",
                    )
                return sid
            return str(resolve_arg_secret(args, "sid", default="") or "")
        except ValueError as exc:
            self.log(
                f"Cannot resolve school lunch site ID: {exc}",
                level="ERROR",
            )
            return ""

    # ------------------------------------------------------------------
    # Startup
    # ------------------------------------------------------------------

    def _on_startup(self, kwargs: Any) -> None:
        """run_in callback — launches the async startup coroutine."""
        self.create_task(self._async_startup())

    async def _async_startup(self) -> None:
        """Provision entities, resolve IDs, fetch menus, register listeners."""
        await self._provision_entities()

        if not self._sid:
            self.log(
                "No school lunch site ID configured — menus will not be fetched. "
                "Set menu_url_env (e.g. SCHOOL_LUNCH) or sid in apps.yaml and reload.",
                level="ERROR",
            )
            return

        # Create the client (no session yet — used as async context manager per call)
        self._client = SchoolMenuClient(sid=self._sid)

        # Resolve download IDs to MongoDB IDs for all configured schools
        await self._resolve_menu_ids()

        # Fetch current month menus for all resolved schools
        self._school_data = await self._fetch_all_menus()

        # Publish initial sensor state
        self._publish_sensor(self._school_data, state="ok" if self._school_data else "error")

        # Register event listener for relay commands
        self.listen_event(self._on_command, "school_lunch_command")

        # Schedule daily refresh at 5 AM
        self.run_daily(self._daily_fetch, datetime.time(5, 0))

        self.log(
            f"SchoolLunchApp started: {len(self._resolved_menus)} schools resolved, "
            f"{len(self._school_data)} schools with menu data",
            level="INFO",
        )

    async def _provision_entities(self) -> None:
        """Create the input_text helper and relay script if they don't exist."""
        ha_url = resolve_arg_secret(self.args, "ha_url", default="")
        ha_token_env = self.args.get("ha_token_env")
        if not ha_url or not ha_token_env:
            self.log(
                "ha_url / ha_token_env not configured — skipping provisioning",
                level="WARNING",
            )
            return

        from providers.ha_provisioner import HAProvisioner

        prov = HAProvisioner(ha_url=ha_url, ha_token_env=ha_token_env)

        # Provision the selected-schools input_text helper
        try:
            initial_value = json.dumps(self._default_selected)
            created = await prov.ensure_helper(
                "input_text",
                "School Lunch Selected Schools",
                max=255,
                initial=initial_value,
            )
            msg = "created" if created else "already exists"
            self.log(
                f"Helper {SELECTION_ENTITY_ID} {msg}",
                level="INFO" if created else "DEBUG",
            )
            # Set the default value if the helper was just created
            if created:
                self.call_service(
                    "input_text/set_value",
                    entity_id=SELECTION_ENTITY_ID,
                    value=initial_value,
                )
        except Exception as exc:
            self.log(
                f"Failed to provision input_text helper: {exc!r}",
                level="ERROR",
            )

        # Provision the relay script
        try:
            created = await prov.ensure_script("school_lunch_relay", {
                "alias": "School Lunch Relay",
                "description": "Relays dashboard commands to AppDaemon",
                "mode": "queued",
                "max": 10,
                "fields": {
                    "command": {
                        "name": "Command",
                        "description": "Command name",
                        "required": True,
                        "selector": {"text": {}},
                    },
                    "payload": {
                        "name": "Payload",
                        "description": "JSON-encoded command data",
                        "required": False,
                        "selector": {"text": {}},
                    },
                },
                "sequence": [{
                    "event": "school_lunch_command",
                    "event_data": {
                        "command": "{{ command }}",
                        "payload": "{{ payload | default('{}') }}",
                    },
                }],
            })
            msg = "created" if created else "already exists"
            self.log(
                f"Relay script.school_lunch_relay {msg}",
                level="INFO" if created else "DEBUG",
            )
        except Exception as exc:
            self.log(
                f"Failed to provision relay script: {exc!r}",
                level="ERROR",
            )

    async def _resolve_menu_ids(self) -> None:
        """Resolve all configured download IDs to MongoDB IDs."""
        async with self._client_lock, self._client:
            for menu_cfg in self._menus:
                name = menu_cfg.get("name", "")
                download_id = menu_cfg.get("download_id", "")
                if not name or not download_id:
                    self.log(
                        f"Skipping menu entry with missing name/download_id: {menu_cfg}",
                        level="WARNING",
                    )
                    continue
                try:
                    result = await self._client.resolve_menu_id(download_id)
                    self._resolved_menus[name] = {
                        "download_id": download_id,
                        "mongo_id": result["id"],
                        "site_code": result.get("site_code", ""),
                    }
                    self.log(
                        f"Resolved '{name}' download_id={download_id} "
                        f"-> mongo_id={result['id']}",
                        level="DEBUG",
                    )
                except Exception as exc:
                    self.log(
                        f"Failed to resolve menu ID for '{name}' "
                        f"(download_id={download_id}): {exc!r}",
                        level="ERROR",
                    )

        self.log(
            f"ID resolution complete: {len(self._resolved_menus)}/{len(self._menus)} "
            f"schools resolved",
            level="INFO",
        )

    # ------------------------------------------------------------------
    # Menu fetching
    # ------------------------------------------------------------------

    async def _fetch_all_menus(self) -> List[Dict[str, Any]]:
        """Fetch current month menu for all resolved schools.

        Returns a list of school dicts suitable for sensor attributes.
        Per-school errors are logged but don't abort the whole batch.

        If the fetched menu is behind the current calendar month, the
        ``nextMonthPublished`` chain is followed to advance to the current
        month (download IDs are month-specific, so the initial resolve may
        return a stale month).

        Records, per school that fetched OK, the months its dict publishes
        (``_refresh_windows``). A school whose fetch failed keeps its old
        record, matching the stale entry ``_merge_school_data`` keeps.
        """
        now = datetime.datetime.now()
        schools = []
        windows: Dict[str, Set[Tuple[int, int]]] = {}
        async with self._client_lock, self._client:
            for name, info in self._resolved_menus.items():
                mongo_id = info["mongo_id"]
                try:
                    menu_month = await self._client.fetch_menu(mongo_id)
                    original_menu_id = menu_month.menu_id
                    menu_month = await self._advance_to_current_month(
                        name, menu_month, now,
                    )
                    # Update stored mongo_id when advance moved us forward
                    # so subsequent fetches use the new month directly.
                    if menu_month.menu_id != original_menu_id:
                        info["mongo_id"] = menu_month.menu_id
                    school_dict = self._build_school_dict(name, menu_month)

                    # Pre-fetch next month so cross-month week views
                    # (e.g. last week of March showing April days) have data.
                    if menu_month.next_month_id:
                        try:
                            next_mm = await self._client.fetch_menu(
                                menu_month.next_month_id,
                            )
                            next_dict = self._build_school_dict(name, next_mm)
                            school_dict["days"].extend(next_dict["days"])
                            self.log(
                                f"Pre-fetched next month for '{name}': "
                                f"{next_mm.display_month}/{next_mm.year}, "
                                f"{len(next_mm.days)} days",
                                level="DEBUG",
                            )
                        except Exception as exc:
                            self.log(
                                f"Failed to pre-fetch next month for "
                                f"'{name}': {exc!r}",
                                level="WARNING",
                            )

                    # Freshness belongs to this school's refresh, not to the
                    # time the aggregate sensor was most recently published.
                    school_dict["fetch_status"] = "ok"
                    school_dict["last_successful_fetch"] = (
                        datetime.datetime.now().astimezone().isoformat(timespec="seconds")
                    )
                    schools.append(school_dict)
                    windows[name] = self._published_months(school_dict)
                    self.log(
                        f"Fetched menu for '{name}': "
                        f"month={menu_month.display_month}/{menu_month.year}, "
                        f"days={len(menu_month.days)}",
                        level="DEBUG",
                    )
                except Exception as exc:
                    self.log(
                        f"Failed to fetch menu for '{name}' "
                        f"(mongo_id={mongo_id}): {exc!r}",
                        level="WARNING",
                    )
        # Committed only once the batch completed, i.e. together with the
        # data the caller is about to publish.
        self._refresh_windows.update(windows)
        return schools

    @staticmethod
    def _published_months(school_dict: Dict[str, Any]) -> Set[Tuple[int, int]]:
        """The (year, month) pairs a refreshed school dict publishes."""
        months = {
            (d.get("year"), d.get("month")) for d in school_dict.get("days") or []
        }
        months.add((school_dict["year"], school_dict["month"]))
        return months

    @staticmethod
    def _calendar_window(now: datetime.datetime) -> Set[Tuple[int, int]]:
        """The current calendar month and the one after it."""
        return {
            (now.year, now.month),
            (now.year + now.month // 12, now.month % 12 + 1),
        }

    async def _advance_to_current_month(
        self,
        school_name: str,
        menu_month: MenuMonth,
        now: datetime.datetime,
    ) -> MenuMonth:
        """Follow ``nextMonthPublished`` links until the menu matches the
        current calendar month (or there is no next month available).

        Download IDs are month-specific: the ID configured in ``apps.yaml``
        always resolves to the month it was published for.  When a new
        calendar month starts the resolved ID still points to the old month,
        so we walk forward via the GraphQL ``nextMonthPublished`` field.
        """
        current_year = now.year
        current_month = now.month  # 1-indexed

        # Guard: advance at most 12 hops to avoid infinite loops
        for _ in range(12):
            display = menu_month.display_month  # 1-indexed
            if (menu_month.year, display) >= (current_year, current_month):
                return menu_month

            next_id = menu_month.next_month_id
            if not next_id:
                self.log(
                    f"'{school_name}' menu is {display}/{menu_month.year} "
                    f"but no nextMonthPublished available to advance to "
                    f"{current_month}/{current_year}",
                    level="WARNING",
                )
                return menu_month

            self.log(
                f"'{school_name}' menu is {display}/{menu_month.year}, "
                f"advancing to next month (id={next_id})",
                level="INFO",
            )
            menu_month = await self._client.fetch_menu(next_id)

        return menu_month

    @staticmethod
    def _build_school_dict(name: str, menu_month: MenuMonth) -> Dict[str, Any]:
        """Build a school dict for the sensor attributes from a MenuMonth.

        Each item gets a ``role`` of ``"option"`` or ``"includes"``:

        - Items whose lowercased name appears on >= 75% of menu days
          are tagged ``"includes"`` (e.g. "Chilled Fruit", "Milk Choice").
        - Items starting with "OR " / "or " get the prefix stripped and
          are tagged ``"option"``.
        - Everything else is ``"option"``.
        """
        # 1. Count how many days each item name appears on
        days_with_items = [d for d in menu_month.days if d.items]
        total_days = len(days_with_items)

        name_day_count: Dict[str, int] = {}
        for menu_day in days_with_items:
            seen: set = set()
            for item in menu_day.items:
                low = item.name.strip().lower()
                if low and low not in seen:
                    name_day_count[low] = name_day_count.get(low, 0) + 1
                    seen.add(low)

        # 2. Items on >= 75% of days → includes
        threshold = max(1, int(total_days * 0.75))
        includes_names = {
            n for n, count in name_day_count.items() if count >= threshold
        }

        # 3. Build days with classified items
        import re
        or_prefix_re = re.compile(r"^or\s+", re.IGNORECASE)

        days = []
        for menu_day in menu_month.days:
            items = []
            for item in menu_day.items:
                raw_name = item.name.strip()
                low = raw_name.lower()

                if low in includes_names:
                    items.append({"name": raw_name, "role": "includes"})
                else:
                    # Strip "OR " prefix for cleaner display
                    cleaned = or_prefix_re.sub("", raw_name)
                    items.append({"name": cleaned, "role": "option"})

            # Per-day month may be None for notice days; fall back to
            # the parent MenuMonth values.
            day_month = (
                menu_day.month + 1
                if menu_day.month is not None
                else menu_month.display_month
            )
            day_year = menu_day.year or menu_month.year
            day_dict: Dict[str, Any] = {
                "day": menu_day.day,
                "month": day_month,
                "year": day_year,
                "items": items,
            }
            if menu_day.notice:
                day_dict["notice"] = menu_day.notice
            days.append(day_dict)

        return {
            "name": name,
            "month": menu_month.display_month,  # 1-indexed for display
            "year": menu_month.year,
            "days": days,
            "prev_month_id": menu_month.previous_month_id,
            "next_month_id": menu_month.next_month_id,
        }

    # ------------------------------------------------------------------
    # Sensor publication
    # ------------------------------------------------------------------

    def _publish_sensor(
        self,
        schools: List[Dict[str, Any]],
        state: Optional[str] = None,
    ) -> None:
        """Publish (or update) sensor.school_lunch_menu."""
        # Refresh callers set the outcome explicitly. Browse callers only
        # republish it, even if they add a school that was previously absent.
        if state is not None:
            self._refresh_state = state
        state = self._refresh_state
        attrs = {
            "schools": schools,
            "show_tomorrow_after": self._show_tomorrow_after,
            "last_updated": datetime.datetime.now().isoformat(timespec="seconds"),
            "friendly_name": "School Lunch Menu",
            "icon": "mdi:silverware-fork-knife",
        }
        self.log(
            f"Publishing sensor: state={state}, schools={len(schools)}",
            level="DEBUG",
        )
        self.set_state(SENSOR_ENTITY_ID, state=state, attributes=attrs)

    # ------------------------------------------------------------------
    # Daily fetch schedule
    # ------------------------------------------------------------------

    def _daily_fetch(self, kwargs: Any) -> None:
        """Scheduled callback at 5 AM — triggers async menu refresh."""
        self.log("Daily menu fetch starting", level="INFO")
        self.create_task(self._do_daily_fetch())

    async def _do_daily_fetch(self) -> None:
        """Re-resolve IDs then fetch all menus.

        The download ID redirect always points to the currently active month,
        so re-resolving picks up a new month when the school publishes it
        (e.g. April's menu appearing on April 1st).
        """
        try:
            await self._resolve_menu_ids()
        except Exception as exc:
            self.log(
                f"Daily ID re-resolution failed: {exc!r} — "
                f"using previously resolved IDs",
                level="WARNING",
            )

        try:
            new_data = await self._fetch_all_menus()
        except Exception as exc:
            self.log(
                f"Daily fetch failed entirely: {exc!r}",
                level="ERROR",
            )
            self._school_data = [dict(s, fetch_status="stale") for s in self._school_data]
            self._publish_sensor(self._school_data, state="error")
            return

        if not new_data:
            self.log(
                "Daily fetch returned no data for any school",
                level="ERROR",
            )
            self._school_data = [dict(s, fetch_status="stale") for s in self._school_data]
            self._publish_sensor(self._school_data, state="error")
            return

        # Merge: use new data for schools that fetched OK, keep stale for failures
        merged = self._merge_school_data(self._school_data, new_data)
        self._school_data = merged

        self.log(
            f"Daily fetch complete: {len(new_data)} schools updated",
            level="INFO",
        )
        self._publish_sensor(self._school_data, state="ok")

    def _merge_school_data(
        self,
        old: List[Dict[str, Any]],
        new: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """Merge new school data into old, preserving stale entries for failures."""
        new_by_name = {s["name"]: s for s in new}
        old_by_name = {s["name"]: s for s in old}

        # Build merged list: new data takes precedence, old kept for missing
        merged = []
        for name in self._resolved_menus:
            if name in new_by_name:
                merged.append(new_by_name[name])
            elif name in old_by_name:
                self.log(
                    f"Using stale data for '{name}' (fetch failed)",
                    level="WARNING",
                )
                # Copy instead of mutating an already published snapshot;
                # retain its last successful fetch time, if one is known.
                merged.append(dict(old_by_name[name], fetch_status="stale"))
        return merged

    # ------------------------------------------------------------------
    # Command handler
    # ------------------------------------------------------------------

    def _on_command(self, event_name: str, data: dict, kwargs: Any) -> None:
        """Route commands dispatched by the relay script."""
        cmd = data.get("command")
        raw = data.get("payload", "{}")
        try:
            payload = json.loads(raw) if isinstance(raw, str) else (raw or {})
        except (json.JSONDecodeError, TypeError):
            self.log(f"Invalid command payload: {raw!r}", level="WARNING")
            return

        self.log(f"Received command: {cmd}", level="DEBUG")

        if cmd == "select_schools":
            self._handle_select_schools(payload)
        elif cmd == "fetch_month":
            self._handle_fetch_month(payload)
        else:
            self.log(f"Unknown command: {cmd!r}", level="WARNING")

    def _handle_select_schools(self, payload: dict) -> None:
        """Update the selected-schools input_text entity."""
        schools = payload.get("schools", [])
        if not schools:
            self.log(
                "select_schools command rejected: must select at least 1 school",
                level="WARNING",
            )
            return

        value = json.dumps(schools)
        self.call_service(
            "input_text/set_value",
            entity_id=SELECTION_ENTITY_ID,
            value=value,
        )
        self.log(
            f"Selected schools updated: {schools}",
            level="INFO",
        )

    def _handle_fetch_month(self, payload: dict) -> None:
        """Fetch a specific month for a school and update the sensor."""
        school_name = payload.get("school", "")
        menu_id = payload.get("menu_id", "")

        if not school_name or not menu_id:
            self.log(
                f"fetch_month command missing school/menu_id: {payload!r}",
                level="WARNING",
            )
            return

        self.log(
            f"Fetching month for '{school_name}', menu_id={menu_id}",
            level="DEBUG",
        )
        self.create_task(self._do_fetch_month(school_name, menu_id))

    async def _do_fetch_month(self, school_name: str, menu_id: str) -> None:
        """Async: fetch a specific month and merge it into the sensor.

        The browsed month drives the school's top-level ``month``/``year``/
        ``prev_month_id``/``next_month_id`` (the detail card's calendar tab),
        but the days of the months the last refresh published (normally the
        current and next month) are kept alongside it so today's and
        tomorrow's lunch stay findable.
        """
        try:
            # Waits behind any other client use (a refresh, an earlier tap).
            async with self._client_lock, self._client:
                menu_month = await self._client.fetch_menu(menu_id)
            school_dict = self._build_school_dict(school_name, menu_month)
        except Exception as exc:
            self.log(
                f"Failed to fetch month for '{school_name}' "
                f"(menu_id={menu_id}): {exc!r}",
                level="WARNING",
            )
            return

        # Merge into (or add) this school's entry. Read _school_data only now,
        # after the lock: a refresh fetch that held it has already stored and
        # published its data (no await between its release and the publish),
        # so the browse merges into that result; a refresh fetch still to
        # come replaces the entry anyway. No await from here to the publish.
        existing = next(
            (s for s in self._school_data if s["name"] == school_name), None,
        )
        if existing is None:
            # Browsing one month can't establish freshness for this school,
            # even when another school made the aggregate sensor report ok.
            school_dict["fetch_status"] = "stale"
            self._school_data = self._school_data + [school_dict]
            kept = 0
            window_source = "none"
        else:
            window = self._refresh_windows.get(school_name)
            window_source = "last refresh"
            if not window:
                # Never refreshed OK (e.g. first added by a browse): fall
                # back to what a refresh would load today.
                window = self._calendar_window(datetime.datetime.now())
                window_source = "calendar fallback"
            merged = self._merge_browsed_month(existing, school_dict, window)
            kept = len(merged["days"]) - len(school_dict["days"])
            self._school_data = [
                merged if s["name"] == school_name else s
                for s in self._school_data
            ]

        self._publish_sensor(self._school_data)
        self.log(
            f"Updated menu for '{school_name}': "
            f"month={menu_month.display_month}/{menu_month.year}, "
            f"{len(school_dict['days'])} browsed days + {kept} kept "
            f"(window: {window_source})",
            level="INFO",
        )

    @staticmethod
    def _merge_browsed_month(
        existing: Dict[str, Any],
        browsed: Dict[str, Any],
        window: Set[Tuple[int, int]],
    ) -> Dict[str, Any]:
        """Return ``browsed`` with the refresh window's days merged back in.

        ``window`` is the set of (year, month) the last refresh published for
        the school (normally the current and next month). Keeps the existing
        days of those months, except the browsed month's own days, which the
        fetch just replaced. Days of any other month (an earlier browse) are
        dropped, so repeated browsing never holds more than the window plus
        one browsed month. Days are sorted by date; the top-level fields stay
        the browsed month's.
        """
        browsed_month = (browsed["year"], browsed["month"])
        browsed_keys = {
            (d.get("year"), d.get("month"), d.get("day"))
            for d in browsed["days"]
        }
        kept = [
            d for d in existing.get("days") or []
            if (d.get("year"), d.get("month")) in window
            and (d.get("year"), d.get("month")) != browsed_month
            and (d.get("year"), d.get("month"), d.get("day")) not in browsed_keys
        ]
        merged = dict(browsed)
        # A single browsed month cannot certify the retained refresh window.
        for key in ("fetch_status", "last_successful_fetch"):
            if key in existing:
                merged[key] = existing[key]
        merged["days"] = sorted(
            kept + browsed["days"],
            key=lambda d: (d.get("year") or 0, d.get("month") or 0, d.get("day") or 0),
        )
        return merged
