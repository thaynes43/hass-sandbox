# New Vestaboard+ Automation Playbook

### When to use this

Use this playbook when adding a new automation app to the Vestaboard+ system. An automation is an independent AppDaemon app that generates frames and pushes them to the controller's queue. Examples: calendar_clock, weather_schedule, messages_from_library, ai_art_generator.

---

## Architecture overview

```
Your new automation app (hass.Hass + VestaboardAutomation)
  → register_with_controller() on startup
  → generate_frame() produces a 6×22 grid
  → push_frame() fires event to controller
  → controller manages queue, TTL, display

Controller → fires config/enabled/generate events back to your app
```

All communication is event-based — no `get_app()` references or AppDaemon `dependencies:` entries. Your automation can run in a different AppDaemon instance than the controller.

---

## Step 1: Create the automation package

Create a new directory under `appdaemon/apps/vestaboard_apps/automations/`:

```
automations/
└── your_automation/
    ├── __init__.py          # empty
    ├── your_automation_app.py
    └── README.md            # required by project standards
```

## Step 2: Implement the app class

### Skeleton

```python
"""Your automation description."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Optional

# sys.path fix — adjust parents depth for your nesting level
# automations/<name>/<file>.py → parents[4] reaches appdaemon/
sys.path.append(str(Path(__file__).resolve().parents[4]))

import hassapi as hass

from providers.vestaboard.character_encoding import text_to_grid, blank_grid
from vestaboard_apps._shared.base import VestaboardAutomation


class YourAutomationApp(hass.Hass, VestaboardAutomation):
    # --- Required class attributes ---
    automation_type = "your_automation"           # unique machine name
    display_name = "Your Automation"              # shown in Vestaboard+ UI
    display_description = "What this automation does."

    # --- Default queue behavior ---
    default_ttl_s = None          # None = use UI config ttl_minutes
    default_max_age_s = None
    default_should_expire = True  # True = auto-leave board on TTL expiry

    # --- Default UI config (seeded to config store on first registration) ---
    DEFAULT_UI_CONFIG = {
        "enabled": False,
        "ttl_minutes": 10,
        "should_expire": True,
        # Add your automation-specific config keys here
    }

    def initialize(self) -> None:
        # Register with the controller — do NOT start timers here.
        # Wait for the controller to fire back config via vb_auto_config.
        self.register_with_controller()

    def terminate(self) -> None:
        self.deregister_from_controller()

    async def generate_frame(self, **kwargs) -> list[list[int]]:
        """Generate a 6×22 character grid. Called by the base class."""
        # Build your frame here
        grid = text_to_grid("HELLO WORLD", justify="center", align="center")
        return grid

    def get_config_schema(self) -> dict:
        """Define UI-editable config fields for the Vestaboard+ card."""
        return {
            "enabled": {"type": "bool", "label": "Enabled", "default": False},
            "ttl_minutes": {"type": "int", "label": "Display Time (minutes)",
                           "min": 1, "max": 120, "default": 10},
            "should_expire": {"type": "bool", "label": "Auto-remove after TTL",
                             "default": True},
            # Add your custom fields here
        }
```

### Key rules

1. **Do NOT start timers in `initialize()`** — wait for the controller's config event. The controller fires `vb_auto_config` after registration with the persisted UI config. Start your timers in `on_config_updated()` or `set_enabled()`.

   **The settings can come more than once**, also twice in a row: the controller sends them each time the automation registers, and that is again at every start of the controller. So whatever starts a timer or a listener stops the old one first. `test_settings_that_come_twice_leave_nothing_behind` in `appdaemon/tests/test_late_start.py` checks every automation in `apps-prod.yaml`.

2. **Always call `register_with_controller()`** in `initialize()` and `deregister_from_controller()` in `terminate()`.

3. **Implement `generate_frame()`** — this is the only abstract method. Return a 6×22 grid of Vestaboard character codes. Return `blank_grid()` on failure.

## Step 3: Choose your trigger pattern

### Pattern A: Random interval (e.g., messages_from_library, ai_art_generator)

Use the base class helpers `_start_random_interval()` and `_on_random_fire()`:

```python
def on_config_updated(self, config: dict[str, Any]) -> None:
    super().on_config_updated(config)
    if self.args.get("enabled", False):
        self._start_random_interval()

def set_enabled(self, enabled: bool) -> None:
    if enabled:
        self._start_random_interval()
        self.create_task(self._generate_and_push())
    else:
        self._cancel_random_interval()
```

### Pattern B: Scheduled daily times (e.g., weather_schedule)

