# Seasonal front lighting, 2026

Live Home Assistant configuration mirrors, installed November 1, 2026 for
[OpenProject story #348](https://work.haynesnetwork.com/projects/haynes-engineering/work_packages/348),
under epic #347 and saga #346. No copy/paste or HA restart is required.
The now-online lamp post was added after Tom's sunset review in
[story #352](https://work.haynesnetwork.com/projects/haynes-engineering/work_packages/352).
Tom's household requested a warmer lamp-post color afterward in
[story #353](https://work.haynesnetwork.com/projects/haynes-engineering/work_packages/353):
the current setting is deeper amber (HS 28/100) at 75% brightness.
The lamp-post operating behavior was restored in
[story #365](https://work.haynesnetwork.com/projects/haynes-engineering/work_packages/365).
Seasonal palettes change its color, not its photocell schedule or power-on policy.

| Mirror | Live entity | Installed state |
| --- | --- | --- |
| `fall.yaml` | `automation.light_front_yard_sun_sets_colors_of_fall` | Enabled; November 1–26, 2026 |
| `christmas.yaml` | `automation.light_front_yard_sun_sets_christmas_colors` | Enabled; eligible November 27, 2026 onward |
| `visitor.yaml` | `automation.light_front_door_seasonal_visitor_turn_on_lanterns` | Enabled; visitor-only lanterns, also under Get Jolly |
| `midnight.yaml` | `automation.light_front_yard_at_specific_time_turn_off_ambient_lighting` | Enabled; core lights and lanterns only; lamp post excluded |
| `get-jolly.yaml` | `automation.light_front_yard_sun_sets_during_christmas_get_jolly` | **Enabled November 22, 2026, and live**; fall and Christmas Colors now yield |
| `twinkly-midnight.yaml` | `automation.light_front_yard_at_specific_time_turn_off_twinkly` | Enabled November 22, 2026; midnight off for the 7 outdoor Twinkly lights |
| `dining-room-holiday-cheer-on.yaml` | `automation.switch_dining_room_at_specific_time_spread_holiday_cheer` | Enabled November 28, 2026; dining room Zooz CH1 on at 06:00 |
| `dining-room-holiday-cheer-off.yaml` | `automation.switch_dining_room_at_specific_time_suspend_holiday_cheer` | Enabled November 28, 2026; dining room Zooz CH1 off at 01:00 |

## Get Jolly, 2026 (current)

Tom moved to Get Jolly on November 22, 2026
([story #946](https://work.haynesnetwork.com/projects/haynes-engineering/work_packages/946)).
At sunset, and on HA start or automation reload during the evening, it applies
the existing `scene.hue_calla_christmas`, `scene.hue_lily_christmas` and
`scene.front_porch_recessed_lights_christmas` scenes. It also starts the
seven outdoor Twinkly lights in **movie** mode, which plays the scene chosen in the
Twinkly app. Never start Twinkly with `light.turn_on`: that switches it to
realtime color mode, which drops the app scene and turns off after about a
minute (this happened on 2026-11-22). It makes two passes, 10 s apart.

| Twinkly entity | Device name in the Twinkly app | Notes |
| --- | --- | --- |
| `light.front_porch_left_tree_lights` | Front_Porch_Shrubs | Renamed in the app; the entity_id is kept |
| `light.front_porch_right_tree_lights` | Front_Yard_Corner_Tree | Renamed in the app; the entity_id is kept |
| `light.front_yard_twinkly_doe` | Front_Yard_Twinkly_Doe | |
| `light.front_yard_twinkly_stag` | Front_Yard_Twinkly_Stag | |
| `light.front_yard_twinkly_light_tree` | Front_Yard_Twinkly_Light_Tree | Config entry title `Twinkly_F9B9F1` |
| `light.front_yard_oak` | Front_Yard_Oak | New 2026, TWS250SPP2 |
| `light.front_yard_cherry_blossom` | Front_Yard_Cherry_Blossom | New 2026, TWS250SPP2 |

**Current palette: traditional Christmas (December 19, 2026).** Tom set the seven outdoor Twinkly lights
to the **Glow** movie (classic multicolor strings and white deer) and asked for the Hue lights to match with
traditional Christmas colors, replacing the tropical Bliss look. The three `scene.*_christmas` scenes were
recolored live to red HS 0/100, green HS 140/100 and warm white HS 38/30. Brightness was not changed.
The green was first HS 120/100, but on these Hue bulbs that renders as a yellowish lime (Tom). HS 140/100
(xy 0.168/0.670) is a deeper emerald closer to the Twinkly Glow green.
Left Calla 04 still rendered lime at every green setting. Tom confirmed it with the Identify blink:
the bulb itself can't show this green (it was always off when he ran the group). So on December 20 both
04s were set to cool white (6500 K) for symmetry, and 01→03 alternate red, green, red.
Left 04's output is offset from the other Callas: the same 6500 K rendered warmer on it. Tom matched the
pair by eye from the per-bulb controls on Tom Mobile. Left 04 stays at 6535 K but dimmed to 181. Right 04
moved to xy 0.189/0.342 at 255 to look like it. The scene stores exactly those HA-reported values. If either
bulb is replaced, re-match them by eye; don't copy one bulb's values to the other.

| Scene | Lights | Brightness |
| --- | --- | --- |
| `scene.hue_calla_christmas` (walkway path lights) | each side 01→03: red, green, red; 04 (front end of each run): cool white, matched by eye per bulb (Tom, December 20): left 04 6535 K @181, right 04 xy 0.189/0.342 @255 | 217 (85%) except the 04s |
| `scene.hue_lily_christmas` (house uplights) | left 01→03: red, warm white, green · right 01→03: green, warm white, red (mirrored) | 230 (90%) |
| `scene.front_porch_recessed_lights_christmas` | red, warm white, red: brightest and lightest in the middle (Tom) | 166 / 255 / 166 |

Get Jolly is still the only seasonal sunset owner and its automation was not edited; it applies these
scenes. The lamp post stays warm white (2700 K, 75%), only when its photocell has it on. Tom said the fall
amber read as orange. Fall and Christmas Colors still use the amber. If Tom changes the Twinkly movie,
re-match these scenes.

Earlier palettes: on November 22, 2026, last year's gold/orange/warm-white read as fall, and
red/green/gold didn't match the Bliss movie Tom chose then. The Hue scenes were then set to Bliss
pink/teal/lavender/soft white. That Bliss configuration is saved for rollback in
`.agents/plans/seasonal-lighting-2026-evidence/bliss-scenes-before-2026-12-19.json`.

Changes from last year's Get Jolly:
- It no longer turns the front-door lanterns on. They stay visitor-only, and the
  visitor automation no longer yields to Get Jolly.
- It never uses `scene.lamp_post_christmas`, which would force the lamp post on in
  the old yellow-gold. The lamp post is set to warm white 2700 K at 75% only
  when it is already on.
- The Twinkly midnight-off automation now covers all seven outdoor devices.

The Twinkly config entries are disabled between seasons. They were re-enabled
on November 22, 2026. The living room Balsam Hill tree and garland entries were
re-enabled too. Their "Holiday Cheer" automations were turned on November 22, 2026 (Tom):
`automation.light_livingroom_sun_sets_spread_holiday_cheer` starts both in movie mode at 06:00
daily. It now uses `select.select_option` for the same reason as Get Jolly; its disabled 15:00
weekday trigger is unchanged. `automation.light_livingroom_specific_time_suspend_holiday_cheer`
turns them off at 01:00. The basement wreath (`Basement_Wreath`, 192.168.50.152, entry
`01M8367HV4TR5XS24BPH8WZNS2`; `light.basement_wreath`, `select.basement_wreath_mode`) was
added November 23, 2026 and follows the same 06:00/01:00 schedule. These indoor automations are live-only; their configs are not mirrored
here.

The decorations on Plug 1 of the dining room Zooz power strip
(`switch.downstairs_dining_room_power_strip_1`) follow the same 06:00/01:00 schedule. Tom asked for this on
November 28, 2026 ([story #947](https://work.haynesnetwork.com/projects/haynes-engineering/work_packages/947)).
Last season's pair was re-enabled rather than duplicated:
`automation.switch_dining_room_at_specific_time_spread_holiday_cheer` (CH1 on at 06:00) and
`automation.switch_dining_room_at_specific_time_suspend_holiday_cheer` (CH1 off at 01:00). They touch
only CH1. The Halloween CH1 mirror automation stays off, and the other channels are unchanged. Both
ran on their own schedule on November 29, 2026: CH1 went off at 01:00:00 and on at 06:00:00, matching each
automation's `last_triggered`. Unlike the Twinkly Holiday Cheer automations, these two are mirrored here.

## Palettes and schedule

All dates and sunset calculations use HA's America/New_York timezone.
Thanksgiving is November 26 in 2026. These are deliberately the current season's
dates, not a recurring annual holiday scheduler.

| Evenings | Palette |
| --- | --- |
| November 1–7 | Amber, gold, burnt orange |
| November 8–14 | Copper, orange, burgundy |
| November 15–21 | Burgundy and gold with evergreen accents |
| November 22–26 | Final autumn blend, with orange/gold/burgundy still dominant |
| November 27 onward | Red, green and warm gold until a replacement takes over |

Both color controllers run at sunset and recover after HA startup or automation
reload only during the evening, before midnight. Each sets eight Callas, six Lilys
and three porch recessed lights plus the lamp post individually, using five-second fades and two
paced passes to handle the existing Hue mesh's occasional missed commands.
Unavailable lights are skipped so one offline bulb does not block the rest.
The lamp post has its own photocell, so daytime unavailability and a dusk
power-up that does not align exactly with HA sunset are expected. It retains
`previous` power-on behavior and stays on until the photocell cuts power at
dawn. It is excluded from HA midnight shutoff and has no availability-triggered
forced-on routine. Do not change this established behavior for a seasonal scene.
Seasonal palette actions recolor the lamp only when it is already on; an off
lamp is left off, including during HA startup or automation reload.
Calendar/night/takeover conditions are rechecked before each command so a pass
started before midnight cannot relight the other bulbs after their shutoff.

The lamp post uses its own deeper amber palette slot throughout fall and
Christmas Colors. The four shared palette slots remain unchanged; it never
receives the evergreen/green slot. The earlier yellow-gold setting was too cool
for the household, so its dedicated swatch is now HS 28/100 at 75% brightness.
It was initially unavailable and excluded, but Tom's sunset review confirmed it
was online and still green. Its live color was corrected. The midnight shutoff
added at that point was a regression: `previous` then restored the off state at
the next dusk. That added shutoff and the later recovery/on-mode workarounds
have been removed; the warmer amber remains.

The fall and Christmas Colors routines never command the Zooz yard outlets, Hue
string lights, porch trees or Twinkly decorations. Tom excluded the Zooz outlets
and Hue strings for Colors of Fall. Since November 22, 2026, Get Jolly commands
the porch trees and the other outdoor Twinkly lights (see above). The Zooz
outlets and Hue strings are still not commanded.

The front-door lanterns stay off until a visitor is detected or the doorbell is
pressed after dark. They turn off after three clear minutes; a doorbell press
gets at least three minutes. The restarted sequence waits for an already-clear
or newly-cleared person sensor, then delays three minutes. A new detection or
doorbell press restarts that sequence; no independent clear timer can shorten
a newer visit. Midnight cancels a pending wait/delay and turns the lanterns off;
another overnight visitor can still get light.

## Existing automations

These four Halloween automations were turned off, with their configs retained:

- `automation.front_yard_halloween_sun_sets_get_spooky`
- `automation.light_front_door_doorbell_sees_someone_during_halloween_turn_on_lanterns`
- `automation.switch_dining_room_power_strip_outlets_toggle_mirror_to_ch1_for_halloween`
- `automation.switch_front_yard_at_specific_time_turn_off` (the Halloween 02:00 outlet routine)

`automation.light_front_yard_at_specific_time_turn_off_ambient_lighting` remains
enabled: its midnight action covers all 17 core lights and front-door lanterns.
The lamp post is excluded, as it was before the seasonal color changes.
Ordinary ambient sunset lighting remains disabled. Get Jolly and its Twinkly
midnight-off were enabled on November 22, 2026 (see above).

Enabling either `automation.light_front_yard_sun_sets_during_christmas_get_jolly`
or `automation.light_front_yard_at_sunset_turn_on` makes the fall and Christmas
Colors controllers yield. Their color actions recheck the takeover flags before
each light command. Visitor lighting yields only to ordinary ambient sunset
lighting, and rechecks it before its delayed off.

## Verification and rollback

HA 2026.10.3 accepted all three configurations. Controlled daytime tests applied
the first fall palette and the Christmas palette to all 17 lights: on state,
hue/saturation and brightness matched, within Hue conversion rounding. Both
runs finished without an error. A transient scene snapshot restored the daytime
off baseline afterward; the Christmas restore needed one retry for two Callas.
Weekly boundaries and the November 26/27 handoff were also rendered in live HA.
The original 24 focused checks passed, including fake-time visitor race, repeat detection,
long presence, takeover and midnight cancellation scenarios. Independent native
review found two visitor timing issues; both were fixed and rereview passed
without remaining substantive findings.
The 32 focused checks at the time cover every fall week's lamp-post amber color,
the Christmas slot, exclusion from midnight shutoff and absence of lamp-post
availability triggers, and recoloring without switching an off lamp on.
Direct Zigbee readback confirmed `startUpOnOff: 255`
(`previous`), with current amber HS 28.471/100 and brightness 191/255 (75%).
The original 17-light evidence and intermediate lamp-post/recovery evidence
remain historical; they do not describe the current lamp-post operating policy.
The current seasonal palette inventory contains 18 lights.

Run calendar, device-selection and takeover/recovery checks with:

```sh
python -m pytest -q scripts/seasonal-lighting-tests
```

Evidence and the original four Halloween configurations are retained in
`.agents/plans/seasonal-lighting-2026-evidence/`. To undo this seasonal rollout,
disable the three new automations; reenable only the desired prior controller.
The old Halloween configs were not edited or deleted. Their original enabled
state is recorded in the installation evidence.

Not verified by the daytime test: an actual sunset event or physical camera/
doorbell visitor. No sensor states were forged. The future November 27 calendar
date was evaluated without changing HA's clock. No cluster or AppDaemon change
was made.

Since story #946 (November 22, 2026), the suite has 36 checks. They also cover
these Get Jolly rules: Twinkly starts in movie mode, its on and off lists match,
the lanterns are left alone, the lamp post gets warm white only when it is on, and
the visitor lanterns keep working.
Visitor lighting runs while any seasonal controller is enabled: Colors of Fall,
Christmas Colors or Get Jolly.
The `scene.*_christmas` scenes are not mirrored in the repo. Their live contents
are limited to the 8 Callas, 6 Lilys and 3 porch recessed lights. That was checked
on November 22, 2026. Recheck it if the scenes change.
To roll back Get Jolly, disable `automation.light_front_yard_sun_sets_during_christmas_get_jolly`
and `automation.light_front_yard_at_specific_time_turn_off_twinkly`. Fall and
Christmas Colors then resume on their own date gates.
