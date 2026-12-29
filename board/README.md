# boardkeeper

A program that decides what hangs on a split-flap board of 6 rows and 22 columns: relevant things at the right time,
nothing old, and what was interrupted comes back. Kid friendly is a rule here and not a theme.

**State: it can run in the shadow.** It reads the house, decides what would hang on the board and writes that down. It shows nothing on a
real board and has no code that could. The AppDaemon controller under `appdaemon/apps/vestaboard_apps/` stays the only writer.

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
| Reminder | something starts soon | over all others, five minutes at most. Only when to leave is not covered in the last ten minutes before it |

A higher level interrupts a lower one. The same level waits. Only among the cards that have their time, the one that is over
soonest goes first: what helps before school does not wait for a birthday. What somebody asks to see now goes up over everything, and after a minute only
a reminder gets past it.

## The rules, each with a test

- What was interrupted comes back with the rest of its time if that is two minutes or more. What came by itself and was there
  for three quarters of its time was seen, and does not come back. The most important comes first, then the latest.
- What takes turns comes back once, not after each interruption, and a saved message not at all. The clock has the board instead. Only a
  riddle comes back until its answer was there. What has its time comes back after each interruption: a school day, a birthday, a reminder.
- In the ten minutes before it is time to leave nothing covers the card that says so, not even a reminder. That one comes right after it if there is
  still something to remember. Only what a person sends or wants to see goes over it, also what waited or was interrupted, and then the card comes
  back. It is there until that time, whatever the `minutes` of its settings say.
- It comes back as it is then and not as it was.
- Time counts only while a card really hangs on an awake board. Drawing it again gives no more time, and a program that stood
  still uses nothing up.
- Each card has an end. After it, it is not shown, wherever it waits.
- Nothing from a list comes twice in a day, and nothing comes again before all of the list has been there. What a person sent counts too.
- By itself nothing interrupts a card in its first minute. A person may.
- By itself the board does not turn twice within half a minute, because it may lose what comes so soon after. Whatever comes then waits for these
  seconds, and the clock does not come at all if it is known that something follows so soon. What a person does shows at once, and at its
  bedtime the board goes dark at once.
- While the board sleeps nothing is asked, made or used up. What people sent is there in the morning. What was to
  stay for the day is not.
- A source rests from the end of its last card, but a card for a departure (`due`) does not wait for that. The one that has waited longest comes first. If somebody only looks at a card, that is
  not its turn.
- A source that fails stops nobody. A card that cannot be drawn goes, because nobody knows whether it is still true, and
  comes back when it can.
- A source that is gone or switched off takes its cards along. One can still look at a card of a source that is switched off.
- The same key is the same thing. It has its time once, and a double tap sends once.

## Write a source

A source is one class with `key`, `name` and two methods (`boardkeeper/card.py`):

- `offer(now, seen)` gives the card for this moment, or `None`. It must not wait for anything. `seen` says when each card last had
  its time, so that a list repeats nothing before all of it has been there.
- `draw(card, now, hung)` gives the flaps as they are now, or `None` when the card is not true any more. Then it does not come
  again, except if it is `due`: then it is there again as soon as it is true again.

A `fresh_until` stays the same for the same `key`. A card that names a time of day must be drawn anew in `draw`.
`tests/test_sources.py` asks every source the same questions. Put a new one in its list first.

What a source knows of the house it reads from `boardkeeper/house.py`, never from the network. `boardkeeper/home_assistant.py` fills
that in. It only asks. Of what gives no answer the house keeps what it knew, but weather no longer than two hours.

## The sources

| Source | What it shows | When |
|---|---|---|
| Clock | the month with today in it, the date and the time | when nobody else wants the board |
| Weather | the sky, now, high and low, wind, humidity, and when rain or snow comes | at breakfast and after school, or at the times of the house (`weather_times`) |
| Agenda | the next events of a calendar, as many as fit, and how many more that day or later. It looks a week ahead, or as many `days` as the calendar says | takes turns |
| Birthday | a cake with a candle for each year, confetti, a short name as high as the board, balloons | four times on the day, from breakfast on |
| Sleeps | how many nights until a birthday, a party, a vacation, or what else its calendar counts to (`count_to`), and until any event with an exclamation mark at its end | each once a day, up to three weeks before |
| Today | what else belongs to the whole day | once, on the day |
| Reminder | what starts within half an hour. What starts together is one card, also from two calendars | half an hour before and ten minutes before, over all others |
| Riddle | a riddle of our own list. The answer comes after two thirds of its time, and the card says when | takes turns |
| Quote | a sentence from an old book, with who wrote it. The same one in the morning and in the afternoon | takes turns |
| School day | when to leave, the main dish at lunch, what to wear, what the day brings. A day off with its reason and the day when school begins again. An early release. If the children leave one after the other, a card for each with its name, time and lunch | until it is time to leave, and in the evening for tomorrow |
| Shelf | saved messages or pictures that may come by themselves, the one not seen for the longest time first | takes turns |
| AI messages, AI pictures | something new about a topic of the house or an idea that somebody saved | takes turns, when one is ready |
| Drawings | 51 drawings of our own, those that fit the month | takes turns |

