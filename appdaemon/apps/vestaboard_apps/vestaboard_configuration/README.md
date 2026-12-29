# Vestaboard Configuration

Configuration bridge between the Lovelace card and the Vestaboard controller app. Manages the frame library (CRUD for saved messages and art), mirrors controller status into its own sensor, and forwards push and automation commands to the controller.

## How it works

1. On startup provisions `script.vestaboard_configuration_relay` and `input_select.vestaboard_creator` in HA.
2. Loads the `FrameLibrary` from `frame_library_path`. Seeds a "Hello World" frame if the library is empty.
3. Listens for `vestaboard_configuration_command` events from the relay script.
4. Listens for state changes on `sensor.vestaboard_controller_status` and mirrors those attributes into `sensor.vestaboard_configuration_status` so the card only needs to watch a single sensor. `current_frame_id` names the message on the board: every message sent through the controller has a new one, and keeps it when its live values change. A board that shows none of them, after a clear or when another app wrote to it, always has the ID `external`, so two such messages in a row cannot be told apart by it.
5. Routes commands: library mutations (save/update/delete/move frames) are handled locally; push and automation commands are forwarded to the controller via `fire_event(vestaboard_controller_command)`.

## Architecture

```
Lovelace card
  → hass.callService("script", "vestaboard_configuration_relay", {command, payload})
  → vestaboard_configuration_command event
  → VestaboardConfigurationApp._on_command()
      ├─ Library commands (save_frame, update_frame, delete_frame, move_frame, quick_save_art, save_art_to_library)
      │   → FrameLibrary (local JSON file)
      │   → _publish_status() → sensor.vestaboard_configuration_status
      └─ Forward commands (push_frame, push_library_frame, toggle_automation, set_automation_config,
                           preview_automation, generate_art, generate_ai_message, clear_art_preview,
                           ai_make, ai_stop, ai_keep_idea, ai_forget_idea)
          → fire_event(vestaboard_controller_command)
          → VestaboardControllerApp

sensor.vestaboard_controller_status (state changes)
  → VestaboardConfigurationApp._on_controller_status()
  → _publish_status() → sensor.vestaboard_configuration_status
```

## The frame library file

The library is saved in `frame_library_path`, with the version before as `.bak`. What the app does with it at a start:

| What it finds | What it does |
|---|---|
| `/media` does not answer, or answers with an error | Logs one warning, waits, and starts by itself with the saved library. It writes nothing before. Changes from the card are kept and saved afterwards, each of them: "save art" pressed three times makes three frames. A frame is pushed only when the request is younger than two minutes. |
| Neither file | Starts a new library with one example frame |
| No library, but a `.bak` | Restores the library from it |
| A library that cannot be understood, and a good `.bak` | Restores the library from it and keeps the other file as `.damaged`. If nothing can be written there (read-only, no permission, full), it shows the frames of the `.bak` and saves nothing until somebody repairs the file. After any other error it tries again |
| A file that cannot be understood, and no good one | Shows only the example frame and saves nothing until somebody repairs the file |

## Associated card

`vestaboard-configuration-card.js` — Lovelace card that provides the full management UI: frame editor, library browser, automation controls, and AI art generation.

## Dependencies

- `providers.ha_provisioner` — HA entity provisioning
- `providers.secrets` — env var secret resolution
- `vestaboard_apps.vestaboard_configuration.frame_library` — frame library CRUD
- `providers.vestaboard.character_encoding` — used for seeding the Hello World frame

## Self-provisioned entities

