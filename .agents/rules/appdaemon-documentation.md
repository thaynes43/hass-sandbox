# AppDaemon documentation standards

> **Applies to:** `appdaemon/**`

Every app and provider package must have a README.md. This rule defines what goes in each README and maintains a map of all documentation in the project.

## README requirements by location

### App READMEs (`appdaemon/apps/<app_name>/README.md`)

Every app directory must have a README.md covering:

1. **What the app does** — 1-2 sentence summary
2. **How it works** — high-level flow (numbered steps)
3. **Dependencies** — providers and other shared libraries used
4. **Self-provisioned entities** — table of HA entities created on startup (entity ID pattern, type, purpose)
5. **Associated card** — JS card filename if the app has a Lovelace card. What the wall panel shows of it is in `dashboards.md` §3
6. **Config reference** — required and optional config keys with defaults (from apps.yaml)
7. **Manual setup required** — anything the provisioner cannot create (shell commands, `local_file` cameras, directories, Lovelace resources)
8. **Upstream/downstream dependencies** — other apps this app depends on or that depend on it

All apps should live in a package directory (e.g. `appdaemon/apps/door_notify/door_notify.py`) rather than as standalone files in `apps/`. This keeps the layout consistent and ensures every app has a place for its README.

### Provider READMEs

**Interface-level README** (`appdaemon/providers/<provider_group>/README.md`):
- What the provider group does
- The protocol/interface contracts
- Table of implementations with capability summary
- Links to per-implementation READMEs

**Per-implementation README** (`appdaemon/providers/<provider_group>/<impl>/README.md`):
- What this specific implementation does
- Supported capabilities
- Current limitations
- Default models/settings
- Dependencies

### Documentation site (`docs/`)

The `docs/` directory is a **mkdocs-material** static site (built with `mkdocs serve` / `mkdocs build`). This is the human-facing documentation published to GitHub Pages. Content here should be polished and reader-friendly.

- `mkdocs.yml` at the repo root defines site structure and navigation
- Add new pages to `docs/` and update the `nav:` section in `mkdocs.yml`
- Build locally: `mkdocs serve` (from repo root with venv active)
- Deploy: `mkdocs gh-deploy`

### Agent-facing reference docs (`agent-docs/`)

Internal reference material for agents and developers — roadmaps, setup guides, button mappings. Not published to the doc site.

## Documentation map

Which app feeds which card, on the Lovelace dashboards and on the wall panel, is in `dashboards.md` §3. Update that table when an app gets, loses or
renames a card, a published sensor or a relay script.

Update this map when adding new apps, providers, or docs. Agents creating new apps or providers must add the README to this map.

### Apps

