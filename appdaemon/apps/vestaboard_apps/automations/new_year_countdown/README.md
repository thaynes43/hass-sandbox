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
   - `HAPPY NEW YEAR` with the year in tall digits at midnight (written at 00:00:00), a second colour scene at
     00:00:17, and a new scene every five minutes until `ends_at`.

   Each step is written `lead_s` (default 5) before its moment, so the flaps have stopped when the board is true. Any
   two writes are at least 15 seconds apart, and 17 on both sides of midnight: the 10 seconds are written at 23:59:43
   and settle 2 seconds before their moment. A scene that would come too soon after the one before is moved later.
3. One timer at a time: each look sets the timer for the next step first, from the time of now, and then pushes. A
   push that blocks (AppDaemon's `fire_event` waits for Home Assistant, up to 10 s) or fails does not delay or lose
   the next step, and an error in a look only makes it look again 15 seconds later.
4. A late look never pushes a count that is false when it settles. Up to two seconds late it is its step,
   because it was planned `lead_s` ahead. Later it pushes the present value, or nothing when a step is less than 15
   seconds away. Midnight is pushed however late; the scene after it then keeps its distance or is left out.
5. The first push after a start, a controller that started anew or a switch on shows the present at once, leaving out
   a step that is less than 15 seconds away (not midnight). After a restart the board may get two writes in one second
   (the clock, then the countdown) and drop the second, so the countdown pushes the same cells once more 17 seconds
   later; no flap moves. When its next step comes sooner than 17 + 15 seconds, that step is the second write. A start
   in the last seconds before midnight pushes nothing until midnight at 00:00:00, and the scene at 00:00:17 writes
   again what may have been dropped.
6. Every frame is pushed with `ttl_s=None`, `renews=True`, `holds_until=ends_at` and `holds_from_all=midnight - 10 min`.
   The controller's `FrameQueue` then keeps the board for it (see "The board belongs to the event" below).
7. Each frame carries `retry_until`: how long a failed write may still be tried again and be true. A minute is true for
   about a minute, a seconds step only at its own write, and midnight not when the retry would come too near the next
   scene, which brings the same words.
8. Switching it off with its toggle on the Lovelace card (`deactivate_automation`, or `set_automation_config` with
   `enabled: false`) stops the timer, and the controller takes its frames off the board at once. A step that was on
   its way when it was switched off is dropped by the controller, because the stored config says it is off. Switching
   it on again goes on with the value of now. The wall panel does not know this automation: it has no switch for it.

### What moves: `show` and `roll`

Both are on in production. Each can be switched off alone in the configuration card, or with `set_automation_config`,
without a deploy; the change counts from the next step. With both off it is the quiet countdown described above.

`show` (`show.py`):

- Every step has its own firework: 8 large and 3 small shapes in 11 palettes, with the words left, right or in the
  middle for five minutes at a time.
- At every five-minute mark until five minutes before midnight the whole board turns to color in one of 5 patterns,
  and 18 seconds later opens on the new time. Both use one of the board's own transitions.
- While more than an hour is left, the firework also changes once a minute between those marks. The words stand still.
- From 5:00 on all flaps turn at once, so that the seconds are true.
- After midnight a new scene comes every 20 seconds for five minutes, then every minute.

`roll` replaces the steps of the last 90 seconds by four pictures. Three of them are sweeps:

- The board shows one picture in about 15 seconds. It answers yes to more, and its API then reports the newest one, but
  the flaps do not follow. 1.39.0 and 1.39.1 sent a picture every second: the log was perfect, and the board stood
  on 60 and then jumped (seen by the owner on 31 Dec 2026). So no two writes are less than 15 seconds apart any more.
- But the board turns one picture as slowly as it is told. A sweep is the transition `column` with a step of 1000 ms:
  22 columns in 22 seconds, without another write.
- The first picture stands from 84 seconds on: THE LAST MINUTE, and the numbers from 60 down, each upright in its own
  column. At 64, 42 and 20 seconds a sweep begins. Each second the next column turns: its number becomes color, and
  two rows lower a number of the next sweep comes up. The first number that is left is the time that is left.
- The last sweep draws the year in gold. HAPPY NEW YEAR is written at 00:00:00.
- `roll_lead_s` is the time from a write to the first flap. The numbers are true when it fits the board.
- A sweep that begins up to 5 seconds late is still a sweep; the count is late by as much. A restart in the last
  minute shows the numbers of the next sweep and waits for it, or writes nothing when a sweep is less than 15 seconds
  away. Do not change `roll` in the last 90 seconds.
- `roll_sweeps: 1` is the way out should the board not take one sweep after the other: 90 and 60 seconds as before,
  then the numbers from 21 down and the last sweep alone.

The API tells only what the board was sent, not where its flaps are. How it looks can only be seen on the board.

### The board belongs to the event

A frame with `holds_until` holds the board until that time, whatever comes:

- Other automations wait, also with `override_ttl`. The first push after a start takes the board from them.
- A person's `push_frame` may interrupt until `holds_from_all` (23:50). When its TTL ends, or at the countdown's next
  step if it has no TTL, the countdown comes back first, with the value of now.
- From 23:50 nobody interrupts, and at 23:50 the countdown takes the board back from a person's message. A
  `clear_board` from 23:50 is ignored, with one log line; before that it clears the board, and the countdown's next
  step takes it back.
- At `holds_until` the hold ends by itself with the controller's next tick, also when this app is dead. Frames that
  waited or were interrupted for more than 10 minutes (`HELD_WAIT_MAX_S`) are dropped then, so nothing of the
  afternoon comes back at half past twelve. The clock returns with the time of now.
- Without `holds_until` the queue does what it always did.

### Rehearsal

`vb_auto_generate` with `generate_kwargs: {"rehearsal_s": 105}` plays the last stretch once with a midnight that many
seconds from now (clamped to 60–300 s): the last minute with the fuse, both midnight scenes for a minute, then the true
countdown again (before `starts_at`: a free board). It runs only while the automation is on, so that nothing of a
switched-off countdown holds the board. `show`, `roll`, `roll_lead_s` and `roll_sweeps` in the same request are tried in
that rehearsal only. With `roll` use 105 or more seconds, or the first picture is missing. A second request while one runs is ignored. From 23:30 a rehearsal is refused.
Switching off ends it. Any other preview request shows the countdown of now (or a 30-second preview frame when it is
off or before `starts_at`). AppDaemon calls the request handler on its main thread; it hands the request to a worker
thread with a 0-second timer, so all looks run on worker threads.

## Architecture

```
NewYearCountdownApp
  → Evening.plan(now, last push)              pure: what to push now, when to look again
  → scenes.countdown / midnight / cheers / afterglow   pure: the 6×22 pictures
  → show.count_film / roll_film / party_film           pure: what moves, as a picture and its reel
  → push_frame(holds_until, holds_from_all, retry_until, look, reel, renews=True)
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

None of its own. It is listed with a toggle and a Preview button in the Vestaboard configuration card on the Lovelace
dashboard; only there can it be switched off. The wall panel does not know this automation: it has no switch or
Preview for it, and its board status calls what the board shows "Other source", because
`panel/gateway/panel_gateway/board_status.py` has no label for it.

## Config reference

### YAML config keys

| Key | Required | Default | Description |
|-----|----------|---------|-------------|
| `module` | Yes | — | `vestaboard_apps.automations.new_year_countdown.new_year_countdown_app` |
| `class` | Yes | — | `NewYearCountdownApp` |
| `starts_at` | Yes | — | `YYYY-MM-DD HH:MM:SS`, local time. The first frame, then the hold begins |
| `midnight` | Yes | — | `YYYY-MM-DD HH:MM:SS`. The moment counted down to; its year is the year shown |
| `ends_at` | Yes | — | `YYYY-MM-DD HH:MM:SS`. The hold ends and the app does nothing more |
| `show` | No | `false` | Changing fireworks, transitions and scenes |
| `roll` | No | `false` | The last minute is swept off the board, a number every second |
| `roll_lead_s` | No | `2.5` | Seconds from a write until the board begins to turn (0 to 10) |
| `roll_sweeps` | No | `3` | Sweeps in the last minute: 3, or 1 for the last 20 seconds only |
| `lead_s` | No | `5` | Seconds a step is written before it is true (0 to 10) |

### UI-editable config (stored in controller's `automation_config_path`)

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `true` | Off gives the board back at once and stops the timer |
| `show` | bool | from YAML | Changing fireworks and transitions |
| `roll` | bool | from YAML | Last minute second by second |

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
  show: true
  roll: true
  roll_lead_s: 2.5
```

For another year, change the three dates. The words and pictures need no change.

## Manual setup required

None beyond the controller's prerequisites.

## Upstream/downstream dependencies

- **Upstream**: `vestaboard_controller`, which must know `holds_until`, `holds_from_all` and `retry_until` (AppDaemon
  1.38.0 or later), and `look` and `reel` (1.39.0) for what moves. An older controller ignores them, and the countdown would then be an ordinary frame that others
  can replace.
- **Downstream**: None.

## Tests

`appdaemon/tests/test_vestaboard_new_year_countdown.py`: the plan alone, and whole evenings on the real controller with
a simulated clock, the clock and the weather automations, restarts, messages, off and on, a dead app, failed writes and
rehearsals. `appdaemon/tests/test_vestaboard_new_year_show.py`: the same with `show` and `roll` on.