| Entity | Type | Purpose |
|--------|------|---------|
| `script.vestaboard_configuration_relay` | Script | Relay for card commands; fires `vestaboard_configuration_command` event |
| `input_select.vestaboard_creator` | Helper | Dropdown of available creator names shown in the card |
| `sensor.vestaboard_configuration_status` | Sensor (via `set_state`) | Merged status: library contents, queue state, automation list, AI art preview, and `ai_studio` (see the controller's README). `ai_studio` is null with a controller older than 1.33.0. `current_frame_write` is the controller's `displayed_write` (`written`, `trying` or `asleep`), null with one older than 1.33.1 |

## Supported commands (via relay script)

| Command | Payload fields | Description |
|---------|---------------|-------------|
| `save_frame` | `frame`, `name`, `creator`, `rating`, `category`, `template`, `refresh_interval_minutes` | Save a new frame to the library (optionally with a template for live HA data) |
| `update_frame` | `frame_id`, any mutable fields | Update metadata or characters of an existing frame |
| `delete_frame` | `frame_id` | Remove a frame from the library |
| `move_frame` | `frame_id`, `category` | Move a frame between categories (`message` / `art`) |
| `quick_save_art` | `frame`, `name`, `creator` | Save AI-generated art with backend-generated defaults |
| `save_art_to_library` | `frame`, `name`, `creator` | Save AI art as a named library frame |
| `push_frame` | `frame`, `ttl_minutes`, `should_expire`, `template`, `refresh_interval_minutes`, `own_time` | Push a frame directly to the board (forwarded to controller, template resolved by controller). A frame that replaces another one sent by hand ends when that one would have ended. With `own_time: true` it has its whole time |
| `push_library_frame` | `frame_id`, `ttl_minutes`, `respect_ttl`, `own_time` | Resolve frame by ID from the local library, then forward as `push_frame` to the controller |
| `toggle_automation` | `automation_id`, `enabled` | Enable or disable a board automation; translated to `activate_automation` or `deactivate_automation` before forwarding to the controller |
| `set_automation_config` | `automation_id`, `config` | Update an automation's UI config (forwarded to controller) |
| `generate_art` | `subject` | Generate AI art preview without pushing to board (forwarded to controller as `generate_ai_art_preview`) |
| `generate_ai_message` | — | Generate an AI message and push to board (forwarded to controller). When the AI fails, the board stays as it is |
| `clear_art_preview` | — | Clear the AI art preview (forwarded to controller as `clear_ai_art_preview`) |
| `ai_make` | `kind` (`message` or `picture`), `idea`, `request_id` | Have the AI make something for an idea. The result waits in `ai_studio` and is not sent (forwarded to controller) |
| `ai_stop` | `kind`, `request_id` | Nobody waits for this request any more (forwarded to controller) |
| `ai_keep_idea` | `kind`, `idea`, `by_itself` (optional) | Save an idea, or change whether the schedule uses it (forwarded to controller) |
| `ai_forget_idea` | `kind`, `idea` | Remove a saved idea (forwarded to controller) |
| `preview_automation` | `automation_id` | Instantly generate and push a frame from any automation (forwarded to controller) |
| `add_creator` | `name` | Add a new name to the creators list and update `input_select.vestaboard_creator` |
| `refresh_status` | — | Re-publish the configuration status sensor |

## Config reference

| Key | Required | Default | Description |
|-----|----------|---------|-------------|
| `ha_url_env` | Yes | — | Env var name holding the HA base URL |
| `ha_token_env` | Yes | — | Env var name holding the HA long-lived access token |
| `frame_library_path` | No | `/media/vestaboard/frame-library.json` | Filesystem path for the frame library JSON file |
| `creators` | No | `["Mom", "Tom", "Jackson", "Penelope", "Anonymous"]` | Initial list of creator names for the `input_select` |

### YAML example

```yaml
vestaboard_configuration:
  module: vestaboard_apps.vestaboard_configuration.vestaboard_configuration_app
  class: VestaboardConfigurationApp
  disable: true
  dependencies:
    - vestaboard_controller
  ha_url_env: HA_URL
  ha_token_env: TOKEN
  frame_library_path: /media/vestaboard/frame-library.json
  creators:
    - Mom
    - Dad
    - Jackson
    - Penelope
    - Anonymous
```

## Manual setup required

- Ensure `frame_library_path` directory exists and is writable by the AppDaemon container (same directory as used by the controller).
- Add the Lovelace resource for `vestaboard-configuration-card.js` and bump `?v=N` after updates.
- The card must be placed on a dashboard and pointed at `sensor.vestaboard_configuration_status`.

## Upstream/downstream dependencies

- **Upstream**: `vestaboard_controller` — this app reads `sensor.vestaboard_controller_status` and forwards push/automation commands to the controller via `fire_event("vestaboard_controller_command")`. AppDaemon `dependencies: [vestaboard_controller]` is declared so the controller starts before this app.
- **Downstream**: None — this app is the leaf node for the user-facing configuration UI.
