# Panel 2.1 · Wall display design study

OP1033 · Proposed Material 3 roles for a 1920 × 1080 display at 1×. All examples use fictional content. Tom's visual review is pending. These files have no runtime or deployment role.

**Open [index.html](index.html) locally** at 1920 × 1080, 100% zoom. It works as a single file. Tap **Kitchen · Demo** for the review controls or press **S** for the component sheet. The moon or sun switches theme. There are no live connections. Choosing a ringing fixture can play a short local sound.

1. Review the tokens below with the [normal](png/normal.png), [empty](png/empty.png), [loading](png/loading.png), [stale](png/stale.png), [pending](png/pending.png) and [error](png/error.png) sheets. Each has the same ten specimens.
2. Compare the proposed [day](png/day.png) and [night](png/night.png) compositions. Both use the sheet's components. The weather header is a row, artwork belongs to cards and tiles, ringing is an actionable banner within a timer card, and navigation uses the horizontal rail.
3. Try [countdown](png/timers-0.png), [one timer](png/timers-1.png), two (day) and three (night). Choose **Kitchen & Dining** and press **R** for the [ringing subview](png/subview.png). Press **P** and **R** to repeat on the silent panel. **A** cycles [slow](png/art-slow.png), [missing](png/art-missing.png), [failed](png/art-failed.png) and ready artwork.

**Q-01 · Tom's visual ruling pending** — Are the type sizes, day and night contrast, and control treatments suitable for the wall? The proposed baseline keeps all twelve areas on one rail, with 64 px minimum targets and amber reserved for attention. The compositions are review examples. Implementation and acceptance remain separate.

**Q-02 · Calendar overflow, pending** — Should a busy final day scroll inside the card or open through a “+N more” row? The [busy fixture](png/calendar-overflow.png) shows scrolling for review. Tap the card to see [the full week’s entries](png/calendar-detail.png).

**Q-03 · Room layout, pending** — Should Kitchen and Dining share one frame side by side or use taller rows with scrolling? The [normal](png/kitchen-normal.png), [pending](png/kitchen-pending.png) and [error](png/kitchen-error.png) snapshots show the side-by-side proposal. Tap Normal to cycle snapshots. Drag a slider or tap a control to see an individual pending request. Reset clears it. The switches and Sonos transport are local interaction examples. Group scenes stay separate from individual shade controls.

## Colour

A neutral canvas separates white cards by day and dark slate cards by night. Pine marks an actionable selection. Warm amber draws attention to a finished timer. An icon and a verb always carry that message too. The CSS custom properties in the specimen are the machine-readable palette.

| Role | Day | Night | Use |
| --- | --- | --- | --- |
| `--canvas` | #EFF1EB | #101817 | Surface, level 0 |
| `--surface` | #FFFFFF | #1C2726 | Cards, level 1 |
| `--high` | #E4EAE4 | #2C3A38 | Sheet, rail and nested controls, level 2 |
| `--ink` | #192D29 | #ECF2ED | On surface, titles and values |
| `--muted` | #4F635F | #B4C5BF | Secondary labels |
| `--line` | #D5DFD9 | #40504C | Decorative separators |
| `--primary` | #006958 | #81D9C3 | Active track, selection, primary button |
| `--on-primary` | #FFFFFF | #00382E | On primary |
| `--selected` | #BCEFE0 | #174D42 | Primary container |
| `--on-selected` | #004D40 | #AFF5DF | On primary container |
| `--secondary` | #E9E5FC | #383452 | School and media grouping |
| `--on-secondary` | #493D73 | #DFD6FF | On secondary container |
| `--attention` | #FFDA93 | #7B4709 | Stale or ringing |
| `--on-attention` | #593300 | #FFE6BE | On attention |
| `--error` | #FFDAD6 | #652929 | Failed command |
| `--on-error` | #861C19 | #FFDAD6 | On error |

Illustrations use their own flat inks. Keep text and actions on a solid field independent of image availability. Elevation changes the fill alone. No shadows, filters, translucency behind type or blur.

## Type, shape and motion

System sans throughout. Use tabular digits for time, duration and temperature. Read the clock, active values and room names first from across the room. Supporting detail is for someone within reach. Physical legibility still needs a panel check.

