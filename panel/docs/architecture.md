# Wall panel architecture decision (OP1022)

**Where it stands, 29 December 2026.** Both UniFi Connect wall displays run the panel since 24 December 2026, with controls. Cameras, photos,
movies, the Vestaboard studio, health repairs and Music Assistant, which the first plan left for later, are built and switched on. Every card
reads what Home Assistant and the AppDaemon apps publish. No native backend port has started, except the Vestaboard program in `board/`,
which runs as a silent test. The table of what feeds each card is in
[`.agents/rules/dashboards.md`](../../.agents/rules/dashboards.md). The text below is the decision of 6 December with its later rulings.
Where it speaks of a pilot or of the kitchen display on the old dashboard, that is over.

## Decision and evidence

Tom decided on 6 December 2026 to put the custom Web Mode panel in the existing
`thaynes43/hass-sandbox` repo under `panel/`, with its own release and CI paths. Use
Svelte 5, strict TypeScript and Vite targeting `chrome134`, with Material 3
tokens and panel-owned components. One Python FastAPI gateway serves the
client and mediates Home Assistant (HA), which remains the authority for live
state and commands. The [panel entrypoint](../README.md) indexes this decision.

The stack and the Everyday starting layout are owner decisions. The contracts
below specify what OP1023, OP1024, OP1025 and OP1028 will implement. The HTML
preview demonstrates the look and navigation using fixtures. Chromium 134 is
the build target pending the device probe. CI triggers for the current checks
were inspected at `11cb8107ddc94aa159df68dd70fe5b2f0e2405b6`. Panel CI, device
performance, permissions and rollback still need their own evidence.

## MVP and layout

On 13 December 2026 Tom approved Everyday as the starting layout for the
adjustable MVP, lifting the visual build hold only (OP1012 notes 11410 and
11687, OP1033 visual reference). The feature list remains provisional pending
OP1013 Q02.

On 13 December 2026 Tom specified that the panel must use real Home Assistant
data. The connected build (OP1119) supersedes the static trial as the pilot
candidate. It fails closed without private configuration. The gateway uses
existing AppDaemon outputs during migration. A test double runs only in
isolated tests. The separate approvals for identity, installation and device
commands still apply.

On 22 December 2026 Tom authorized the connected control release on the two
reserved UniFi displays under Q03 and Q04 (OP1355). The gateway uses the
existing Q05 connection. Every other LAN client remains a viewer. Entry
actions require a second confirmation. Only Tom tests real locks and doors.
The [runtime guide](../runtime/README.md) covers grants and rollback.