| App | README | Description |
|-----|--------|-------------|
| `detection_summary_app` | `appdaemon/apps/detection_summary_app/README.md` | Motion-triggered detection pipeline: capture, score, publish |
| `detection_summary_viewer` | `appdaemon/apps/detection_summary_viewer/README.md` | Dashboard viewer for detection summary bundles |
| `immich_fetcher` | `appdaemon/apps/immich_fetcher/README.md` | Periodic photo fetching from Immich |
| `photo_frame_viewer` | `appdaemon/apps/photo_frame_viewer/README.md` | Photo slideshow on Lovelace dashboards |
| `door_notify` | `appdaemon/apps/door_notify/README.md` | Door open/close push notifications with optional AI attachment |
| `laundry_notify` | `appdaemon/apps/laundry_notify/README.md` | Washer/dryer completion pushes (combined when both run) and wet-clothes reminder |
| `calendar_from_schedule_app` | `appdaemon/apps/calendar_from_schedule_app/README.md` | Sync YAML maintenance schedules to HA local calendar |
| `dashboard_notify` | `appdaemon/apps/dashboard_notify/README.md` | AI-generated notification carousel for wall displays |
| `school_lunch_app` | `appdaemon/apps/school_lunch_app/README.md` | Fetch daily school lunch menus and publish to HA sensor |
| `school_schedule_app` | `appdaemon/apps/school_schedule_app/README.md` | Six-day rotation + per-day class icons from the school calendar and PowerSchool |
| `vestaboard_controller` | `appdaemon/apps/vestaboard_apps/vestaboard_controller/README.md` | Vestaboard board controller with FIFO frame queue and dynamic automation registration |
| `vestaboard_configuration` | `appdaemon/apps/vestaboard_apps/vestaboard_configuration/README.md` | Vestaboard configuration bridge: frame library CRUD, card ↔ controller communication |
| `calendar_clock` | `appdaemon/apps/vestaboard_apps/automations/calendar_clock/README.md` | Calendar grid + clock display, updated every 60 seconds |
| `calendar_summary` | `appdaemon/apps/vestaboard_apps/automations/calendar_summary/README.md` | Upcoming HA calendar events with countdown (multi-instance) |
| `messages_from_library` | `appdaemon/apps/vestaboard_apps/automations/messages_from_library/README.md` | Random messages from frame library with curated fallback |
| `art_from_library` | `appdaemon/apps/vestaboard_apps/automations/art_from_library/README.md` | Random drawing from the bundled art_library.json, by season |
| `ai_art_generator` | `appdaemon/apps/vestaboard_apps/automations/ai_art_generator/README.md` | Pictures from a wish: a bundled drawing, or three AI designs of which a second look picks the best |
| `ai_message_generator` | `appdaemon/apps/vestaboard_apps/automations/ai_message_generator/README.md` | Messages from an idea, a saved one or readings, laid out and checked before anybody sees them |
| `weather_schedule` | `appdaemon/apps/vestaboard_apps/automations/weather_schedule/README.md` | Weather summary displayed on a daily schedule |
| `new_year_countdown` | `appdaemon/apps/vestaboard_apps/automations/new_year_countdown/README.md` | One New Year's Eve: counts down to midnight and holds the board until 00:30 |
| `health_checks` | `appdaemon/apps/health_checks/README.md` | System health monitoring: controller + network protocol checkers + dashboard cards |
| `media_dashboard_app` | `appdaemon/apps/media_dashboard_app/README.md` | Media dashboard: Plex new arrivals, in-theaters, coming-soon with showtimes and thumbs up/down |
| `countdown_app` | `appdaemon/apps/countdown_app/README.md` | Multiple countdowns with AI-generated backgrounds, auto-rotation, text styling |
| `zigbee_ota` | `appdaemon/apps/zigbee_ota/README.md` | Sequential OTA firmware rollout across every Zigbee2MQTT device, one at a time, with offline-device retry |
| `assist_exposure_guard` | `appdaemon/apps/assist_exposure_guard/README.md` | Enforces the Assist (voice assistant) exposure deny list: un-exposes locks/garage covers/scripts and notifies |
| `ha_update_metrics` | `appdaemon/apps/ha_update_metrics/README.md` | Waiting updates, backup age, dead Z-Wave nodes, Zigbee firmware queue and ESPHome versions as Prometheus metrics (reads only) |

### Providers

