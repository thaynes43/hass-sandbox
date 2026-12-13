# Wall Panel E0 Diagnostic

OP1015 part A supplies a single offline HTML file. Open [index.html](index.html)
directly, or serve those same bytes as `/probe.html` from an approved static host.
The file needs no build step. Its content security policy permits the two inline
blocks by hash and the embedded favicon. A restrictive server policy must also
permit those exact `script-src` and `style-src` hashes from the HTML's CSP meta
tag. A server policy that blocks all inline code or styles takes precedence over
the page policy. The page has no imports, backend, connections, or saved results.

## Read the page

Use the page in the foreground. Pick one sample at a time. Clear results before
starting a new set. Read out the number, unit, method and sample count. The page
keeps its own results in memory and clears them on reload.

- **Engine capabilities.** The values describe what the browser reports or can
  query. Device memory is approximate and the renderer can be hidden or masked.
  ES2022 checks two runtime APIs. WebSocket checks constructor presence. CSS size
  container checks test parser support. Firmware and SKU belong to the separate
  fact sheet. The page has no fields for them.
- **Taps.** Tap the target 30 times and watch its color or label change. The page
  keeps the latest 30 taps. Click-to-handler uses the browser's click timestamp.
  The next-frame estimate uses the second animation-frame callback after the
  acknowledgment changes, giving the browser an intervening paint opportunity.
  It includes refresh scheduling. Event Timing reports click duration to the
  next paint and splits out input delay and handler processing for matching
  entries. Entries below the browser's 16 ms reporting threshold can be absent,
  and durations are quantized. Report the counts for each method. The frame
  estimate stays available when Event Timing is absent or yields no entries.
  These intervals start at the browser click. Physical touch-to-pixel latency
  requires a separately authorized measurement.
- **Idle frames.** Leave the page untouched for the five-second sample. Read
  elapsed time, p50/p95 frame gaps, average FPS, and gaps above 33.34 ms. The
  long-task count uses completed entries entirely within the window. Per-minute
  rate is an extrapolation from the shown elapsed time. A zero count in one
  short run gives limited evidence about a full minute.
- **CPU calibration.** The v1 workload computes a fixed integer checksum for
  65,536 iterations, five times at most, one small trial per frame. A trial
  above 50 ms stops the remaining sequence. Use matching checksums and valid
  p50 timings from the same revision for an initial throttle estimate
  (`display p50 / unthrottled desktop p50`). Measure again at that throttle
  before using it in CI. Clock-rounded zeroes and early stops make the sample
  unsuitable for calibration.
- **CSS comparison.** The same small synthetic scene runs a plain control and
  then each effect independently. Apply time is measured through two animation
  frame callbacks, so it includes scheduling and a paint opportunity. The
  pacing sample lasts at least one second and shows the elapsed time and frame
  gaps. Compare the apply and pacing columns separately. This local scene
  supplies comparison evidence. The allowed CSS list requires device
  measurements and separate review.
- **JS heap.** The byte and MiB values are the engine's synchronous estimate of
  used JS heap. Read it before and after an isolated sample if needed. Unsupported
  readings are labeled unavailable.
- **Engine events.** The optional watcher counts browser-reported `online`,
  `offline` and `visibilitychange` events locally. For an authorized disconnect
  or sleep drill, start it first and read the counters afterward. A zero count
  reports no event observed while the page was running.

Record only the required scalar measurements, capability flags, and sample
counts. Leave raw user agent and renderer strings on the screen unless the
approved evidence explicitly calls for them. Keep household content, network
addresses, device serials, photos and screenshots out of the measurement notes.

## Checks

From the repository root, run the dependency-free Node assertions. They check
the CSP hashes and resource shape, then exercise the tap fallback, sample
boundaries, and clearing with simulated callbacks.

```sh
nice -n 19 node panel/probe/check.cjs
```

The browser runner is for the coordinator's reserved slot. Point it at an
existing Playwright 1.51 installation and its Chromium 134 cache. It launches one
muted Chromium, intercepts the hosted document at `/probe.html`, denies other
requests and WebSockets, then opens the local file with its context offline.
It prints desktop values and verifies the missing API paths. Fast taps can
produce zero qualifying Event Timing entries. After the normal measurements,
the runner clears the results and briefly pauses one tap in the debugger. It
requires Chromium to report numeric click duration, input delay, and processing
time, and prints those values separately as evidence of observer delivery.

```sh
NODE_PATH=/path/to/node_modules \
PLAYWRIGHT_BROWSERS_PATH=/path/to/browser-cache \
nice -n 19 node panel/probe/smoke.cjs
```

For an edited inline block, generate its SHA-256 digest from the exact bytes
between the opening and closing tags, including the surrounding newlines, and
update the corresponding hash in the meta policy. The Node check verifies both
hashes.
