# Dashboards: two front ends, one backend

> **Applies to:** `panel/**`, `board/**`, `home-assistant/cards/**`, `home-assistant/dashboards/**`, every card `*.js`, and every AppDaemon app that publishes something a card shows.

Read this before you change a card, or an AppDaemon app that feeds one. To build something on the wall panel, continue with
`.agents/playbooks/panel-feature.md`.

## 1) The two front ends

| | Wall panel | Home Assistant dashboards |
|---|---|---|
| Source | `panel/` (Svelte client, Python gateway) | card JS beside its app in `appdaemon/apps/<app>/`, card YAML in `home-assistant/cards/`, dashboards in `home-assistant/dashboards/` |
| Who uses it | both UniFi Connect wall displays, since 24 December 2026; any browser on the home LAN can watch | phones, tablets and desktops. `unifi-connect`, the former wall dashboard, is the way back for the displays |
| Runs in | Chromium 134 on slow Android hardware, 1920 x 1080 | every browser and the Companion apps |
| Talks to | its gateway, over one WebSocket per display and a few HTTP routes. Never to Home Assistant itself | Home Assistant, as a non-admin user |
| Reaches the house by | an image and a haynes-ops pull request | copying the file into the HA pod and raising `?v=N`, or an edit in the HA UI |
| Rules | `panel/README.md`, `panel/docs/architecture.md` | `custom-card-guidelines.md`, `.agents/playbooks/ha-dashboard.md` |

The panel was built to replace the `unifi-connect` dashboard on the wall displays. It has to do everything that dashboard does.
The other dashboards stay in use, so a card that exists on both sides has to keep working on both.

## 2) AppDaemon is the backend of both

```text
Lovelace card (JS)                      Panel client (Svelte)
   │ reads            │ callService        │ WebSocket, /assets/…, /media/…
   │ hass.states      │                 Panel gateway (Python)
   │                  │                    │ subscribe_entities   │ call_service
   ▼                  ▼                    ▼                      ▼
Home Assistant:   sensor + attributes      script.<app>_relay ──► event <app>_command
                      ▲ set_state                                     │ listen_event
                  AppDaemon app (appdaemon/apps/<app>/) ◄─────────────┘
```

- **State:** an app publishes a sensor with attributes. The Lovelace card and the panel gateway read the same sensor.
- **Commands:** both call the same relay script with `command` and a JSON `payload`. The script fires `<app>_command`, and the app
  acts (`appdaemon-architecture.md` §3). The panel has no way of its own into AppDaemon.
- **Pictures:** apps put files where Home Assistant serves them under `/local/…`. The gateway fetches them there and gives a display
  an opaque address. It accepts only the exact path shapes in `art_reference.py` and `photo_reference.py`, so a new folder or file
  name in an app also needs a change there.
- **One writer.** AppDaemon owns these resources. Neither front end writes a published sensor, a library or a picture itself.

So a sensor, its attributes, a relay command and its payload are an **interface with two consumers**. Section 4 says how to change one.

## 3) What feeds each card

Paths: apps under `appdaemon/apps/`, gateway modules under `panel/gateway/panel_gateway/`, views under `panel/client/src/views/`.

### Cards with AppDaemon behind them

| Card | App | Sensor | Relay script | Lovelace card | Gateway reads / acts | Views |
|---|---|---|---|---|---|---|
| Countdown | `countdown_app` | `sensor.countdown_status` | `countdown_relay` | `countdown-card`, `countdown-config-card` | `countdown_rows.py`, `countdown_style.py` / `countdown_actions.py` | `Countdown*.svelte` |
| Notifications | `dashboard_notify` | `sensor.dashboard_notify_status` | `dashboard_notify_relay` | `dashboard-notify-card` | `connected.py`, `summaries.py` / `notice_actions.py` | `Notice*.svelte` |
| Health | `health_checks` | `sensor.health_check_status`, `input_datetime.appdaemon_heartbeat` | `health_check_relay` | `health-check-card`, `health-check-detail-card` | `checker_rows.py`, `health_words.py` / `health_actions.py` | `Health*.svelte` |
| Lunch | `school_lunch_app` | `sensor.school_lunch_menu`, `input_text.school_lunch_selected_schools` | `school_lunch_relay` | `school-lunch-card`, `school-lunch-detail-card` | `lunch_week.py`, `school_card.py` / `lunch_actions.py` | `Lunch*.svelte` |
| Schedule | `school_schedule_app` | `sensor.school_schedule` | none | `school-schedule-card`, `school-schedule-detail-card` | `schedule_glance.py`, `schedule_week.py`, `schedule_cycle.py`, `school_card.py` | `ScheduleGlance.svelte`, `SchoolDetail.svelte` |
| Movies | `media_dashboard_app` | `sensor.media_dashboard_status`, `sensor.media_dashboard_detail` | `media_dashboard_relay` | `media-dashboard-card`, `media-dashboard-detail-card` | `movie_rows.py`, `rating_logos.py` / `movie_actions.py` | `Movie*.svelte`, `Poster.svelte` |
| Photos: which photo shows | `photo_frame_viewer` | `sensor.wall_display_photo_frame_status`, `input_select.wall_display_photo_frame_image` | `wall_display_photo_frame_relay` | `photo-frame-viewer-card`, `photo-display-card` | `photo_reference.py`, `photo_frame.py` / `photo_settings.py` | `PhotoGlance.svelte`, `Photo.svelte` |
| Photos: what is fetched | `immich_fetcher` | `sensor.immich_fetcher_status` | `immich_fetcher_relay` | `immich-fetcher-card` | `photo_config.py`, `photo_form.py` / `photo_settings.py` | `PhotoSettings.svelte`, `PhotoForm.svelte` |
| Board (Vestaboard) | `vestaboard_apps` | `sensor.vestaboard_configuration_status` | `vestaboard_configuration_relay` | `vestaboard-configuration-card` | `board_status.py`, `board_frame.py`, `board_ideas.py`, `board_readings.py` / `board_actions.py` | `Board*.svelte` |