| Provider | README | Description |
|----------|--------|-------------|
| `ai_providers` (interface) | `appdaemon/providers/ai_providers/README.md` | LLM + image generation provider layer |
| `ai_providers/openai` | `appdaemon/providers/ai_providers/openai/README.md` | OpenAI adapter (text, multimodal, image, moderation) |
| `ai_providers/gemini` | `appdaemon/providers/ai_providers/gemini/README.md` | Google Gemini adapter (text, multimodal, image) |
| `ai_providers/ollama` | `appdaemon/providers/ai_providers/ollama/README.md` | Ollama local adapter (text, multimodal); `_request_gate.py` keeps one AppDaemon request in flight per endpoint, process-wide, with a bounded queue wait |
| `ai_providers/comfyui` | `appdaemon/providers/ai_providers/comfyui/README.md` | ComfyUI local adapter (image): named workflow registry (`workflow_registry.yaml` + `workflow_registry.py`), selected by name in AppDaemon config (bundle default or per-app `image_workflow`), validated at startup |
| `ha_provisioner` | `appdaemon/providers/ha_provisioner/README.md` | Idempotent HA entity provisioning (scripts, helpers) + `HaAdminClient` (config-entry reload, template rendering) + `AssistExposureClient` (voice-assistant exposure list read/write + entity-registry platforms) + `HaDirectClient` (states and service calls straight from Home Assistant, with a time limit) + `local_file_status` / `local_file_exists` (unauthenticated `/local/...` probe: HTTP status, or a plain 200 check) |
| `health_probes` | `appdaemon/providers/health_probes/README.md` | HTTP status/reachability probes used by health checkers through shared compatibility exports |
| `alertmanager` | `appdaemon/providers/alertmanager/README.md` | Minimal Prometheus Alertmanager v2 client (post/refresh/resolve alerts) |
| `prometheus` | `appdaemon/providers/prometheus/README.md` | Read-only Prometheus query client: raw samples with their own times |
| `metrics` | `appdaemon/providers/metrics/README.md` | Prometheus exporter for the health-check controller (`HealthMetrics`: snapshot gauges, repair events, checker-supplied metrics, per-checker series removal), also used by `ha_update_metrics` |
| `photo_providers` | `appdaemon/providers/photo_providers/README.md` | Photo source abstraction (Immich implementation) |
| `file_worker` | none, see "No file calls in async code" in `appdaemon-coding-guidelines.md` | File calls from async code, off the event loop and with a time limit |
| `late_start` | none, see "No file calls in `initialize()`" in `appdaemon-coding-guidelines.md` | Starts an app when `/media` answers, with its saved settings, without holding up the others |
| `school_menu` | `appdaemon/providers/school_menu/README.md` | Async client for the School Nutrition and Fitness API |
| `school_schedule` | `appdaemon/providers/school_schedule/README.md` | Finalsite calendar (ICS) + PowerSchool guardian portal scrapers |
| `media_providers` | `appdaemon/providers/media_providers/README.md` | HTTP clients and fetchers for Tautulli, TMDb, SerpApi (Google showtimes) and MDbList |
| `vestaboard` | `appdaemon/providers/vestaboard/README.md` | Vestaboard local API client and character encoding |

### Repository docs (`agent-docs/`)

| Document | Description |
|----------|-------------|
| `agent-docs/appdaemon-setup.md` | AppDaemon infrastructure setup guide |
| `agent-docs/appdaemon-testing.md` | Testing strategy and conventions |
| `agent-docs/wall-display-photo-frame-viewer-setup.md` | Wall display photo frame end-to-end setup |
| `agent-docs/button-mappings.md` | Switch button mapping reference (must stay in sync with automations) |
| `agent-docs/roadmap.md` | General project roadmap |
| `agent-docs/image-view-roadmap.md` | Image viewing feature roadmap |
| `agent-docs/appdaemon-app-decoupling.md` | Event-based app decoupling pattern for split dev/prod deployment |
| `agent-docs/hue-power-on-behavior.md` | Hue startup attributes: why the HA `power_on_behavior` select is not enough, `hue_power_on_behavior: recover`, new-bulb onboarding |
| `agent-docs/shepherd-runbooks/` | Per-checker Shepherd triage runbooks (one per `checker_id`); format and sanctioned-action ladder in that directory's `README.md` |
| `agent-docs/voice-agent-prompts.md` | Live backup of the room voice-agent prompts (persona + shared block), the local Jarvis agent and the roomless Phone Assist, and the rationale for each shared rule |
| `agent-docs/voice-control-map.md` | What already controls each floor (buttons → concepts → automation ownership, holds) for the voice-exposure work |

### Root

| Document | Description |
|----------|-------------|
| `appdaemon/README.md` | AppDaemon root: deploy process, dev vs prod config |

## App dependency graph

