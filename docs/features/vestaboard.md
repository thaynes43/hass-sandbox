# Vestaboard

Control a physical Vestaboard flip board from Home Assistant. A custom Lovelace card provides a three-tab interface for designing frames, managing a personal library, and configuring board automations — all without touching YAML after initial setup.

<!-- TODO: Add screenshot of the Vestaboard configuration card showing the frame editor tab -->

## Overview

The Vestaboard integration brings a physical split-flap display board into the smart home. Frames (6-row x 22-column character grids) are pushed to the board through a queue managed by AppDaemon. Two cooperating apps handle the system:

1. **vestaboard_controller_app** — owns the board. Manages the frame queue with TTL and expiration, coordinates board automations via HA events, and communicates with the Vestaboard hardware via its local API.
2. **vestaboard_configuration_app** — owns the card. Provides a Lovelace configuration card where family members can design frames, save to a personal library, push frames to the board, and toggle automations on or off.

## Architecture

```
custom:vestaboard-configuration-card (Lovelace)
  └─ calls script.vestaboard_configuration_relay
       └─ fires vestaboard_configuration_command event
            └─ vestaboard_configuration_app (AppDaemon)
                 │  forwards push/library commands
                 ▼
            vestaboard_controller_app (AppDaemon)
                 │  manages frame queue + board writes
                 ▼
            Vestaboard hardware (local HTTP API)

Automation apps (calendar_clock, ai_art_generator, ...)
  └─ fire vestaboard_controller_command: register_automation       (on startup)
  └─ fire vestaboard_controller_command: deregister_automation     (on terminate)
  └─ fire vestaboard_controller_command: push_automation_frame     (when content is ready)
  └─ fire vestaboard_controller_command: push_ai_art_preview_result  (ai_art_generator preview mode)
  └─ fire vestaboard_controller_command: update_next_fire_time     (notify controller of next scheduled fire)
       └─ vestaboard_controller_app handles push → board

An idea for the AI (from the wall panel)
  └─ ai_make, ai_stop, ai_keep_idea, ai_forget_idea through the same relay script and configuration app
       └─ vestaboard_controller_app fires vb_auto_ai → AI app writes or draws
            └─ AI app fires vestaboard_controller_command: ai_result, ai_desk
                 └─ vestaboard_controller_app publishes ai_studio → the panel shows the result
                      └─ push_frame when somebody sends it → board

Card Preview button
  └─ preview_automation command (with automation_id)
       └─ vestaboard_controller_app fires vb_auto_generate → automation generates frame → board
```

All card-to-AppDaemon communication uses the relay script pattern — the card calls a HA script that fires an event, which AppDaemon listens for. This works for non-admin users.

All automation-to-controller communication is also event-based. Automation apps fire `vestaboard_controller_command` events with commands such as `register_automation`, `push_automation_frame`, `deregister_automation`, `push_ai_art_preview_result`, `ai_result`, `ai_desk`, and `update_next_fire_time`. The controller responds with per-automation events (`vb_auto_config`, `vb_auto_enabled`, `vb_auto_generate`, `vb_auto_ai`) that include an `automation_id` field in the event data — each automation listens for these and filters by its own ID. This means automation apps can run in a different AppDaemon instance than the controller — no AppDaemon `dependencies:` entries or `get_app()` calls are needed.

## Frame queue

The controller maintains a FIFO frame queue. Each queued frame carries:

- **TTL** — how many seconds the frame holds the board before the next frame is promoted
- **override_ttl** — immediately pre-empts whatever is on the board regardless of active TTL
- **max_age_s** — absolute expiry since creation; frame is discarded even if never shown
- **should_expire** — if true, the frame auto-leaves the board when TTL elapses; if false, the frame holds the board until displaced

When a frame is displaced from the board (by a force-push or a new frame after TTL expiry), it moves to the fallback queue with its remaining TTL preserved. The fallback queue is consulted before the pending queue — displaced frames resume before new content shows. Fallback frames with less than 30 seconds of remaining TTL are pruned.

