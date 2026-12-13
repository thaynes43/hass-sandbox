# Panel MVP trial fixture (OP1106)

`index.html` is a silent, offline, simulated sample of the Everyday Home layout
for the second display at 1920 × 1080. Every screen carries a DEMO band. It has
no Home Assistant, AppDaemon, gateway, network, telemetry or sound path, and no
control on it does anything outside the page. It has no deployment role: hosting
is OP1108 and the device trial is OP1110.

It is derived from `design/panel-2.1/index.html` at `b2dea61` (draft #316, which
is unchanged). Differences from that source:

- The chime and every audio call are removed. A ringing timer is the amber row only.
- **Arrange** (header, Home and room views) swaps compatible cards and any two
  rooms by tap, with Undo, Restore preset, Cancel and Done. Movies ↔ Photos,
  Calendar ↔ the Sonos column, and the four cards of the right-hand column swap
  among themselves. Notifications, timers and both school cards are fixed.
- The order is stored by stable ID in `localStorage`, one record per display
  profile (`op1106.panel-trial.layout.v1.<profile>.everyday`). A record is
  validated on every read. An unreadable one is discarded for the preset. With
  storage refused or failing, the order set with Done holds until reload and the
  Arrange chip reads "Not saved". It is kept in memory per profile, so Reset
  fixtures and switching to the other profile and back do not drop it, and the
  two profiles stay separate. A reload returns to what storage holds.
- Calendar day keys are `yyyy-mm-dd` for New York, built from the named parts of
  `formatToParts`. No formatted date string is parsed, so an ICU build that
  orders, punctuates or pads dates differently gives the same days. A date-only
  entry keeps the day it names.
- A permanent DEMO band fills the 24 px lower inset, outside the redrawn frame.
- Other viewport sizes scale the whole 1920 × 1080 stage to fit.
- No inline style attributes or event handlers, so a host may serve it under a
  hash-only `script-src` and `style-src`. The favicon is an inline empty icon.
- Demo options adds calendar fixtures A, B, C and Busy. The profile reads
  Second display (default) or Kitchen.

## Artifact

`sha256 d04a5f7850782c103501ff4a53f7f1b311eb2d3c2c59b63a9fb5b487b943ca91  index.html`
(also in `index.html.sha256`, which the test checks).

## Test

From the repository root, with `NODE_PATH` pointing at a directory that holds
`playwright` and its Chromium:

```sh
NODE_PATH=/usr/local/lib/node_modules/@playwright/mcp/node_modules \
  nice -n 19 node panel/trial/tests/op1106-offline.cjs
```

One muted headless Chromium, touch taps sent in series, the page served from
memory under a hash-only CSP with every other request refused. Screenshots go
to a temporary directory (`OP1106_OUT` overrides it) and are not checked in.
`OP1106_REFERENCE=<b2dea61 index.html>` adds a geometry comparison with the
source fixture. `OP1106_TARGET=<file>` checks another file.

This is a desktop Chromium result. It is not evidence about the display's
WebView, touch hardware, legibility on the wall or installation.