| Token | px / line px | Weight | Use |
| --- | --- | --- | --- |
| `--display` | 76 / 84 | 600 | Clock |
| `--headline` | 48 / 56 | 600 | Notice, single countdown |
| `--value` | 34 / 40 | 600 | Timer rows, climate |
| `--title` | 26 / 32 | 600 | Card heading |
| `--body` | 22 / 28 | 400 | Event, menu, track |
| `--label` | 20 / 24 | 600 | Navigation and actions |
| `--detail` | 18 / 22 | 400 | Supporting metadata only |

- Use a 4 px spacing unit. Round a control by 16 px, card by 28 px, sheet by 32 px and chip or button to a full pill.
- Reserve at least 64 × 64 px per tap, including icon buttons and slider hit areas. Allow 8 px between adjacent actions. Show keyboard focus with a solid inset outline.
- Press scales to 0.97 over 90 ms. Switch thumbs move over 140 ms. Respect reduced motion. A changed label or fill appears immediately. No ticking animation, skeleton shimmer, idle movement or automatic page transition.

## Fixed frame

Twelve 140 px columns with eleven 16 px gutters and 32 px side margins total 1920 px. Group three columns per lane (452 px) or six for a wide card (920 px). The header occupies y 24–112, content y 136–920 and the horizontal navigation rail y 936–1056. A 24 px lower inset keeps the last labels clear. The rail has one target per column in deployed order.

The third lane reserves 280 px for countdown **or** timers, 315 px for scrollable lunch and 157 px for schedule with 16 px gaps. A subview or detail sheet replaces only the wide region in this study. Ringing never covers another region. The new geometry trades the original 440 × 247.5 slot and low dock for three finger-sized rows and a taller rail. The invariant is fixed placement at every timer count.

## Component and interaction reference

All components use CSS custom properties, local system fonts and solid fills. Any tappable button also uses a focus outline, touch-action and a press transform. The only transition property is transform. Specimens use the same styles in both themes. The sheet's captions summarize the features under review.

| Component | CSS features beyond the shared base | Interaction |
| --- | --- | --- |
| Card | Grid or flex, gap, radius, fixed bounds, overflow, positioned SVG, optional native progress | Open detail on a card tap. Keep nested actions independent. Lunch scrolls inside its bounds. |
| Tile | Flex column, radius, fill, overflow | Open an area or detail. Keep the name under the glyph. |
| Chip | Inline content in flex, pill radius, minimum dimensions | Label a selection or toggle an action such as pause. |
| Switch | Flex, attribute selector, rounded track, pseudo-element with translateX | The whole row toggles. The sheet demonstrates a binary state with the Shed lights. |
| Slider | Native range, accent-color, pan-y, feature query for WebKit thumb, positioned pseudo-elements and percentage width | Drag or use arrow keys. Update the number and fill in place. No track animation. |
| Button | Flex, pill, outline, disabled state | A lock request changes to pending. The specimen tabs supply the response. |
| Navigation rail | Twelve-column grid, flex, current-page selector, pill indicator | Open a subview. Selected area, label and icon stay together. |
| Sheet | Flex, large radius, level 2 fill | Replace the left six columns with detail. Home returns in one tap. No backdrop. |
| List row | Flex, gap, border, rounded badge | Pair the status with its subject. A chevron indicates drill-in. |
| Banner | Flex, radius, status fill | Preserve the message when artwork fails. Tap the amber timer banner to stop that slot. |

**State contract.** Normal enables valid actions. Empty names the absence. Loading keeps geometry and shows text without a spinner. Stale retains the last reading and its age. Pending acknowledges a request and disables a duplicate command. Error names failure and offers retry where safe. Stale, pending and failed commands never imply a confirmed device change. The six tabs select examples independently of any backend.

## Parity map

The OP1043 inventory and linked-view addendum govern names and behavior. The samples demonstrate the language across the Home inventory. Tapping a destination opens a local sheet summarizing its contents. These sheets document route boundaries, without building the other Panel stories, embedding apps or implementing device commands. The demo selector and theme control are review tools.