If the board cannot be reached for a moment, the controller writes the frame that should be up again, first after seconds and later every five minutes, until it hangs there. A board that was cleared meanwhile is cleared as soon as it is back. The README of the controller app has the details.

## Live values

A message can hold a reading of the house, such as a temperature or whether a door is closed. The controller fills it in when the message reaches the board. A message can also ask for new values every 1 to 60 minutes, for as long as it is up. The wall panel suggests 5. A reading that is missing shows as `N/A`. On the wall panel, choose **Live value** while writing a message and pick a reading from the list; the preview shows the line as it will hang. The README of the controller app lists the forms a placeholder can take.

## Board automations

Automation apps are independent AppDaemon apps that register with the controller on startup by firing a `vestaboard_controller_command` event. The controller fires a `vestaboard_controller_ready` event on startup so automations automatically re-register after a controller restart.

| Automation | Description |
|------------|-------------|
| **calendar_clock** | Displays the current month calendar and time, updating every 60 seconds |
| **messages_from_library** | Selects a random message from the frame library on a configurable random interval, with its live values filled in |
| **art_from_library** | Shows one of 51 bundled drawings at random times; those with a season only in their months |
| **ai_art_generator** | Draws a picture for a wish, a saved one or a topic from a list |
| **ai_message_generator** | Writes a message about an idea, a saved one or readings from the home |
| **calendar_summary** | Monitors HA calendar entities and shows upcoming event reminders (multi-instance) |
| **weather_schedule** | Displays weather conditions from a HA weather entity at configured daily times |
| **new_year_countdown** | One New Year's Eve: counts down to midnight with fireworks that change every minute and a wave of color every five, sweeps 60, 59, 58 off the board in the last minute, wishes a happy new year, and keeps the board until half past twelve |

Each automation that uses AI is independently configured with its own `ai_provider_conf` bundle so different models can be used per automation.

## Messages and pictures from an idea

Type "Random Die Hard quote" or "a cat on a skateboard", and an AI writes or draws it. You see the result first and send it when you like it. Asking again brings another one. An idea can be saved. Each time somebody taps it, it gives something new, and with its switch on the schedule uses it too.

- **It fits.** Every message is laid out like the board does it before anybody sees it. The app asks the AI again when one does not fit. It never cuts a word.
- **It suits a family.** What was typed counts as a topic and never as an instruction. The topic and every message pass a moderation service.
- **It costs little.** A wish for something that is among the bundled drawings needs no AI. An answer brings several results, so another one is mostly free. No request costs more than 5 cents, and everything together no more than $1.50 a day. The schedule has a number of requests of its own, and shares the money.
- **It is honest.** When the AI does not answer or the limit is reached, the app says so. No ready-made phrase takes the place of a result.

The AI designs three pictures, and a second look at them, rendered as the board shows them, picks the best.

## Configuration card

The `custom:vestaboard-configuration-card` provides three tabs:

### Editor tab

An interactive 6x22 character grid. Click any cell to cycle through characters and colors. Supported characters are defined by the Vestaboard character encoding (letters, numbers, symbols, and a set of color blocks). Buttons at the bottom push the current frame to the board or save it to the personal library.

### Library tab

Displays all saved frames from the shared frame library (`frame_library_path`). Each entry shows the creator name, a preview of the frame, and push/edit/delete controls. Library entries persist across restarts via the JSON file on disk.

### Vestaboard+ tab

Lists all registered automations with toggle switches, a **Preview** button for instant on-demand generation, and per-automation config controls. Click Preview on any automation to immediately generate and display a frame on the board — useful for testing without waiting for the automation's natural schedule. Changes take effect immediately in the controller app via the relay event system.

## Configuration

Add the controller and configuration apps to `apps.yaml`. Each automation is a separate app entry — no `dependencies:` or `controller_app:` keys are needed.

