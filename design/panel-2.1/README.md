# Panel 2.1 · Wall display design study

OP1033 · Proposed Material 3 roles for a 1920 × 1080 display at 1×. All examples use fictional content. Tom's visual review is pending. These files have no runtime or deployment role.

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