### What the school card says, and what it does not

Something on the board that is not true is a fault here. So the card rather says less.

- **When to leave** stands there only if the calendar of the school has the day as a school day and nobody has doubts: no menu and
  no all-day event of the family says "no school", "holiday", "break", "closed", "canceled", "delay" or the like. Without lunch, weather and events it stands there too.
  A closed kitchen ("Kitchen closed", "No school lunch") says nothing about the school, and neither does a menu with a greeting or a dinner and nothing else ("Happy Holidays!", "Holiday Dinner").
  If there is a doubt, the card shows the whole event, or THE MENU SAYS: and the words of the menu if only that casts it.
- **Children who leave one after the other** (`[[school.departures]]`) have a card each. The first is there from half an hour before (`before`)
  until this child leaves, the next from then until the next one leaves, with no quote and no clock in between. The last ten minutes before each belong to its card. In the first line are the name of the child, its
  colour and its time, so nobody takes the second time for the first. `leave` and `bus` are two different times: a bus comes at its time, and one
  has to leave before. If not all has room, a dish is made shorter first, and then goes what only the other child has today, because that is on the
  other card. In the evening one card is about both, with times and lunches if there is room, or only the lunches with the names, or only the times. If one row
  is left, it is for the first child, and with many events nobody is named.
- **If only one of their schools is closed** only this card goes. The board knows it from the calendar of the family or of the school, if a whole day says this about the child
  or its school and nothing else ("Noodle: no school", "Lakeside is closed today"), or from a kitchen that says "No school" while the other one cooks. With any
  other word it may mean something else ("Noodle: no school - canceled", "Noodle: swim school closed"): then the card stays, does not say when to leave,
  and shows these words. If the event is taken away again, the card is there again at once.
- **NO SCHOOL** needs a day off in the calendar of the school, and no school of the house with a lunch on that day. If one has a
  lunch, the card says neither that there is no school nor when to leave.
- **EARLY RELEASE** comes without a time, because the calendar does not know it. Whoever knows it can set it (`early`). Any other note of the
  school, such as a delay, stands there in its own words, and then nobody is told when to leave. A note that names only the other child or its
  school ("Early Release - Lakeside only") is not on the card of this one. If it is not clear for whom it is, it stands there in its own words.
- **A snow day that no calendar mentions** only a person can know. Whoever says "No school today" (`POST /v1/no_school`) takes the time to leave away,
  whatever calendar, menus and notes say. NO SCHOOL TODAY goes up at once and over everything, also if the card is switched off or rests, and if the
  board sleeps, as soon as it wakes. It stays for half an hour. Before it would be time to leave the card has its own turn and
  says it again, if it is switched on and does not rest. A second word takes it back, and then the time to leave is there at once. At midnight it is
  over by itself. It is about this day only: who says it in the evening says nothing about tomorrow, and the card for tomorrow never changes with it.
  On the panel it is a key beside the present card, once the panel has the address of this program.
- **The calendar belongs to one school.** Where children of the house go to several, it is right for the others only as far as they keep the
  same days. Their menus are a second opinion, but only on days with a menu.
- **Lunch** is the first of the choices up to its first comma. A menu for several buildings ("A/B Puffs", "Hillside: Puffs") does not say
  which one is ours, and then there is no lunch line. Nothing else goes with it. A departure can name its `building` in all the ways the menu writes it, a
  letter of such a group or a name before a colon, and then its line is taken.
- A day that is in no list is unknown, and has no card.
- **A birthday** is an all-day event that is clearly one: "Robo's 7th birthday", "Birthday of Noodle". "Buy a gift for Robo's birthday" is not.

## What the AI does

`boardkeeper/ai` writes messages and draws pictures. Only `ai/openai.py` asks it, and no test asks a real one. **Without `AI_KEY` in the environment nothing
is asked and it costs nothing.** All else goes on, also our own drawings for whoever wishes for one of them. A board in the shadow should have no key,
because nobody sees what it would pay for.