The original fixture proposal covered Home and room navigation, everyday controls,
clock and weather, calendar, timers, Family Countdown, notifications, school
lunch and schedule, and read-only security and climate status. Home uses
fixed-size summaries and mounts features only where needed. The proposal
deferred cameras, rotating photos, media browsing, the Vestaboard studio,
health and repair surfaces, remote commands and backend ports.
`door_notify`, `laundry_notify`, `zigbee_ota`, `assist_exposure_guard`,
`calendar_from_schedule_app` and `detection_summary` capture are outside the
current Panel scope.
The fixture preview is in [GitHub PR #316](https://github.com/thaynes43/hass-sandbox/pull/316).

Everyday version 6 follows the UniFi Connect dashboard (OP1334). The
[connected Home layout](../client/README.md#home-layout) has fifteen cards
across four columns and twelve room shortcuts. Music sits between Weather
and Notifications. The Health checks sit below Photos at bottom right.

The shell renders an ordered list of stable slot IDs from a versioned Everyday
layout definition. A slot references a registered feature and view by stable
IDs. Keep IDs independent of the label, position and component filename, and
key view instances by slot ID. The browser stores two preferences locally. Card order is
keyed by display and layout ID. The [theme](../client/README.md#theme) stores
the palette and mode separately. Q-01 (14 December 2026, OP1152) sets the
default to Noctis Dark. Resetting card order preserves the theme.
On load, a saved order without a layout version that exactly matches a
previous factory order uses the current default. New saves include the
layout version so even a deliberate return to an earlier order persists.
For all other orders keep the saved order for eligible IDs, discard duplicates and unknown
IDs, and append newly eligible default slots in default order. Missing or
unreadable stored preferences load the default. Reset deletes that display's
override and reapplies the current Everyday default. Feature and action
eligibility come from the profile and gateway policy independently of layout.

## Feature and integration contract

Each `features/<name>/` owns a stable feature ID, versioned view-model schema,
declared views and slots, a `server/` source, a `client/` view, and `fixtures/`.
It supplies schema and behavior tests and an OP mockup reference. The server
declares the exact readable HA entities and projected fields plus any action
IDs, fixed targets, typed argument bounds and confirmation rules. Fixture,
adapter and native sources produce the same view model, including unavailable
and error states. The gateway validates and registers the manifest and the
shell mounts the view lazily behind a feature error boundary. Features render
the model and submit typed intents through the shell. The shell owns routing,
connection state, rendering cadence, command feedback and layout. OP1028 owns
the template, loader and shadow comparison harness, including a seeded mismatch.

The gateway holds one upstream HA WebSocket and uses `subscribe_entities` with
an explicit entity list derived from enabled modules and authorized active
views. It rebuilds this subscription on scope changes or reconnection and
projects only the model fields each display is permitted to see. The client
connects to the gateway on the same origin. Gateway health and diagnostics
expose sanitized availability and timing. The OP1025 shell reports bounded
numeric aggregates to the gateway from a fixed diagnostics allowlist. Include
tap timing, long-task duration and count, heap size where available, and
reconnect count and duration. The gateway validates fixed fields and caps
numeric ranges, sample count, payload size and report rate. Exclude raw
events, free-form text, URLs, entity IDs and user or device identifiers from
telemetry payloads.
Fixture mode uses synthetic data and simulated intents, with no live HA
connection or external side effects.

The connected runtime adds [Home camera media](../runtime/README.md#home-cameras)
as a read-only path (OP1335). Stills and selected live video are separate
LAN opt-ins and default to off. The browser opens camera demand from the
detail and uses opaque policy keys. The gateway ties demand to the admitted
Home session and epoch. It keeps the upstream camera URLs and credentials
server-side. The live path is limited to one compatible H.264 fMP4 stream
per process. Labels, status and available stills support degraded playback.

Room facts (OP1337) add fixed labels and order only to existing room entries
whose room, domain and exact entity match the gateway table and whose
entity is bound once in the room.
They use the same live states as their banks and add no subscriptions.
Lunch (OP1338) projects bounded, published menus for the configured schools
and available dates in the current seven-day New York window. The details
allow local browsing by school and date while preserving source status and
the publisher's choice of Home summary date.
The detail (OP1398) also receives `lunchMenus` with each school's status,
the target day and up to 256 published school dates closest to that day.
A published school that is not selected has its own tab there and no part on Home.
It draws the Monday-to-Friday comparison and each school's available months
from that value. Browsing sends no command.

## Panel protocol

Use one authenticated WebSocket per display with typed JSON messages. The
gateway verifies the client origin and resolves the display identity and
profile from its session. Client messages carry only panel-level IDs and
typed payloads.

| Message | Contract |
| --- | --- |
| `hello` | Client offers the protocol major, initial view ID and request ID. Gateway checks the version and the profile's allowed view set and rejects an unsupported session before sending state. |
| `view` | Client sends a new request ID for every navigation or resync, even when requesting the same view. After authorization the gateway starts a new stream epoch. |
| `snapshot` | Gateway echoes the request ID and view ID with the complete authorized model, availability, schema versions, epoch and sequence. The client accepts only a snapshot matching its latest view or resync request (including the initial view in `hello`) on the current connection. Earlier requests and older epochs cannot replace the active model. |
| `diff` | Gateway sends typed replacements or removals keyed by stable view-model IDs, with epoch and next sequence. Client applies only the contiguous sequence for its active epoch. A gap requests a fresh snapshot. |
| `command` | Client submits a unique request ID, active epoch, action ID and typed arguments. The gateway must reject stale epochs at dispatch, before invoking any service or relay. It validates the request and resolves the fixed target server-side. |
| `result` | Gateway correlates acceptance, rejection, error or confirmed outcome by request ID. For a state-changing action, confirmation requires authoritative post-dispatch state matching its declared rule. |
| `heartbeat` | Gateway sends a liveness probe with upstream availability. Client echoes its probe ID so both sides can detect loss independently of state traffic. |

Show pending at the tap. A service acknowledgement leaves the command pending
until confirmation. On rejection, error, disconnect or a three-second
confirmation timeout, clear pending, show feedback and return to the last
authoritative value. Later HA state can still update that value. Deduplicate
request IDs per display and never replay commands after reconnect. Disable
controls whenever the session or upstream is known unavailable or while
awaiting a snapshot for the latest view or resync request. Show the stale
banner within ten seconds of lost liveness.
The gateway retries its HA connection and the client retries its gateway
connection on bounded timers. Cap backoff, including jitter, at two seconds
between attempts and time out stalled attempts. While the gateway is refused or
answers with an error, ask it with a plain request and open a WebSocket only
after it has said yes: Chromium delays new sockets by up to five seconds after a
row of failed ones. On a link that does not answer at all, open a socket for each
attempt, because a repeated request waits on its old connection. Keep retrying without a browser network event. Retry immediately when
notified of link return or wake, and at a touch. On HA
restart, the gateway rebuilds the subscription and signals recovery so the
connected client can request a resync. Apply a fresh authoritative snapshot
within ten seconds of HA answering (OP1024 and OP1013 R10). After a 60-second
network drop, apply a fresh authoritative snapshot within five seconds of link
return, even without a browser network event. R10 also requires the first tap
after sleep to work within two seconds. Keep controls disabled until the
current authorized snapshot arrives, including when a recovery deadline is
missed.

Protocol contract tests cover rapid navigation, delayed snapshots and obsolete
commands, proving that only the latest requested view activates and that
rejected commands produce zero side effects. Fault drills verify the snapshot
deadlines after an HA restart and a network drop without a browser event.

## Coexistence, permission and rollback

- **Adapter first.** Read what AppDaemon already publishes through HA and map
  it to the feature schema. Current automation and dashboards keep running.
- **Native later.** Under OP1051, compare normalized native and adapter models
  on equivalent inputs for at least seven clean days with all side effects
  disabled in shadow. The adapter serves the display until Tom approves the
  per-feature source switch. The flag can restore the adapter independently.
- **One writer per resource.** The current stack retains write ownership of
  resources such as the Vestaboard and repair actions. A source flag never
  transfers write authority. Separately approved cutover must fence and verify
  the old writer off before enabling the new one. On rollback, fence the new
  writer before restoring the old one. Prefer existing HA service or relay
  scripts for approved intents through the current writer. Decommissioning is
  outside the project.
- **Fail closed at the gateway.** Intersect the validated module declarations
  with the operator-approved per-display profile. Missing, invalid or unknown
  identity, policy, view, target, action or arguments deny the affected read or
  write. Check current policy and connection state at dispatch. No arbitrary
  entity subscriptions, service calls or events. Log sanitized denial reasons.
  Keep the HA credential server-side and separate from the display identity.
  Keep credentials out of client assets, URLs and logs. On 13 December 2026
  Tom authorized the read-only pilot to reuse the existing AppDaemon HA
  credential and approved private LAN deployment (OP1029 notes 12162 and
  12164). Rotation affects both consumers. These decisions leave live
  actions and display changes outside the pilot deployment.
- **Separate approvals.** OP1013 Q03 covers the exact live action allowlist,
  Q04 deployment, and Q05 the HA identity. Each needs Tom's separate approval.
  Q06 separately covers the approved device and window for a probe or Web
  Mode change.
- **Static fixture trial.** OP1106 packages the immutable, silent,
  offline-capable fixture with local assets and no HA identity, command
  path or telemetry reporting. Loading it on the display still requires
  OP1108's isolated LAN hosting approval under Q04. OP1110 follows with the
  Q06-approved second-display trial after the applicable OP1014 and OP1015
  device gates pass. Require rollback readiness and timed restoration of the
  original Web Mode address in under five minutes.
- **Authenticated pilot.** OP1029 owns the separately approved LAN-only
  deployment under Q04 and Q05. OP1076 owns the second-display pilot under
  Q06 and needs Q03 approval before any live control. Serve immutable client
  assets per version and an uncached index. The client checks for updates and
  reloads when idle. Roll back by disabling panel live actions, repointing the
  index to a protocol-compatible prior release as needed, and restoring the
  original Web Mode address in under five minutes in the pilot drill. The
  kitchen display stays on the current dashboard.

## Workspace and CI (OP1023)

The planned workspace is `panel/client/`, `panel/gateway/`,
`panel/features/<name>/{server,client,fixtures}/`, `panel/mockups/`,
`panel/tools/`, `panel/docker/Dockerfile`, `panel/docs/`, `panel/README.md` and
`panel/VERSION`. Root `VERSION` is AppDaemon's. Keep one side per PR. Panel
work stays outside `appdaemon/`, root `docker/`, root `docs/` and
`home-assistant/`. OP1023 adds `panel/` to `.dockerignore` for AppDaemon.

OP1023 owns `.github/workflows/panel-ci.yml`. Run on every PR to main, on main
pushes touching `panel/**`, the countdown publisher, `apps-prod.yaml` or the workflow, on
`merge_group`, and on manual dispatch. The `changes` job uses the PR merge-base
diff, the previous tip on push, the merge-group base SHA, or forced execution on manual dispatch. Run
`client` (lint, types, unit and bundle size) and `gateway` (lint, types and
pytest) for matching changes. The aggregate `panel` always reports, passing
for successful or deliberately skipped jobs and failing on any failure or
cancellation, including change detection. This is the sole candidate required
Panel check. The current up-to-date branch rule serializes merges without a
merge queue. Image publishing is a separate OP1029 workflow using `panel/VERSION`.

The existing `test`, `docs-build` and `build-and-push` conclude green by skip
for a panel-only PR. AppDaemon-only changes keep their existing checks.
A change to `appdaemon/apps/countdown_app/countdown_app.py` also triggers
the gateway job to compare countdown behavior against the publisher, and one to
`appdaemon/apps/apps-prod.yaml` to compare the table of health checkers. Other
AppDaemon-only changes skip panel jobs. Mixed paths run both sets. A workflow-only change runs its
own jobs. `docs/**` changes run the docs build. An edit to root `README.md`
alone skips all four workloads. Neither docs case triggers an image build.
OP1023 verifies these cases, panel-only audit skips, cancellation
and failure, and a main push that runs panel CI without building AppDaemon.
The countdown comparison is the first publisher contract check (OP1012 note 11410).

## Device budgets and acceptance (OP1017)

OP1022 extends OP1017 with the chosen stack and integration contract. OP1013's
R1–R14 remain provisional. The overall provisional R1 first-load limits are
60 kB gzip for initial JS, 15 kB gzip for CSS and 150 kB total transfer.
The build applies those same three ceilings to Home and to each navigation
after Home (OP1336, OP1416). Each loader branch includes its co-loaded
targets, preloads and transitive eager dependencies. Only eager Home assets
count as cached. Nested loaders get their own checks. Unproven output counts
against Home. A separate [package ceiling](../client/README.md) covers every
file in the build and defaults to 150,000 gzip bytes. It can be set
independently of the per-load limits. The desktop R1 check uses
actual cold Home requests and rejects on-demand fetches through a full
60-second idle observation and subsequent HTTP settle.
The component share remains open until allocated with OP1026. OP1027 owns
fixture gates with Chromium 134, provisional 6× throttling, seeded breaches
and reconnect faults. OP1015 part B measures the second display's empty-page
floor (E0) and existing dashboard baseline (E1). OP1016 is the optional
comparison. OP1017 uses those results to
fix each budget's number, method and CI, device or firmware gate, records any
remaining provisional rule, sets the calibrated throttle factor and CSS list,
and records the March 2027 legacy-build deadline and what watches it. Recheck
after firmware, Connect or engine changes. If E0 fails the floor, pause the
build and take OP1020's native option to Tom. Feature dispatch remains gated
by the device floor under OP1021.

Track evidence independently. **Source** records the exact commit and CI.
**Tested** records fixture behavior and, separately, on-device load, taps,
offline readiness, reordering, reconnection and timed rollback where applicable.
**Installed** records the release and reachability privately under the authorized
device or deployment story. **Accepted** records Tom's verdict. OP1097 requires all
applicable evidence for the MVP. This decision provides source documentation.
OP1022 acceptance also requires the merged record to be linked from every
Panel epic.