The panel has no card for the other apps: `detection_summary_app` and `detection_summary_viewer` (cards on the HA dashboards only),
`door_notify`, `laundry_notify`, `zigbee_ota`, `ha_update_metrics` and `assist_exposure_guard`.

### Cards without AppDaemon

Both front ends take these straight from Home Assistant.

| Card | Source | Gateway | Worth knowing |
|---|---|---|---|
| Rooms: lights, switches, fans, shades, scenes | HA entities | `room_*.py`, `device_controls.py` | order, names and icons repeat `home-assistant/cards/unifi-connect/dock-bar/` |
| Climate | `climate.*` | `climate_facts.py`, `climate_actions.py` | |
| Locks, garage doors | `lock.*`, `cover.*` | `access_commands.py`, `entry_locks.py` | the HA dashboards ask through `input_select.*_lock_pending` and an automation in `home-assistant/automations/wall-display/`. The panel calls the lock itself and shows both |
| Cameras | `camera.*` | `camera_*.py`, `wall_codec.py` | the gateway makes one picture of nine for the camera wall |
| Music | `media_player.*` | `music_actions.py`, `media_track.py` | Music Assistant opens in a frame of its own |
| Weather | `weather.*` | `forecast.py`, `weather_home.py`, `weather_sky.py` | |
| Calendar | `calendar.*` | `calendar_feed.py`, `calendar_layout.py`, `calendar_actions.py` | `calendar_from_schedule_app` fills one of the calendars |
| Kitchen timers | helpers and `script.kitchen_timer_relay` in `home-assistant/scripts/kitchen-timer/` | `timer_actions.py` | a relay script, but Home Assistant does the work. See `agent-docs/kitchen-connect-display.md` |

### The board program (`board/`)

`board/` is a program of its own that is to take over the Vestaboard from `vestaboard_apps`. As of 29 December 2026 it runs beside
AppDaemon as a silent test: it reads Home Assistant, decides what it would show, and writes to no real board. **AppDaemon stays the only
writer until the owner approves the switch** (OP1512). The panel already has the second way (`board_keeper.py`, `board_orders.py`,
`board_told.py`). It is off as long as `PANEL_BOARD_URL` is not set. Until the switch, a new Vestaboard function for people belongs into
`vestaboard_apps`, and one about what hangs when belongs into `board/`.

## 4) Where a change belongs

| You want to | Change |
|---|---|
| show a value that no sensor has yet | the AppDaemon app first, then each front end |
| show a published value on the panel | the gateway module of that card, then its view |
| add a button that makes an app do something | a relay command in the app, then both cards. No new script and no second event |
| fetch from an outside service, or call an AI | `appdaemon/providers/` and an app. Never the gateway, never card JS |
| control a device of the house | no app: `callService` on the HA side, a granted action on the panel |
| change words, order or layout on one front end | that front end only |

**Changing a sensor or a relay command.** AppDaemon, the gateway and the card files are installed at different times, and each can go
back alone. So every pair of versions has to work:

1. Add, do not rename. A new attribute or command comes beside the old one.
2. Install the publisher first. Consumers treat a missing attribute as "not known" and not as an error.
3. Remove the old one only after both front ends have been installed without it.
4. Search both sides before you call a change safe: `git grep -n '<sensor or attribute>' -- appdaemon panel board home-assistant`.

A relay call that succeeds proves only that the script ran. Whether the app acted shows in the sensor it publishes next. Both front
ends have to wait for that before they say "done".

## 5) Traps between the two sides

- **A new or renamed health checker breaks the panel's tests.** The panel knows the checkers from a fixed table
  (`checker_rows.py`), and a test compares it with `apps-prod.yaml`. Panel CI does not run for that file. The next panel pull request
  fails instead. Follow the AppDaemon change with the row in the panel at once.
- **More panel tests read files of the other side:** `apps-prod.yaml`, the checkers in `health_checks/checker_apps/`,
  `school_schedule_app.py`, `countdown_app.py`, most of `vestaboard_apps/`, `kitchen-timer-card.js`, and card YAML in
  `home-assistant/cards/unifi-connect/` and `wall-display/`. Panel CI starts only for some of them (`paths` in
  `.github/workflows/panel-ci.yml`). If you change one, run the panel's tests yourself:

  ```bash
  cd panel/gateway && uv sync --locked && uv run --locked pytest -q
  cd panel/client && npm ci --no-audit --no-fund && npm test
  ```

- **`panel` is not a required check on `main`.** GitHub lets you merge while Panel CI or Board CI is red. Look at them yourself.
- **One side per pull request.** AppDaemon has the root `VERSION`, the panel has `panel/VERSION`. A feature on both sides is an AppDaemon
  pull request, its rollout, then a panel pull request.
- **An AppDaemon restart is visible on the walls.** The Vestaboard queue starts empty, and the overall health state reads `unknown` for 30 to
  35 minutes by design. A restart of Home Assistant starts every app anew as well, and the published sensors are gone until then.
- **A panel rollout reloads both wall displays.** One of them rings the kitchen timers.

## 6) What stays out of this repository

It is public. Which entity stands in which room, which display may control what, the addresses of the displays and the plan of the
board program are encrypted in haynes-ops (`kubernetes/main/apps/flux-system/panel-private-config/`). Never put these, names of people,
calendar entries, school names, camera pictures or screenshots of the live dashboards into code, tests, pull requests or the tracker.
Tests use invented names.
