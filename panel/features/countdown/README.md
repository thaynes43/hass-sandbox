# Countdown comparison

This is the offline timing and rotation portion of OP1053. The panel still
displays the countdown that AppDaemon publishes. The candidate runs only in
tests. The clock has no schedule, media, service calls or runtime flag. Local storage is exercised separately below.

The [reference](../../gateway/tests/countdown_reference.py) loads the reviewed
CountdownApp from this checkout with an in-memory recorder and a fixed civil
clock. The [candidate](server/source.py) calculates the result independently.
The [comparison](../../gateway/tests/test_countdown_shadow.py) checks state,
visible count, rotation cursor and the projected rows sent to the view. A
deliberately wrong rotation must produce a difference while leaving the
publisher's active row in place.

Use Python 3.12 and the locked gateway environment. From the repository root run

```sh
nice -n 19 panel/gateway/.venv/bin/python -m unittest discover -s panel/features/countdown -p test_source.py
(cd panel/gateway && nice -n 19 .venv/bin/python -m pytest -q tests/test_countdown_reference.py tests/test_countdown_shadow.py)
```

The publisher accepts signed positions. With two visible rows, position -1
shows the last row. A rotation moves to position zero and shows the first.
A publisher-only change runs the gateway checks in Panel CI.

Each tick has one fixed local time. A future target under a minute away
shows zero minutes. The target starts a 24-hour civil window labeled NOW.
The row expires at the end of that window. Both sources count local days over
clock changes. The publisher cannot subtract its naive clock from a timestamp
with an explicit offset. The candidate rejects those targets.

The comparison uses trusted synthetic inputs. It does not cover a clock
changing during a tick, storage or edits, image generation, timer scheduling,
or live comparisons. Review the [coexistence rules](../../docs/architecture.md#coexistence-permission-and-rollback)
before any deployment or source change.

## Isolated edit and storage comparison

The editor is mounted only by the [offline browser exercise](../../runtime/tests/countdown/check.cjs).
It sends drafts through a callback. A test peer applies each edit to a
temporary SQLite database and compares it with the checked-in AppDaemon
handlers in memory. The browser never opens a network connection. No
production store, endpoint, process, schedule or second writer is enabled.

The exercise covers adding a title, subtitle and local minute, revising the
title, refusing a stale save from another screen, retaining that draft,
changing the rotation interval, invalidating an open delete confirmation,
reopening the view and confirming deletion. Each exchange reopens the store.
A separate Python replay runs even on publisher-only CI changes.

The same run draws made-up titles over a picture at the size of the Home card
on both displays and of the editor's preview. A title, its second line and the
time stand where the wall card puts them. If they would leave the card, they
move in just as far as they must, and a title with too many lines gets smaller
letters. The time also stays above the dots at the bottom of the Home card.

The comparison is limited to accepted, normalized editor inputs. The editor
trims titles. A raw AppDaemon call could preserve surrounding whitespace or
accept data the editor rejects. New IDs are assigned by the store and
replayed to the reference. A missing ID on an update is a conflict. The
store accepts up to 100 entries and intervals from 1 through 120 seconds.
The editor does not import an existing state file, change artwork or style,
select an active entry, or start a timer. The current publisher stays in use.

With the locked CI dependencies and Chromium installed, run from the repository root

```sh
nice -n 19 panel/gateway/.venv/bin/python -m unittest discover -s panel/features/countdown -p 'test_*.py'
nice -n 19 panel/gateway/.venv/bin/python -m pytest -q panel/runtime/tests/countdown
NODE_PATH="$PWD/panel/tools/node_modules" nice -n 19 node panel/runtime/tests/countdown/check.cjs
```
