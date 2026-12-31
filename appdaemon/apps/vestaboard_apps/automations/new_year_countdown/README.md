# New Year Countdown

Vestaboard automation for one New Year's Eve: from the morning of 31 December it counts down to midnight with a growing
firework, shows HAPPY NEW YEAR at midnight and new colour scenes until 00:30, and holds the board for all that time.
It is one event, not a yearly one. After `ends_at` it does nothing, whatever restarts happen.

## How it works

1. On `initialize()` it reads the three dates, builds the plan of the evening (`evening.Evening`) and registers with the
   controller. `DEFAULT_UI_CONFIG = {"enabled": True}`: the first registration stores it as on, so it starts without a
   click. A second `initialize()` leaves one timer and one set of listeners.
2. The plan is computed from the clock alone. Its steps:
   - every five minutes on the clock while more than an hour is left;
   - every minute from 60 down to 5 minutes;
   - every 30 seconds from 5:00 to 1:30 (`M:SS TO GO`);
   - 60, 45, 30 and 10 seconds, with a fuse that burns down row 5;
   - `HAPPY NEW YEAR` with the year in tall digits at midnight, a second colour scene 20 seconds later, and a new scene
     every five minutes until `ends_at`.

   Each step is written `lead_s` (default 5) before its moment, so the flaps have stopped when the board is true. Any
   two writes are at least 15 seconds apart. Where a step would come too soon after the one before, it is moved later.
3. One timer at a time: each look pushes what should hang now and sets the timer for the next step. A look that comes
   late (a restart, a late timer, switching it on again) pushes the present value at once, unless a step comes within
   15 seconds. That step is then shown on time instead.
4. Every frame is pushed with `ttl_s=None`, `renews=True`, `holds_until=ends_at` and `holds_from_all=midnight - 10 min`.
   The controller's `FrameQueue` then keeps the board for it (see "The board belongs to the event" below).
5. Each frame carries `retry_until`: how long a failed write may still be tried again and be true. A minute is true for
   about a minute, a second step only at its own write, and midnight not after the next scene.
6. Switching it off (the card toggle, `deactivate_automation`, or the panel's `set_automation_config` with
   `enabled: false`) stops the timer, and the controller takes its frames off the board at once. Switching it on again
   goes on with the value of now.

### The board belongs to the event

A frame with `holds_until` holds the board until that time, whatever comes:

- Other automations wait, also with `override_ttl`. The first push after a start takes the board from them.
- A person's `push_frame` may interrupt until `holds_from_all` (23:50). When its TTL ends, or at the countdown's next
  step if it has no TTL, the countdown comes back first, with the value of now.
- From 23:50 nobody interrupts, and at 23:50 the countdown takes the board back from a person's message.
- At `holds_until` the hold ends by itself with the controller's next tick, also when this app is dead. Frames that
  waited or were interrupted for more than 10 minutes (`HELD_WAIT_MAX_S`) are dropped then, so nothing of the
  afternoon comes back at half past twelve. The clock returns with the time of now.
- Without `holds_until` the queue does what it always did.

### Rehearsal

`vb_auto_generate` with `generate_kwargs: {"rehearsal_s": 75}` plays the last stretch once with a midnight that many
seconds from now (clamped to 60–300 s): the last minute with the fuse, both midnight scenes for a minute, then the true
countdown again, or a free board when the automation is off. A second request while one runs is ignored. From 23:30 a
rehearsal is refused. Switching off ends it. Any other preview request shows the countdown of now (or a 30-second
preview frame when it is off or before `starts_at`).

## Architecture

```
NewYearCountdownApp
  → Evening.plan(now, last push)              pure: what to push now, when to look again
  → scenes.countdown / midnight / cheers / afterglow   pure: the 6×22 pictures
  → push_frame(holds_until, holds_from_all, retry_until, renews=True)
  → fire_event("vestaboard_controller_command", command="push_automation_frame")
  → VestaboardControllerApp → FrameQueue (the hold) → VestaboardClient
```

## Dependencies

- `providers.vestaboard.character_encoding`: character and colour codes
- `vestaboard_apps._shared.base.VestaboardAutomation`: registration and `push_frame`
- `vestaboard_apps._shared.frame_queue`: `holds_until`, `holds_from_all`, `retry_until` on `BoardFrame`

## Self-provisioned entities

None. The controller provisions all shared entities.

## Associated card

None of its own. It is listed with a toggle and a Preview button in the Vestaboard configuration card. The wall panel
shows it in its board status like any automation; `panel/gateway/panel_gateway/board_status.py` has no label for it,
so it appears as another source.

## Config reference

### YAML config keys

| Key | Required | Default | Description |
|-----|----------|---------|-------------|
| `module` | Yes | — | `vestaboard_apps.automations.new_year_countdown.new_year_countdown_app` |
| `class` | Yes | — | `NewYearCountdownApp` |
| `starts_at` | Yes | — | `YYYY-MM-DD HH:MM:SS`, local time. The first frame, then the hold begins |
| `midnight` | Yes | — | `YYYY-MM-DD HH:MM:SS`. The moment counted down to; its year is the year shown |
| `ends_at` | Yes | — | `YYYY-MM-DD HH:MM:SS`. The hold ends and the app does nothing more |
| `lead_s` | No | `5` | Seconds a step is written before it is true (0 to 10) |

### UI-editable config (stored in controller's `automation_config_path`)

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `true` | Off gives the board back at once and stops the timer |

### YAML example

```yaml
new_year_countdown:
  module: vestaboard_apps.automations.new_year_countdown.new_year_countdown_app
  class: NewYearCountdownApp
  disable: true
  starts_at: "2026-12-31 06:45:00"
  midnight: "2027-01-01 00:00:00"
  ends_at: "2027-01-01 00:30:00"
  lead_s: 5
```

For another year, change the three dates. The words and pictures need no change.

## Manual setup required

None beyond the controller's prerequisites.

## Upstream/downstream dependencies

- **Upstream**: `vestaboard_controller`, which must know `holds_until`, `holds_from_all` and `retry_until` (AppDaemon
  1.38.0 or later). An older controller ignores them, and the countdown would then be an ordinary frame that others
  can replace.
- **Downstream**: None.

## Tests

`appdaemon/tests/test_vestaboard_new_year_countdown.py`: the plan alone, and whole evenings on the real controller with
a simulated clock, the clock and the weather automations, restarts, messages, off and on, a dead app, failed writes and
rehearsals.