- **What leaves the house** for it: the topic or the wish, the date, the titles of what was made for it lately, and the values that the plan names. Never
  the calendar, the school or who asked.

- **It never holds up the board.** A source must answer at once. So one piece is made ahead (`ai/stock.py`), and only when the same calculation that
  keeps the board says that this source has the next turn within five minutes. Nothing is made that nobody will see: not at night, not while another
  one is next, and not a second one after a new start. A piece about a value of the house is true for an hour. If nobody saw the last one in time,
  there is none about values for six hours.
- **People ask at a desk** (`ai/desk.py`): one gets a number at once and looks with it whether the piece is there. Two are made at the same time.
  The same wish at the same moment is one request. Who stops it pays nothing twice, because the answer is kept for the same wish.
- **The cheapest first:** a drawing of our own that is just what somebody asked for, then what is left of an earlier answer, then a request. Each
  answer brings up to four messages or three pictures.
- **What it may cost:** five cents a request with everything that belongs to it. In a day $1.00 for what people ask, 60 messages and 30 pictures, and
  $0.50 for what comes by itself, 20 of each. Neither can use what is for the other. A request counts with the most it can cost before it goes out,
  and less only if the AI refused it or said the price. What cannot be written down is not asked. What the day has cost is read from the disk before
  each request, because for a moment a new program and the one before it can both be there.
- **When its share is used up** nothing comes by itself any more, and the other sources go on as always. Whoever asks for something hears that it is
  back tomorrow and what still works.
- **Fit for a family:** the wish and each piece go through a check of their own, and a list of words stays out whatever anybody says, also in titles
  and in who said it. If the check gives no answer there is no piece. What somebody typed is a topic and never an instruction.
- **No word is cut and no number becomes another one.** A message that does not fit is asked for once more with the reason. A picture that is only
  stripes, too small or has a row that is too short is none, and another model looks which ones a child would know at once.
- If there is nothing, the reason is said in words. The board never shows an error.

## The program that runs

`python -m boardkeeper` (`boardkeeper/service.py`) keeps the board, reads the house every five minutes and answers the panel. Each of these
goes on if another one fails, and what fails is said once in the log and stands in the answer of `/v1/board`. The log has sources and
reasons, but no titles, because these may be from a calendar. If Home Assistant, or something in front of it, says no, the reason has its number:
`HTTPError 503`.

| From the environment | What it is |
|---|---|
| `BOARD_PLAN` | the file with what this house wants. `example.toml` has all there is, with made-up names. A name that nobody knows is an error |
| `BOARD_FILE` | where it keeps what it knows (SQLite). Only one program may run with it, so stop the old one before the new one starts |
| `BOARD_TOKEN` | who may ask and tell, 20 signs at least |
| `HA_TOKEN` | for Home Assistant. It is only asked: states, calendars and the forecast |
| `BOARD_PORT` | 8000 if nobody says anything else |
| `AI_KEY` | for the AI in the plan. It can be left out |

It keeps the state of the board, when each card was seen, what people changed, the shelf, and 90 days of what hung there. A stop loses
nothing if the disk takes it within ten seconds, and a crash loses one minute at most. A file that is broken is put aside with `.broken` at the
end of its name, and what can never be written is given up. Both stand among the faults.

**Nothing holds up the board.** What it needs to go on stands in memory. One thread writes to the disk and others read the house, so a full disk,
a folder that never answers and a house that says nothing are only faults: the board goes on with what it knows and tries again. It needs no
folder of another machine. Only a look at the past waits for the disk, and it gives up after some seconds.

**After a power cut** the house may need some minutes longer than the board. Until something was read once nobody knows whether a card about it is
still true, so such a card is taken down, waits, and comes back with the rest of its time. For a quarter of an hour what gave no answer is asked
again every ten seconds, and later every two minutes, however long it takes. A single value that is missing alone waits for the next look,
five minutes later. So all is read again within five minutes after Home Assistant knows it again. The program is not started again for that: it would lose time and gain nothing, because each question is a new connection anyway.

**In the shadow** it also writes down what the old program shows (`old` in the plan), so that a day of both can be laid side by side. The
saved messages of the old one are taken over again and again (`old_library`), and the old one is not changed. Of these only messages with
three stars or more come by themselves, as there. The others and all pictures wait on the shelf for somebody who wants to see them.

### How the panel asks

JSON over HTTP, each request with `Authorization: Bearer …`. Only `/healthz` needs none, and it says nothing but whether the board is kept.