| Inventory | Visible example and preserved behavior |
| --- | --- |
| H1 | Clock in h:mm, date, condition and daily forecast. Three days are sample data. No hourly strip. |
| H2–3 | Kitchen Sonos transport and Music Assistant destination. Swipe notices on release, step, pause or dismiss one. Rotation and auto-resume belong to the backend. A slow replacement keeps prior artwork. A missing or failed one leaves the notice on an opaque field with all actions usable. |
| H4–7 | Two garage states with individual Close, Stop, Open and camera in detail. Locks retain aggregate status, the mudroom exception, four individual locks, slider status and the backend's pending/error path. CCTV leads to nine tiles. Climate keeps current and target for both floors, humidity, four modes and four motion readings per zone. |
| H8–9 | The countdown opens its editor when no slot is active, paused or ringing. Otherwise render up to three ordered rows. +1 extends a snapshot, Cancel needs a second tap within three seconds, and Stop removes only the ringing slot. The one relay owns writes, finish times, expiry and voice behavior. No browser countdown or inferred expiry. |
| H10–11 | In-season lunch and rotation schedule keep their own space. Lunch switches to tomorrow after noon. Week, month and school selection are panel functions. The configured school list stays upstream. Retain last menus and partial schedule results on failure. |
| H12–13 | Vestaboard preview and configuration destination with hold for more-info in the source. Calendar includes per-day weather, seven local days, a target of three events in time order and every remaining event on the third event’s local day. Later days stay in detail. Four was the observed baseline. Date-only entries keep their calendar date. Timed entries use America/New_York, including after UTC midnight. Month and event management remain in detail. |
| H14–16 | Movies keeps detail, refresh, preference, dismiss and undo. Photos keeps filter, selection, transport and interval controls. Health keeps checker details, recheck, repairs, mutes, history, notes and a 180 s stale heartbeat. |
| H17 | All twelve subviews appear in deployed order, including Kitchen & Dining. Each opens its own inventory preview. Shed uses the deployed e-bike. Front Yard retains 19 picture positions. Primary alone includes an area thermostat. |

In the area inventory, the local slider demonstrates in-place dimming. Other source controls use more-info, represented here by a detail sheet. Preserve fan speed, individual shade open/stop/close and group scenes as distinct actions. The examples leave the full control layouts to their respective stories.

Music Assistant, CCTV, Vestaboard and Movies point to Wall Display in the source. Its CCTV copy lacks the unlinked view's watchdog. The study makes no assumption about watchdog behavior or cross-dashboard Back. The demo Home button is local. The source of the school season flag and a new client's Kitchen identity remain unresolved integration details. A selected fixture supplies each explicitly.

## Performance and verification

| Surface | Work on the interaction path |
| --- | --- |
| Every screen | One HTML file under 64 KiB, one inline SVG sprite before the first render, system fonts and zero subrequests. Native presses provide immediate feedback. No storage lookup, network, external icon, image decode or service response gates a tap. |
| Day and night | Four fixed lanes. Transport and notification actions replace only their card. Inline artwork never handles pointer events. No live streams, background rotation or per-second work. |
| Timer card and subview | Only the chosen snapshot occupies the slot. A timer action updates the slot. Cancel confirmation uses a short UI timeout. A user-requested ringing snapshot synthesizes one C6–E6–G6 cue in Kitchen mode, independent of the selected area. No repeating alarm. A blocked audio device exposes a sound action. |
| Sheet and review controls | Render the selected state only. The range and switch update in place. No hidden destination views, shimmer or animated shadows. |

For reproduction use Node with Playwright and its Chromium browser available locally. From this directory run `nice -n 19 node verify.cjs` or append `--capture` to regenerate the review PNGs. Captures use the host's system fonts. The check uses one offline touch-enabled desktop Chromium tab at 1× with reduced motion and muted output. It checks both themes, bounded controls, every sheet state, the route previews, timer markup and geometry, oscillator starts, blocked audio and notification interactions.

**Local evidence only.** Desktop Chromium 155 passed. Both profile fixtures render identical rows for 0–3 timers. The slot stays at (968, 136), lunch at (968, 432) and the rail at (32, 936), including during ringing. Only Kitchen starts notes on Home and on the subview. Paused-only and ringing-only both suppress countdown. Slow art persists while the message advances. Missing and failed art retain text, navigation, pause and dismiss.

The deployed baseline includes nested pop-ups and streaming views. No timing comparison, actual speaker playback, WebView compatibility or hardware approval is implied. OP1015 measurements still govern final CSS choices. A future authorized device check should compare cold icon paint, tap-to-feedback time and dropped frames on the same hardware and inspect readability at wall distance.