```
immich_fetcher
  └─ fires immich_fetcher_batch_ready (album title -> photo_frame_viewer)
  └─ writes photos to disk
       └─ photo_frame_viewer (reads from same directory)
            └─ depends on: ha_provisioner (relay/picker provisioning,
               local_file_status staging probe)

detection_summary_app
  └─ depends on: ai_providers (scoring, narrative, image generation),
     ha_provisioner (summary-text helper)
  └─ ComfyUI only: the workflow is named in config (bundle `provider_options.workflow`
     or the app's `ai_provider_conf.image_workflow`) and resolved against
     providers/ai_providers/comfyui/workflow_registry at initialize(), so an
     unregistered name stops the app instead of failing at render time
  └─ Ollama only: scoring and narrative calls go one at a time per endpoint across
     every camera (providers/ai_providers/ollama/_request_gate.py), so
     external_data_parallelism threads queue; a call queued past 300 s is skipped:
     a scoring call's frame scores empty, a narrative call logs `run narrative
     failed` and the bundle publishes without one (haynes-ops#3450: HA shares
     the endpoint)
  └─ fires detection_summary/run_published event
  └─ writes bundles to shared filesystem
       └─ detection_summary_viewer (listens for events, reads filesystem)
       └─ door_notify (optional: attaches AI summary to notifications)
       └─ dashboard_notify (listens for events, copies generated images)

calendar_from_schedule_app (standalone — reads YAML, writes to HA calendar)

laundry_notify (standalone — reads LG ThinQ washer/dryer status sensors and the washer remaining-time sensor, sends mobile_app pushes)

school_lunch_app (no app dependencies — fetches school menus, publishes sensor.school_lunch_menu)
  ├─ providers/school_menu: client (School Nutrition and Fitness API)
  ├─ providers/ha_provisioner (input_text.school_lunch_selected_schools, script.school_lunch_relay)
  └─ read by: school-lunch-card, school-lunch-detail-card, and the HA voice tool
     script.voice_school_lunch (looks days up by their own day/month/year)

school_schedule_app (standalone — scrapes the school calendar + PowerSchool portal,
                     publishes sensor.school_schedule for school-schedule-card)
  └─ providers/school_schedule: day_cycle (Finalsite ICS) + powerschool (guardian portal)

vestaboard_controller (vestaboard_apps/vestaboard_controller)
  └─ controls physical Vestaboard via provider
  └─ automation apps register via HA events (vestaboard_controller_command)
  |    — no AppDaemon dependencies: entries needed
  |    — automations can run in a different AppDaemon instance
       ├─ calendar_clock            fires register_automation + push_automation_frame
       ├─ calendar_summary          fires register_automation + push_automation_frame (one instance per calendar entity)
       ├─ messages_from_library     fires register_automation + push_automation_frame + update_next_fire_time
       ├─ art_from_library          fires register_automation + push_automation_frame + update_next_fire_time
       ├─ ai_art_generator          fires register_automation + push_automation_frame + push_ai_art_preview_result + update_next_fire_time
       ├─ ai_message_generator      fires register_automation + push_automation_frame + update_next_fire_time
       ├─ weather_schedule          fires register_automation + push_automation_frame
       └─ new_year_countdown        fires register_automation + push_automation_frame (holds_until: the board is its own)
  └─ fires vestaboard_controller_ready on startup (automations re-register automatically)
  └─ fires vb_auto_ai to ai_art_generator and ai_message_generator (both on _shared/ai_maker.AiMaker), which
  |    answer with ai_result and ai_desk; published as ai_studio for the wall panel
  └─ vestaboard_configuration (reads status sensor, forwards card commands via vestaboard_controller_command event)

media_dashboard_app (standalone — fetches from Tautulli, TMDb, SerpApi; publishes sensors for compact and detail Lovelace cards)

health_check_controller (listens for health_check_command events from all checkers)
  │    — checker HTTP probes use providers/health_probes through shared/check_utils
  │    — mirrors checker health → Alertmanager (providers/alertmanager) when alertmanager_url_env set
  │    — exposes Prometheus metrics (providers/metrics) on metrics_port
  │    — registration watchdog: besides the event bus, reads AppDaemon's admin namespace
  │      (get_state(namespace="admin")) for the checker apps configured in THIS instance and
  │      their lifecycle state; restart_app()s one that has not registered (bounded doubling
  │      backoff) and publishes it as a synthetic critical checker (HealthCheckerNotRegistered,
  │      one "Registration" check) if it stays missing; voids/drops a registration whose app
  │      died or left this instance. Checkers registering from another AppDaemon are only
  │      watched as declared dependencies, never restarted or dropped
  │    — every repair-capable checker (printer, movie_room_sonos, fans, spa, shade_gateway, protect,
  │      zwave, pve04) mixes in shared/auto_repair_config.AutoRepairConfigMixin: provisions the two auto-repair
  │      helpers via ha_provisioner, reads them with the first-run guard, clamps the delay, applies card
  │      commands
  │    — the switch power-cycle checkers (repairable_device_checker, repairable_device_group_checker,
  │      spa_health_checker) share shared/switch_power_cycle.power_cycle_switch: off, wait, on +
  │      confirm it reports on; proxmox_host_checker uses its second half, turn_on_and_confirm
  ├─ cloud_checker/cloud (root dependency)
  │    └─ depended on by: cielo, lock_batteries
  ├─ app_start_checker/app_start (reads the list of waiting apps in providers/late_start, no file call)
  ├─ mqtt_broker_checker/mqtt_broker (root dependency)
  │    └─ depended on by: zigbee, basement_lights, downstairs_lights, upstairs_lights, exterior_lights
  ├─ network_protocol_checker/zigbee (depends on: mqtt_broker)
  │    └─ depended on by: basement_lights, downstairs_lights, upstairs_lights, exterior_lights, zigbee_batteries
  ├─ repairable_network_protocol_checker/zwave (root dependency; supports_repair — rate-limited ESPHome
  │    software restart of the TubesZB TCP serial bridge, max 3/24h then forces critical itself;
  │    beside that, a jammed controller gets a ping of a range extender (jam_ping.py);
  │    uses ha_provisioner for its auto-repair helpers)
  │    └─ depended on by: zwave_batteries
  ├─ mqtt_device_checker (4 instances: basement/downstairs/upstairs/exterior_lights, depends on: zigbee + mqtt_broker)
  ├─ battery_checker (6 instances: zwave/shade/lock/airthings/protect/zigbee_batteries)
  ├─ ups_checker/ups
  ├─ device_checker/vestaboard
  ├─ repairable_device_checker/printer
  ├─ repairable_device_checker/movie_room_sonos (ping only; power-cycles UniFi PDU outlet 21)
  ├─ device_group_checker/cielo (depends on: cloud)
  ├─ fan_health_checker/fans
  ├─ spa_health_checker/spa (depends on: cloud)
  ├─ temp_humidity_checker/cigar_humidity (per-sensor deps: zwave, zigbee)
  ├─ shade_gateway_checker/shade_gateway (supports_repair; cooperates with shade_batteries via
  │    shared/check_utils.is_implausible_battery_drop — not a registered dependency)
  ├─ protect_health_checker/protect (uses ha_provisioner HaAdminClient for discovery + config-entry reload)
  ├─ imagegen_health_checker/imagegen (uses ai_providers/comfyui status client)
  ├─ proxmox_host_checker/pve04 (supports_repair — cuts the power of a real server at UniFi PDU outlet
  │    switch.usp_pdu_pro_pve04 by strict rules; uses providers/prometheus for the Proxmox and Ceph
  │    metrics and ha_provisioner HaDirectClient/HaAdminClient + its own safety script in HA)
  └─ voice_health_checker/voice (Wyoming STT/TTS + phone agent loaded + local llama-server /health)

countdown_app
  └─ depends on: ai_providers (image generation), ha_provisioner (relay script provisioning)

zigbee_ota (standalone — MQTT + HASS plugins only; device identity comes
            from the HA device registry via a template render each tick)
  └─ publishes sensor.zigbee_ota_orchestrator

assist_exposure_guard (standalone — no app depends on it and it depends on no app)
  └─ depends on: providers/ha_provisioner AssistExposureClient
       (homeassistant/expose_entity{,/list} + config/entity_registry/get_entries over the
        admin WebSocket API; requires an admin token)
  └─ pure rule engine in assist_exposure_guard/rules.py (no AppDaemon imports)
  └─ listens for entity_registry_updated (debounced) + a periodic timer
  └─ publishes sensor.assist_exposure_guard + a persistent notification

ha_update_metrics (reads Home Assistant with one template render per interval)
  └─ depends on: providers/metrics (health_check_controller starts its server)
  └─ reads sensor.zigbee_ota_orchestrator (zigbee_ota)
```

## When creating a new app or provider

1. Create the README.md following the requirements above.
2. Add an entry to the documentation map in this file.
3. If the new app depends on or is depended on by other apps, update the dependency graph.
4. If the app requires cross-cutting setup documentation, add a guide to `agent-docs/`.
