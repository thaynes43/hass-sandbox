# Art From Library

Vestaboard automation that randomly selects a pixel art frame from the bundled `art_library.json` file and displays it on the board. A drawing with a season is only used in its months.

## How it works

1. On `initialize()`, loads `art_library.json` from the same package directory into memory.
2. Registers with the controller by firing a `vestaboard_controller_command` event with `command="register_automation"` — no direct `get_app()` call is needed.
3. Listens for the `vestaboard_controller_ready` event so it automatically re-registers if the controller restarts.
4. After registration, the controller fires back a `vb_auto_config` event carrying the persisted UI config. The interval only starts at that point if `enabled` is true — it is never started during `initialize()`. The `enabled` flag comes from UI config, not YAML args.
5. When the timer fires, calls `generate_frame()`:
   - Picks a random entry of those that belong to the whole year or to this month.
   - Requires exactly 6 rows × 22 columns of supported integer character codes, with at least one visible character or color tile. Blank (`0`) and black (`70`) alone are visually empty on the black board. The bundled Checkerboard alternates black (`70`) and white (`69`).
   - If the library is missing, empty, or the selected entry is malformed or visually empty, logs the failure and returns the blank sentinel. Scheduled and on-demand generation skip that sentinel, preserving the current board display.
   - Returns the frame's `characters` grid.
6. The frame is pushed to the controller by firing a `vestaboard_controller_command` event with `command="push_automation_frame"`, then the next random interval is scheduled.
7. The automation can also be triggered on-demand via the controller's `generate_random_art` command, which fires a `vb_auto_generate (with automation_id in data)` event back to this app.

## Architecture

```
ArtFromLibraryApp
  → _load_library() reads art_library.json at startup
  → fire_event("vestaboard_controller_command", command="register_automation")
  → run_in(random delay) → generate_frame()
  → fire_event("vestaboard_controller_command", command="push_automation_frame")
  → _start_random_interval() → _notify_next_fire_time()
  → fire_event("vestaboard_controller_command", command="update_next_fire_time")  ← schedules NEXT interval
  → VestaboardControllerApp handles push → FrameQueue → VestaboardClient

On-demand:
  vestaboard_controller_command: generate_random_art
  → VestaboardControllerApp._handle_generate_by_type()
  → fires vb_auto_generate (with automation_id in data)
  → ArtFromLibraryApp._on_generate_event() → generate_frame() → push_frame()
```

## Dependencies

- `providers.vestaboard.character_encoding` — dimensions, supported character/color codes, `blank_grid` sentinel
- `vestaboard_apps._shared.base.VestaboardAutomation` — controller registration and frame push API
- `vestaboard_apps._shared.drawings` — reads the library, and finds the drawing that a wish names for the AI Art Generator
- `art_library.json` — bundled pixel art frames (in the same package directory)

## The library

51 drawings, all made for this board. An entry looks like the picture, so it can be drawn in a text editor:

```json
{
  "name": "Bunny",
  "words": ["rabbit", "bunny rabbit", "easter bunny"],
  "months": [3, 4],
  "rows": ["...", "six rows of 22 letters"]
}
```

- `rows`: `R O Y G B V W` are the color tiles, `K` is black and `.` is a blank flap. A flap is 1.7 times as tall as wide, so a circle is 10 letters wide and 6 rows tall.
- `words`: other names for the same thing. Only true ones: whoever asks for a horse must not get the unicorn.
- `months`: when it has a season.

`appdaemon/tests/test_vestaboard_ai_words_pictures.py` checks that every entry can be drawn and that no name is used twice.

## Self-provisioned entities

None. The controller provisions all shared entities.

## Config reference

### YAML config keys

| Key | Required | Default | Description |
|-----|----------|---------|-------------|
| `module` | Yes | — | `vestaboard_apps.automations.art_from_library.art_from_library_app` |
| `class` | Yes | — | `ArtFromLibraryApp` |

### UI-editable config (stored in controller's `automation_config_path`)

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `false` | Whether the automation fires on its random interval |
| `ttl_minutes` | int | `10` | How long to display the frame before yielding |
| `should_expire` | bool | `true` | If `true`, frame is dropped after TTL rather than added to fallback |
| `frequency_min_minutes` | int | `60` | Minimum minutes between random fires |
| `frequency_max_minutes` | int | `240` | Maximum minutes between random fires |
| `min_stars` | int | `2` | Minimum star rating filter — defined in config schema but not yet implemented. `generate_frame()` selects via `random.choice()` with no filtering; this field is a placeholder for future use. |

### YAML example

```yaml
art_from_library:
  module: vestaboard_apps.automations.art_from_library.art_from_library_app
  class: ArtFromLibraryApp
  disable: true
```

## Manual setup required

None. The `art_library.json` file is bundled with the app and loaded at startup.

## Upstream/downstream dependencies

- **Upstream**: `vestaboard_controller` — must be running and listening for events before this app starts. Registration happens via HA events; no AppDaemon `dependencies:` entry is needed. The app also listens for `vestaboard_controller_ready` and re-registers automatically if the controller restarts.
- **Downstream**: None.
