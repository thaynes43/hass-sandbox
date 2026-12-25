# Connected LAN controls regression

From the repository root, after installing `panel/tools` Node dependencies,
Playwright Chromium, and the gateway/runtime Python requirements:

```sh
cd panel/client
VITE_PANEL_CONTROLS=1 npm run build -- --outDir dist-controls
cd ../..
export NODE_PATH="$PWD/panel/tools/node_modules"
export TEST_PYTHON="$PWD/panel/gateway/.venv/bin/python"
export PANEL_TEST_DIST_DIR="$PWD/panel/client/dist-controls"
timeout 140 nice -n 19 node panel/runtime/tests/connected-controls.cjs rooms
timeout 140 nice -n 19 node panel/runtime/tests/connected-controls.cjs home
timeout 60 nice -n 19 node panel/runtime/tests/connected-controls.cjs cards
timeout 90 nice -n 19 node panel/runtime/tests/connected-controls.cjs taps
```

CI runs each part as a step of its own: `rooms` on the runner of `views`, the others
on the runner of `sheets`. Each has a server and displays of its own. `rooms` holds the
lights, shades, thermostat, fan and media in their rooms, and the entries of Home. `home`
uses the cards of Home and their sheets, in two halves side by side (`HALVES`). Each half has displays
and a server of its own, and says how long each of its scenes took. The script stops when a scene is in
no half, or in both. `cards` is described below. `taps` taps twice on
the line of a long list, which opens or closes. The line may not move by a pixel, and the
list has to be in view. 80 ms apart the second tap does nothing, 520 ms apart it meets the
same line again, and neither sends a command. It does so in a speaker's room, from the
start and from the end of the sheet, and in Home's Music sheet. It also taps twice in two forms
of Home, on every entry of the dock, on "Close", beside a device's sheet, on a lamp, and on the
keys that somebody presses quickly on purpose: only those get both taps. In lists whose rows go with
the tap, ringing timers and waiting repairs, the next row may not take the second one, and a film's
"Dismiss" may not answer its own question. A child taps three, four or six times: on the dock, on
"Close", on keys that ask first and on "Cancel" of such a question only the first tap counts,
and then a slow one. Of three ringing timers such taps on "Stop" stop one: nobody silences the
next one unseen. After a double tap that
opens or closes something, the very next tap on another key has to count (`double-tap.cjs`).
Then it taps the arrows of the countdowns, the calendar and the films on Home again and again at
one place, 500 and 200 ms apart. Each stays under the finger. A tap on the rim of a card opens
its sheet (`arrows-stand.cjs`). All of it runs at 1280×720 and 1920×1080, six displays side by
side. Without a name the script runs every part in turn.

`TEST_PYTHON` can name another Python interpreter with the same dependencies.
Docker is unnecessary. The test starts local TLS and fake Home Assistant servers
on ephemeral loopback ports, then loads the production client through the real
runtime and gateway. It needs a controls-enabled client build with the runtime's
controls marker. The harness creates its private bindings, display map, controls
opt-in, TLS key and synthetic HA credential in one temporary directory.

Two browser contexts represent independently admitted LAN clients. Only one has
control authority. Both load a photo and Home camera stills. The checks cover no
writes on landing/navigation/detail or level preview; absent spectator and
ungranted-item controls; rejected spectator wire probes; exact power, brightness,
shade, thermostat, fan and media HA calls; pending UI after each service ACK; confirmed UI
only after a correlated HA state event; a second room with no grants; rejected
commands against the first room from that room; and Home lock/garage confirmation.
An entry's first press and cancellation both send no command. Its explicit
confirmation sends one exact fixed-target command. No live camera stream is opened.
Side by side with `rooms`, `garage-stop.cjs` moves the synthetic door in two parts, each
on a server of its own: the Home sheet, and the room with the lock. The door reports a
new position every 0.5 s. The check covers its Stop, a door that is sent back on its
way, both keys of one that stands half open, and somebody who taps on while the door
or a lock changes: no late tap may start it again. Before the lock's keys,
`lock-retry.cjs` takes the synthetic lock through a jam, an unknown reading, an outage
and refused requests: both keys, another try each time, and no accidental Confirm. Before
that, `link-lost.cjs` moves the door or the lock while the link is gone, with the locks
sheet, the garage sheet, the room and the door's own sheet open: its state is "Last known"
from the cut to the first reading after it, and no color says that it still holds. Run
these parts with `connected-controls.cjs door`, or `door all` for every pattern at
every pace.
In a third part the gateway stands still for 11 s right after Confirm on the garage card, in real time. The command
then arrives late: nothing reaches the door, the sheet stays, and "Connection lost" stands there for at least 4 s
beside the fresh state. `connected-controls.cjs stall 8,11,14` runs it alone, for as many seconds.
The other parts move the page's clock on instead of waiting. `page-clock.cjs` puts that clock in
and keeps it from going back, which Playwright's own does when it is busy: a tap that
was due then comes too early for the page, and a key that works looks broken. When one
of these parts fails, it prints the keys, the page's time and the last touches.
Fan keyboard preview and release run at 1280×720 and 1920×1080. Media play, volume
and pause each require their own correlated HA event. The browser measures
the Home volume bar and the slider at low levels, through preview and cancel.

