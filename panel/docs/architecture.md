# Wall panel architecture decision (OP1022)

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
11687, OP1033 visual reference). OP1013 Q02 still governs feature selection.
The proposed fixture set is Home and room navigation, everyday controls,
clock and weather, calendar, timers, Family Countdown, notifications, school
lunch and schedule, and read-only security and climate status. Home uses
fixed-size summaries and mounts features only where needed. Cameras, rotating
photos, media browsing, the Vestaboard studio, health and repair surfaces,
remote commands and backend ports are deferred under the current proposal.
`door_notify`, `laundry_notify`, `zigbee_ota`, `assist_exposure_guard`,
`calendar_from_schedule_app` and `detection_summary` capture are outside the
current Panel scope.
OP316 and OP1033 are outside this story's change scope.

The shell renders an ordered list of stable slot IDs from a versioned Everyday
layout definition. A slot references a registered feature and view by stable
IDs. Keep IDs independent of the label, position and component filename, and
key view instances by slot ID. Store only layout preferences locally, keyed by
display and layout ID, so reordering survives reload and affects one display.
On load, keep the saved order for eligible IDs, discard duplicates and unknown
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
expose sanitized availability and timing. Fixture mode uses synthetic data and
simulated intents, with no live HA connection or external side effects.

## Panel protocol

Use one authenticated WebSocket per display with typed JSON messages. The
gateway verifies the client origin and resolves the display identity and
profile from its session. Client messages carry only panel-level IDs and
typed payloads.

| Message | Contract |
| --- | --- |
| `hello` | Client offers the protocol major and initial view ID. Gateway checks the version and the profile's allowed view set and rejects an unsupported session before sending state. |
| `view` | Client requests a registered view ID. After authorization the gateway starts a new stream epoch for that view. Re-request the active ID to resync. |
| `snapshot` | Gateway sends the complete authorized view model and availability for the active view with its schema versions, epoch and sequence. Client replaces its model on first connect, a view change or resync. |
| `diff` | Gateway sends typed replacements or removals keyed by stable view-model IDs, with epoch and next sequence. Client applies only the contiguous sequence for its active epoch. A gap requests a fresh snapshot. |
| `command` | Client submits a unique request ID, active epoch, action ID and typed arguments. Gateway validates the request and resolves the fixed target and service or relay server-side. |
| `result` | Gateway correlates acceptance, rejection, error or confirmed outcome by request ID. For a state-changing action, confirmation requires authoritative post-dispatch state matching its declared rule. |
| `heartbeat` | Gateway sends a liveness probe with upstream availability. Client echoes its probe ID so both sides can detect loss independently of state traffic. |

Show pending at the tap. A service acknowledgement leaves the command pending
until confirmation. On rejection, error, disconnect or a three-second
confirmation timeout, clear pending, show feedback and return to the last
authoritative value. Later HA state can still update that value. Deduplicate
request IDs per display and never replay commands after reconnect. Disable
controls whenever the session or upstream is known unavailable or before a
fresh snapshot. Show the stale banner within ten seconds of lost liveness.
Reconnect with jittered exponential backoff from one to thirty seconds. Retry
immediately on return to the network or wake when disconnected. Replace stale
state with a fresh snapshot before re-enabling controls.

## Coexistence, permission and rollback

- **Adapter first.** Read what AppDaemon already publishes through HA and map
  it to the feature schema. Current automation and dashboards keep running.
- **Native later.** Run the candidate logic in read-only shadow on equivalent
  inputs and compare normalized models with the adapter. The adapter serves
  the display during comparison. An approved per-feature flag selects the
  read source after review and can restore the adapter independently.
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
  Keep the dedicated non-admin HA credential server-side, separate from the
  panel's own identity. Keep credentials out of client assets, URLs and logs.
- **Separate approvals.** OP1013 Q03 covers the exact live action allowlist,
  Q04 deployment, and Q05 the HA identity. Each needs Tom's separate approval.
  An on-device probe or Web Mode change has its own approval under Q06 and
  the relevant device story. The static, silent fixture trial runs offline,
  with local assets and fixture state. It uses neither a live command path nor
  HA identity. The authenticated pilot requires the live approvals above.
- **Reversible releases.** OP1029 owns the separately approved LAN-only
  deployment. Serve immutable client assets per version and an uncached index.
  The client checks for updates and reloads when idle. Roll back by repointing
  the index to a protocol-compatible prior release. OP1076 owns the second
  display pilot and timed restoration of its original Web Mode address in
  under five minutes. Disable panel live actions during rollback. The kitchen
  display stays on the current dashboard.

## Workspace and CI (OP1023)

The planned workspace is `panel/client/`, `panel/gateway/`,
`panel/features/<name>/{server,client,fixtures}/`, `panel/mockups/`,
`panel/tools/`, `panel/docker/Dockerfile`, `panel/docs/`, `panel/README.md` and
`panel/VERSION`. Root `VERSION` is AppDaemon's. Keep one side per PR. Panel
work stays outside `appdaemon/`, root `docker/`, root `docs/` and
`home-assistant/`. OP1023 adds `panel/` to `.dockerignore` for AppDaemon.

OP1023 owns `.github/workflows/panel-ci.yml`. Run on every PR to main, on main
pushes touching `panel/**` or the workflow, on `merge_group`, and on manual
dispatch. Its local `changes` job uses the PR merge-base diff, `HEAD~1` on
push, the merge-group base SHA, or forced execution on manual dispatch. Run
`client` (lint, types, unit and bundle size) and `gateway` (lint, types and
pytest) for matching changes. The aggregate `panel` always reports, passing
for successful or deliberately skipped jobs and failing on any failure or
cancellation, including change detection. This is the sole candidate required
Panel check. The current up-to-date branch rule serializes merges without a
merge queue. Image publishing is a separate OP1029 workflow using `panel/VERSION`.

The existing `test`, `docs-build` and `build-and-push` conclude green by skip
for a panel-only PR. AppDaemon-only changes keep their existing checks and
skip panel jobs. Mixed paths run both sets. A workflow-only change runs its
own jobs. `docs/**` changes run the docs build. An edit to root `README.md`
alone skips all four workloads. Neither docs case triggers an image build.
OP1023 verifies these cases, panel-only audit skips, cancellation
and failure, and a main push that runs panel CI without building AppDaemon.
An adapter contract check for AppDaemon changes can follow when modules consume
published data (OP1012 note 11410).

## Device budgets and acceptance (OP1017)

OP1022 extends OP1017 with the chosen stack and integration contract. OP1013's
R1–R14 remain provisional. OP1027 owns fixture gates with Chromium 134,
provisional 6× throttling, seeded breaches and reconnect faults. OP1015 part B
measures the second display's empty-page floor (E0) and existing dashboard
baseline (E1). OP1016 is the optional comparison. OP1017 uses those results to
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
