# Countdown comparison

This is the offline timing and rotation portion of OP1053. The panel still
displays the countdown that AppDaemon publishes. The candidate runs only in
tests. It has no schedule, storage, media, service calls or runtime flag.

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
