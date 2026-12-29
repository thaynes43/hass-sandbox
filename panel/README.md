# Wall panel

The panel is one of two front ends on the same AppDaemon apps. What feeds each card, and
what else depends on it, is in [dashboards.md](../.agents/rules/dashboards.md). To build
something, follow [the playbook](../.agents/playbooks/panel-feature.md).

Start with the [architecture decision](docs/architecture.md). It defines the
client, gateway, feature and rollout contracts for the adjustable Home MVP
(OP1097), under the Panel platform epic (OP1021) and saga OP547.

Tom approved **Everyday** on 13 December 2026 as the MVP starting layout.
Its [Home layout](client/README.md#home-layout) follows the four columns of
the UniFi Connect dashboard. Each display can rearrange its movable cards
and reset to that default without changing its theme. The MVP
feature list is provisional pending OP1013 Q02. OP1022
delivers the decision record. OP1023 supplies the workspace and CI skeleton
that precede platform implementation.

## Connected build

Use the [runtime](runtime/README.md) with [private view bindings](bindings/README.md).
The Everyday client reads Home and 12 room views through the gateway. Each
display opens one same-origin WebSocket. The gateway limits the Home Assistant
subscription to the views in use. It sends display labels, selected values and
short summaries from existing AppDaemon sensors. Missing readings appear as
unavailable. During an outage, retained values carry a warning until a fresh
snapshot arrives. There is no demonstration feed in the connected build.

Displays are read-only by default. The separate [LAN controls build](runtime/README.md#lan-controls)
requires explicit grants for each authorized display.
Tap a Home card for its [detailed view](client/README.md).
The [gateway](gateway/README.md) requests the calendar week and daily
forecasts only for eligible Home sources. Missing feeds retain the available
entity readings. [Calendar](client/README.md#calendar-agenda) shows up to
four whole events on Home and counts any extras. Tap to open the
current month. Week opens automatically if the month is unavailable.
Viewers can browse dates. Editing requires an authorized controller
and a supported calendar.
Room headers can show ordered facts from their existing bindings.
Lunch shows the selected schools together and labels the next published
date during a gap. Tap for the week or each school's published months.
Schedule shows the six-day rotation and dated classes when available.
Board shows the controller preview, queue and sleep schedule.
Photos follows the current Immich frame. The [LAN runtime](runtime/README.md#home-cameras)
can serve still previews on demand and optionally play one selected camera.
Both media options default to off.
The original static trial remains an isolated test artifact. The connected
deployment and pilot have separate gates under OP1029 and OP1076.

For an offline adapter and native source example, follow the
[feature template guide](features/README.md).

## Local CI checks

Run each block from the repository root. Use the Node and Python releases
specified in `client/.node-version` and `gateway/.python-version`. The Node
release includes npm. Use uv `0.13.6` for the gateway.

```sh
cd panel/client
npm ci --no-audit --no-fund
npm run lint
npm run check
npm test
npm run build
npm run check:bundle
npm run build:controls
npm run check:controls
```

```sh
cd panel/gateway
uv sync --locked
uv run --locked ruff check .
uv run --locked mypy panel_gateway tests
uv run --locked pytest
```

The Svelte client targets Chromium 134. The [bundle check](client/README.md#checks)
enforces initial JS and CSS limits, checks on-demand imports and caps total
build size. The [HTTPS browser checks](runtime/README.md) measure cold Home
transfer and watch for late on-demand fetches through a full idle minute.
The [image guide](docker/README.md) covers
packaging and isolated checks under OP1029.