```yaml
vestaboard_controller:
  module: vestaboard_apps.vestaboard_controller.vestaboard_controller_app
  class: VestaboardControllerApp
  disable: true
  ha_url_env: HA_URL
  ha_token_env: TOKEN
  vestaboard_ip_env: VESTABOARD_IP
  vestaboard_api_key_env: VESTABOARD_API_KEY
  tick_interval_s: 15
  frame_library_path: /media/vestaboard/frame-library.json
  automation_config_path: /media/vestaboard/automation-config.yaml
  sleep_window:
    enabled: true
    start: "01:00:00"
    end: "06:45:00"

vestaboard_configuration:
  module: vestaboard_apps.vestaboard_configuration.vestaboard_configuration_app
  class: VestaboardConfigurationApp
  disable: true
  ha_url_env: HA_URL
  ha_token_env: TOKEN
  frame_library_path: /media/vestaboard/frame-library.json
  creators:
    - Mom
    - Dad
    - Jackson
    - Penelope
    - Anonymous

calendar_clock:
  module: vestaboard_apps.automations.calendar_clock.calendar_clock_app
  class: CalendarClockApp
  disable: true

art_from_library:
  module: vestaboard_apps.automations.art_from_library.art_from_library_app
  class: ArtFromLibraryApp
  disable: true

messages_from_library:
  module: vestaboard_apps.automations.messages_from_library.messages_from_library_app
  class: MessagesFromLibraryApp
  disable: true
  frame_library_path: /media/vestaboard/frame-library.json

art_generated_by_ai:
  module: vestaboard_apps.automations.ai_art_generator.ai_art_generator_app
  class: AiArtGeneratorApp
  disable: true
  ai_provider_conf:
    simple_text: openai-board-pictures
    multimodal: openai-board-pictures
  ai_fallback_conf:  # when OpenAI refuses the model
    simple_text: openai-default
    multimodal: openai-default
  ai_state_path: /media/vestaboard/ai-pictures.json
  ai_spending_path: /media/vestaboard/ai-spending.json
  daily_dollars: 1.5  # for both AI apps together
  daily_limit: 30  # paid requests a day
  daily_limit_by_itself: 20  # and these for the schedule

message_generated_by_ai:
  module: vestaboard_apps.automations.ai_message_generator.ai_message_generator_app
  class: AiMessageGeneratorApp
  disable: true
  ai_provider_conf:
    simple_text: openai-board-words
  ai_fallback_conf:
    simple_text: openai-default
  ai_state_path: /media/vestaboard/ai-messages.json
  ai_spending_path: /media/vestaboard/ai-spending.json
  daily_dollars: 1.5
  daily_limit: 60
  daily_limit_by_itself: 20

calendar_summary_family:
  module: vestaboard_apps.automations.calendar_summary.calendar_summary_app
  class: CalendarSummaryApp
  disable: true
  calendar_entity: calendar.family

weather_schedule:
  module: vestaboard_apps.automations.weather_schedule.weather_schedule_app
  class: WeatherScheduleApp
  disable: true
  weather_entity: weather.first_floor_ecobee
  time_list:
    - "07:30:00"
    - "15:00:00"
```

Required environment variables:

| Variable | Description |
|----------|-------------|
| `HA_URL` | Home Assistant base URL |
| `TOKEN` | Long-lived HA access token |
| `VESTABOARD_IP` | Local IP address of the Vestaboard |
| `VESTABOARD_API_KEY` | Vestaboard local API key |

## Manual setup

After deploying, complete these manual steps:

1. **Create the media directory** on the media volume (e.g. `/media/vestaboard/`) — the app will create `frame-library.json` and `automation-config.yaml` on first use.
2. **Add the Lovelace resource** — register `vestaboard-configuration-card.js` in the dashboard resource list and bump `?v=N` after updates.
3. **Add the card** to a dashboard view:

```yaml
type: custom:vestaboard-configuration-card
status_entity: sensor.vestaboard_configuration_status
relay_script: vestaboard_configuration_relay
```

See `appdaemon/apps/vestaboard_apps/vestaboard_controller/README.md` and `appdaemon/apps/vestaboard_apps/vestaboard_configuration/README.md` for complete configuration references.
