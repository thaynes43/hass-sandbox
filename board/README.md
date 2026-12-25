# boardkeeper

A program that decides what hangs on a split-flap board of 6 rows and 22 columns: relevant things at the right time,
nothing old, and what was interrupted comes back. Kid friendly is a rule here and not a theme.

**State: being built.** It shows nothing on a real board and has no code that could. The AppDaemon controller under
`appdaemon/apps/vestaboard_apps/` stays the only writer.

## How it thinks

A *source* has cards: the clock, the weather, a riddle. When the board is free, the core asks each source what it has
for this moment. Nothing automatic is made early and waits in a line, so nothing gets old there. Only what people send can
wait.

The core (`boardkeeper/core.py`) is a calculation. A state and a moment go in, the next state comes out, with the reason in words. It reads
no clock and no network. So a whole day is played through in a moment, and "what comes next" is the same calculation run
forward.

| Level | Example | Reaches the board |
|---|---|---|
| Clock | the clock | when nobody else wants it |
| Turn | quote, picture, joke | when the clock has had ten minutes |
| Its time | the weather at breakfast | at its time |
| Person | what somebody sent | at once |
| Reminder | something starts soon | over all others, five minutes at most |

A higher level interrupts a lower one. The same level waits. Only among the cards that have their time, the one that is over
soonest goes first: what helps before school does not wait for a birthday. What somebody asks to see now goes up over everything, and after a minute only
a reminder gets past it.

## The rules, each with a test

- What was interrupted comes back with the rest of its time if that is two minutes or more. What came by itself and was there
  for three quarters of its time was seen, and does not come back. The most important comes first, then the latest.
- It comes back as it is then and not as it was.
- Time counts only while a card really hangs on an awake board. Drawing it again gives no more time, and a program that stood
  still uses nothing up.
- Each card has an end. After it, it is not shown, wherever it waits.
- Nothing from a list comes twice in a day, and nothing comes again before all of the list has been there.
- By itself nothing interrupts a card in its first minute. A person may.
- While the board sleeps nothing is asked, made or used up. What people sent is there in the morning. What was to
  stay for the day is not.
- A source rests from the end of its last card. The one that has waited longest comes first. If somebody only looks at a card, that is
  not its turn.
- A source that fails stops nobody. A card that cannot be drawn goes, because nobody knows whether it is still true, and
  comes back when it can.
- A source that is gone or switched off takes its cards along. One can still look at a card of a source that is switched off.
- The same key is the same thing. It has its time once, and a double tap sends once.

## Write a source

A source is one class with `key`, `name` and two methods (`boardkeeper/card.py`):

- `offer(now, seen)` gives the card for this moment, or `None`. It must not wait for anything. `seen` says when each card last had
  its time, so that a list repeats nothing before all of it has been there.
- `draw(card, now, hung)` gives the flaps as they are now, or `None` when the card is not true any more.

A `fresh_until` stays the same for the same `key`. A card that names a time of day must be drawn anew in `draw`.
`tests/test_sources.py` asks every source the same questions. Put a new one in its list first.

What a source knows of the house it reads from `boardkeeper/house.py`, never from the network. `boardkeeper/home_assistant.py` fills
that in. It only asks. Of what gives no answer the house keeps what it knew, but weather no longer than two hours.

## The sources

| Source | What it shows | When |
|---|---|---|
| Clock | the month with today in it, the date and the time | when nobody else wants the board |
| Weather | the sky, now, high and low, wind, humidity | at breakfast and after school |
| Agenda | the next events of a calendar, as many as fit, and how many more | takes turns |
| Today | what belongs to the whole day, as a birthday does | once, on the day |
| Reminder | what starts within half an hour. What starts together is one card | once, over all others |
| Shelf | saved messages or pictures, the one not seen for the longest time first | takes turns |

## Look at a day

`uv run --locked python -m preview day.html` plays a made-up day of a made-up family and writes it as one page: the board at
every moment, why it shows that, what comes back and what comes next, and below it everything that went up, with its time. Open it
in any browser. The same command gives the same page.

## Look at a day

`uv run --locked python -m preview day.html` plays a made-up day of a made-up family and writes it as one page: the board at
every moment, why it shows that, what comes back and what comes next, and below it everything that went up, with its time. Open it
in any browser. The same command gives the same page.

## Work on it

```bash
cd board
uv sync --locked
uv run --locked ruff check . && uv run --locked mypy boardkeeper preview tests && uv run --locked pytest
```

This repository is public. No names, no calendar entries and no pictures of a real board belong in here, in tests either.