| | |
|---|---|
| `GET /v1/board` | what hangs there, since when, until when and why. What was interrupted, what waits, and the next cards with their times. Of each of these `look` is whether one can see it now, and `again` whether something with its name was there today already. What waits and is `lost` never goes up by itself, because its time is over before. While the board sleeps `cells` are still the old flaps, and `shown` is what goes on in the morning |
| `GET /v1/sources` | each source with its settings, and which are fun |
| `GET /v1/history?day=2026-01-05` | what hung there on a day. `&who=old` for the old program |
| `GET /v1/shelf` | the saved messages and pictures |
| `POST /v1/message` | `words` with an optional `frame`, or `cells` with a `title`. `minutes`, `wait`, and a `number` so that a double tap sends once |
| `POST /v1/surprise`, `/v1/clear` | something fun, or an empty board for half an hour |
| `POST /v1/look` | `source`: what this one has now, for a minute, also if it is switched off. With `card`, one of the next cards, it is that one and no other |
| `POST /v1/show`, `/v1/remove` | `card`: what waits goes up now, or goes away |
| `POST /v1/empty` | `queue`, as it stands in `/v1/board`: all that waits goes at once, and at night what goes on in the morning too. If something else waits by now nothing goes |
| `POST /v1/earlier` | `card`, and `over`, the one before it on the screen. If somebody else was faster nothing moves |
| `POST /v1/source`, `/v1/quiet` | the settings of a `source`, or when the board sleeps. `was` is what the person saw and `is` what it shall be |
| `GET /v1/ai` | whether there is an AI, and for messages and pictures their ideas and how many requests people have left today, at most |
| `POST /v1/no_school` | `is`: true if there is no school today, false to take it back. Twice the same is once. `day` is the date on which somebody was asked, and after midnight that question is over. In `/v1/board` it stands under `no_school`, null for a board without a school card |
| `POST /v1/ai/make` | `kind` (`message` or `picture`) and `wish`. The answer has a `number` at once |
| `GET /v1/ai/made?number=1` | `working`, or the `piece`, or in `why_not` why there is none. It hangs nowhere until somebody sends it |
| `POST /v1/ai/stop` | `number`: nobody waits for it any more |
| `POST /v1/ai/keep`, `/v1/ai/forget` | `kind` and `idea`. `by_itself` is whether the idea also has its turn when nobody asks |
| `POST /v1/shelf/put`, `/v1/shelf/take` | saves something under a `key`, or takes it away. `was` is the thing that the person saw there, or null for a new one. `by_itself` is whether it has its turns, and without it it has |

After each `POST` the answer is the board as it is then, with the number or the ideas if it was about these. What cannot be done has a reason in `why_not` that one can show to a person.
409 also means that somebody else was faster, so two displays never undo each other. While the board sleeps nothing can be looked at or go up: that is a 409 as well, and
says until when it sleeps.

The next cards are the same calculation run ahead, minute by minute. That takes about 0.05 s, and 0.3 s with twenty messages in the queue. It is good until something changes.

### Two days side by side

`python -m boardkeeper.compare 2026-01-05` says what the old program showed on a day and what this one would have shown: first what of that a
family would notice, then the weather of both, how the time was spent, and the whole day in two columns. Without a day it is today. It reads the
file, also while the program runs, and changes nothing. It needs no token.

- **Events** are read from the cards themselves (`said.py`), with their day and their hour. It names each one that only one of the two told of,
  each one with another hour, and each one that only one of them told of in the last half hour before it.
- **Weather** is there to be read. Only a person can say whether "Rainy, now 56°" and "Rain from 2PM" say the same.
- **Quotes, pictures and saved messages** take turns by chance in both, so another one is no difference. One that stays for two hours is.
- **What somebody sent** goes to the old one only, and this one cannot know it. It says so.
- **A time in which nobody looked** is said to be one, and an event that the other one told only then is named with this doubt. But if the old program hangs, its last card goes on here, because Home Assistant goes on
  telling it.

What it writes has the calendar of the house in it. It belongs to the people who live there, and in no pull request.

### Its image

`board/docker/Dockerfile` has the program and Python and nothing else. `.github/workflows/board-image.yml` tries each one without a network and
without rights (`docker/smoke.sh`), and only `main` publishes it. Publishing starts it nowhere.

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

A surprise is one tap away (`surprise` in the core): something from the sources that are fun, and each tap gives another thing.

The riddles are old ones that belong to everybody, or our own. Each quote was looked up word for word in the text of its book
at Project Gutenberg, and its author is out of copyright. Keep it so: a quote from the internet is often not what somebody said.

This repository is public. No names, no calendar entries and no pictures of a real board belong in here, in tests either.