Use AppDaemon's `run_daily()`:

```python
def on_config_updated(self, config: dict[str, Any]) -> None:
    super().on_config_updated(config)
    if "time_list" in config:
        self._register_daily_timers()
```

### Pattern C: Periodic tick (e.g., calendar_clock)

Use AppDaemon's `run_every()`:

```python
def _start_timer(self) -> None:
    self._stop_timer()
    interval_s = int(self.args.get("update_interval_minutes", 5)) * 60
    self._timer_handle = self.run_every(self._on_tick, dt.now(), interval_s)
```

### Pattern D: Event-driven with rotation (e.g., calendar_summary)

Use AppDaemon's `listen_state()` + `run_in()` for rotation and countdown timers.

## Step 4: Handle refresh pushes correctly (CRITICAL)

Does your automation push again while its frame is up (a refresh, a rotation, a countdown)? Then each frame is the newest state of one lasting thing. Say so, and push without asking whether it is displayed:

```python
class YourAutomationApp(hass.Hass, VestaboardAutomation):
    renews_itself = True
```

The controller then puts each push where the thing is: on the board, or into the frame that waits or was displaced. Without it, the displaced frame comes back as it was drawn, with an old time or countdown.

- Do **not** set it for items (a picture, a message). A new item would overwrite an older one that was interrupted.
- Push the **whole** TTL with each refresh. The queue counts it from the first frame.
- Set `max_age_s` to the time after which the content is no longer true. It is dropped then, wherever it is.
- Do not ask for the displayed source with `get_state()` in a coroutine: there it returns a task and not the value.

## Step 5: Add YAML entries

### apps-prod.yaml

```yaml
your_automation:
  module: vestaboard_apps.automations.your_automation.your_automation_app
  class: YourAutomationApp
  disable: true
  # Add any YAML-level config keys here (api keys, file paths, etc.)
```

### apps-dev.yaml

```yaml
your_automation_dev:
  module: vestaboard_apps.automations.your_automation.your_automation_app
  class: YourAutomationApp
  # Same config but with dev paths, no disable: true
```

**Keep both files in sync** — same module/class paths, same config keys (different values for paths).

## Step 6: Write the README

Every automation MUST have a `README.md` in its package directory. Follow the template in `.agents/rules/appdaemon-documentation.md`. Required sections:

1. Summary (what it does)
2. How it works (step-by-step lifecycle)
3. Architecture diagram (event flow)
4. Dependencies
5. Self-provisioned entities (usually "None")
6. Config reference (YAML keys + UI-editable keys)
7. YAML example
8. Manual setup required
9. Upstream/downstream dependencies

## Step 7: Write tests

Add tests in `appdaemon/tests/test_your_automation.py`. At minimum:

- `generate_frame()` returns a valid 6×22 grid
- `generate_frame()` returns `blank_grid()` on failure
- Config schema has required fields
- Registration fires the correct event
- Enable/disable starts/stops timers
- **If using refresh pushes**: test that a displaced frame comes back up to date (see `test_vestaboard_stays_true.py`)

## Step 8: Update documentation map

Add your automation to `.agents/rules/appdaemon-documentation.md` in the vestaboard apps section.

## Step 9: Verify

```bash
# Run your tests
source .venv/bin/activate && cd appdaemon && python -m pytest tests/test_your_automation.py -v --tb=short

# Run full suite to check for regressions
python -m pytest tests/ -v --tb=short

# Local dev test
appdaemon -c appdaemon 2>&1 | tee audit-log-capture.txt
# Watch for: registration, config pushback, frame generation, board writes
```

---

## Checklist

- [ ] Package directory with `__init__.py`, app module, README.md
- [ ] Class extends `hass.Hass, VestaboardAutomation`
- [ ] `automation_type`, `display_name`, `display_description` set
- [ ] `DEFAULT_UI_CONFIG` with `enabled`, `ttl_minutes`, `should_expire`
- [ ] `register_with_controller()` in `initialize()`
- [ ] `deregister_from_controller()` in `terminate()`
- [ ] `generate_frame()` implemented, returns 6×22 grid or `blank_grid()`
- [ ] `get_config_schema()` returns field definitions
- [ ] Timers NOT started in `initialize()` — deferred to config event, and started twice they run once
- [ ] `renews_itself = True` if it refreshes, rotates or counts down, and `max_age_s` if its content gets old
- [ ] `apps-prod.yaml` entry with `disable: true`
- [ ] `apps-dev.yaml` entry (no `disable`)
- [ ] README.md with all required sections
- [ ] Tests written and passing
- [ ] Documentation map updated