The harness sets `PANEL_ROOM_DETAILS=1`, so the grants it expects are the ones the
gateway really sends with that switch and the shipped client really keeps. A second
room has a raised shade that tilts and a TV on a sound bar: Tilt Open, Mute and Off
each leave once and are confirmed by the device's own report.

After a swipe, a check lifts the finger without speed before it taps: about 16 ms a step,
and not the whole way in one jump. After a jump Chromium takes the next tap only to stop
the glide and sends no click. It does that on a plain page too, and sometimes even where
nothing can scroll that way.

The browser blocks external HTTP requests. For the mocked Music Assistant
card, Playwright pins the test wall's frame policy to a synthetic HTTPS origin
and fulfills one frame request locally after a tap. The check verifies the
sandbox, absence of a referrer, return to the player, and frame removal.
The request audit expects exactly this one exception on the wall and none
on the spectator. All other HTTP and blob URLs must carry the test origin.
The test leaves live Home card actions disabled, except in the part `cards`. Separate
runtime tests cover the gateway policy. That part has the actions on, and a second
speaker. In the kitchen's room the wall moves a track and lets the speakers play together,
one command each, while the spectator sees the track run and has nothing to hold. Then the display whose tracker reports the wall's address sounds
a ring by itself, and stops doing so when the tracker names another address. Beside it five displays on a clock that is
moved on use the Board. Two ask AI. One gets pictures: another one, a failure, the ten seconds its reason stays, a saved idea, and
the keys that close when today's count is used up. The other gets words after Edit, saves them as new, and sees when a
sent draft is no longer the one on the board. The third sends to a board that does not answer, falls asleep, or gets something else
meanwhile, and nothing it says may be untrue. It also sends while a reading is held back, and closes the popup right after the tap:
the frame leaves at once and once, and the late reading says nothing of it. The last two tap twice, 450 or 700 ms apart: on keys that ask, on saved items,
and on Edit with words or a painting of somebody's own, which one Undo has to bring back. One of them also taps on for three seconds. The replies are made up.
All command gestures, including deliberate denied probes, wait at least 550 ms
after that display's last observed outbound command. The real gateway limits
remain active. The fan reports six speed steps: Home selects 16%, End selects 100%.

On failure the test prints at most 16 KB of synthetic diagnostics: recent grants
and model metadata, rendered control IDs, recent intents/results, sanitized
browser errors and fake HA call/state summaries. DOM and peer reads have short
deadlines, and no screenshot or full HTML is emitted.

`PANEL_TEST_CONTROLS=1` is confined to this child process. Without it,
`browser_server.py` retains its strict unexpected-write failure and original
display admission. It clears an inherited `PANEL_CONTROLS_FILE` before making its
own temporary opt-in, so a private file cannot alter the read-only regressions.
The synthetic User-Agent identity selector exists only in this test ingress.

## Every sheet, and what is chosen in it already

`sheet-input.cjs` runs like the test above, with the same variables. It opens every
sheet and its parts on a control display with made-up answers, in two passes side by
side. A name runs one alone:

- `events` makes each kind of event that the controls of a sheet wait for.
- `chosen` (`chosen-again.cjs`) taps every key that is chosen already, once and then
  twice in a row, and goes through the others of its choice with two quick taps. It
  finds them by `aria-pressed`, `aria-selected`, `aria-checked` and `aria-current`, so
  a new key needs no line there. Nothing may load for ever, change or be sent. A
  switch may send one command. It then goes through Today, Previous and Next, opens
  each sheet with two taps, and ends Arrange and the room editor with two.

A new card on Home needs its line in `sheets`; without one the test fails.
