# Panel client (OP1025, OP1119, OP1121, OP1133, OP1152)

Svelte 5, strict TypeScript and Vite, built for `chrome134`. It follows the
[architecture decision](../docs/architecture.md). Both the default read-only
client and the [LAN controls build](../runtime/README.md#lan-controls) use
the gateway on the origin that served the page. A view without data shows
whether the display is connecting, offline or signed out.

## Layout of the code

| Path | Holds |
| --- | --- |
| `src/core/` | Framework-free logic, tested under Node: `protocol`, `session`, `ws-transport`, `view-model`, `status`, `layout`, `theme`, `modules`, `router`, `telemetry`, `version`, `store`. |
| `src/shell/` | Browser wiring (`runtime.ts`), the module registry, the icon set and `ModuleSlot.svelte`, which gives each slot its own loader and error boundary. |
| `src/views/` | Home and its group cards, the room view and its group banks, the detail sheet, the state pane, the theme picker and diagnostics. |
| `src/styles/app.css`, `src/styles/kitchen.css` | The palette and shared component styles, followed by the four-column Home grid and the sheet positions. Rules that only one lazy view needs are in that view's `<style>`, or in `room.css` and `yard.css` for rooms. |
| `tests/` | Unit tests. `tests/fixture-gateway.ts` is the in-memory fixture of the wire protocol. It exists only for tests and is not part of any build. |

Routes are hash routes, so any static host can serve the build: `#/` Home,
`#/rooms/<slug>` for each of the twelve rooms, and `#/diagnostics`. Anything
else lands on Home.

## Views and the view model

The gateway view IDs are exactly `home` and `rooms/<slug>`, with the slugs
`shed`, `front-yard`, `back-yard`, `driveway-garage`, `entrance`,
`kitchen-dining`, `living-room`, `study-foyer`, `primary`, `cloffice`,
`kids-bedrooms` and `bed-bath-beyond`. Home and each room are separate views:
navigation sends `view` and the room shows only once its own snapshot lands.

A view's model is flat. Each top-level key is an opaque ID matching
`^[a-z][a-z0-9_]{0,39}$` and each value is
`{label, group, kind, state, attributes}`. `src/core/view-model.ts` checks
every entry field by field. On Home `group` must be one of the sixteen Home
groups, in a room one of `lights`, `switches`, `climate`, `sensors`, `covers`,
`media`, `doors`, `fans`, `scenes`. The parser keeps allowlisted scalar
attributes and checks optional fields for their intended groups. An entry that fails a
check is left out and counted (Diagnostics, "Entries shown and skipped"); it is
never replaced by a default. Room banks and most details keep key order.

### Calendar agenda

The gateway lays out the card on Home and writes its words (`home_card` in `calendar_layout.py`,
sent as `agenda` with the first entry). The client only fits the rows to the card and says how
many do not fit. One entry of the Home `calendar` group with state `on` or `off` and a readable
`start_time` is one event. Several entries may share a calendar's label. A
reading that is `off` with no start or message is an empty calendar. A
time with an offset goes on its New York local day, even on a PC set to UTC. A floating time and a date without a time keep the date as written. An
end is exclusive. An end that is missing, unreadable or not after the start is
left out, not guessed.

- **Home** lists whole days with each event's start and end. It begins another
  day while fewer than four events are listed. Within a day, hot tub chores
  come after everything else. The rows grow when there are few events. When
  space is short, chore titles shorten first, and rows that do not fit are left
  out and counted in the heading. A calendar that cannot be read is named on
  the card. Tap anywhere on the card to open Family Calendar. What is on now comes
  first in its day. The gateway sends the card anew when an event begins or ends
  and at midnight; while the link is lost it stays as it was, like every other reading.
- **Month** requests the current New York month from Home Assistant when
  the calendar opens. Whole weeks are shown, with the days of the months
  before and after it dimmed. The colors match the calendar filters. Tap a calendar
  to hide or show its events, or tap a date to see every reported event
  for that day on the visible calendars, including those behind **+N more**.
  A long title takes a second line when its day has room.
- **Week** shows the hours from 8 AM to 9 PM, and more of them only when an event
  lies outside. Events at the same time stand side by side. Whole days are on top:
  up to three, or two and **+N more**, which opens the day. A line marks the time now, behind the
  words of an event.
  Tap an event to open it. Tap an empty hour to add an event there. A display that
  adds none opens the day, as a tap on the name of a day does everywhere.
- **List** has a card for each event of a month with its place and notes. The
  forecast stands above the events of its day. The list opens at today.
- **All three** move with a sideways swipe or the arrows, by a month or a week, and
  by a day while a day is open. **Today** returns to the current one. The calendar
  icon is **Date range**: 1–42 days as a grid, with the two dates as its heading. Dates
  older than a minute are read again by themselves, so **Refresh** appears only
  after a read that failed. A change does not wait for such a read. It goes out at once,
  also when the sheet closes right after it, and an answer from before it is not shown.
  The gateway places the events and names the dates
  (`calendar_layout.py`). `src/core/calendar-range.ts` only fits them to the screen.
- **After a lost connection** the dates are read again by themselves. An open
  form stays as it was typed. Its button waits until the new connection has
  answered a read, and nothing goes out without a tap. If the display may no
  longer change events by then, the form closes and its text is gone.
- **The next seven days** of the live Home feed stand in while the calendar does not
  answer. The gateway sends them with Home, laid out as its own week, so the same **Week** and
  **List** draw them, with the colors of the calendars. They open by themselves if the initial
  month request fails, and with **Week** or **List** until the first answer. The keys that need the
  calendar keep their places and are off. The month is asked for again after 2, 4, 8 and
  16 seconds and every half minute. It comes back by itself unless someone has chosen one of the
  two, a day or an event: then only the keys come on, and the days that stay are read as well. The
  feed has no places, no notes and nothing to change, so an event has these from the calendar's own
  answer (`known` in `calendar-range.ts`, by its calendar, name and times). Without these days, as
  from an older gateway or when no calendar has a reading, the sheet says that it could not load the
  dates. That sentence follows the days as they come and go.
- **Texts** have no limit in the form. The gateway has one, and says so beside the
  button with the text still in place.
- **Access** depends on the current Home session. Viewers can browse dates
  and see event titles, times and recurrence. Only authorized controllers
  can receive locations, notes and editing options. Each calendar and
  event determines which actions are available. When a change is refused or
  not seen in the calendar yet, the form stays open with everything typed and a
  line beside its button says why. Both stay in view while a long form scrolls. It promises that another try only checks when the gateway said
  so. Leaving the form reads the dates again. See the
  [gateway rules](../gateway/README.md#calendar-browsing-and-editing).

The panel counts only reported events. An unavailable calendar may have
additional events. All test events are made up.

### Connected Home details

- Weather uses the current reading and up to seven daily forecasts. The card
  adapts to its position. Each day's bar shows its low to its high on one scale.
  A color always means the same temperature (the scale is in °F), and a ring
  marks the reading now. Open the card for the wind, the air pressure, the next
  24 hours and every forecast day. A source that reports no chance of rain shows
  the amount instead.
  Without a daily feed the current reading stands alone in the same large layout.
  Weather that has not been updated for three hours says since when, and loses
  the ring, because its reading is no longer the one now.
- Calendar matches each forecast to its date in the list, also while the next seven days stand in. A
  day without a forecast keeps its usual date heading. Multiple sources retain their labels.
- Movies shows up to 20 distinct releases per category from theaters, the movie and show libraries
  and upcoming releases. Home pairs up to four titles with their posters.
  Select a category or page with the arrows or a horizontal swipe. Tap a
  poster for its details or Media & Movies for the catalog. On an authorized display,
  Like marks a favorite, Dismiss asks for confirmation and Hidden titles
  shows the dismissed posters with Restore. A rating carries its source's logo, and the
  gateway picks the fresh or the rotten one. The catalog uses compact horizontal shelves. Posters use the same artwork as Home and load only in view.
  Titles, year and runtime remain readable when artwork is missing. A feed
  without artwork keeps the four text columns. Partial feeds show only reported listings.
  Tap a film to open its details above the shelves: ratings, certification, runtime,
  genres, director, release date, box office and tagline, each only when the movie list
  carries it. The details follow every refresh. A film that leaves the list says so.
  Back to titles or Escape returns to the shelves. Close dismisses the pop-up.
  On authorized displays the detail offers showtimes when available.
  Opening a film leaves its saved preferences unchanged.
- Cameras opens a full-screen 3×3 wall. Location names sit over the picture.
  With wall playback enabled, all nine feeds play as a single silent video.
  Tap a tile for that camera’s full frame. Back or Escape restores the wall,
  and the Home icon closes it. If the stream cannot start, **Snapshots**
  identifies the fallback grid. On installations with only selected video
  enabled, tap **Play live** in an enlarged view. Hiding the view stops media.
  The wall and an enlarged camera stay on screen until someone closes them. A feed that
  stops is opened again by itself, first after two seconds and in the end once a minute.
  A camera that carries sound opens muted and offers **Unmute**. The next one is muted again.
  See [runtime settings](../runtime/README.md#home-cameras).
- Notifications follows the active message on Home. Swipe, tap Previous or Next,
  or press the arrow keys to read another one, and Pause to stay on it. On a
  control display these move every display, as the deployed card does, and the bin
  dismisses the notice shown everywhere. A viewer turns only its own card. Either
  way the choice ends after ten minutes, or with Play. With no notices the card
  shows the publisher's idle picture. It never shows a bare count. Dismiss always
  means the notice on screen, also while a newer one still waits for its picture.
  The pop-up turns the same way, for that reader alone. Back to live follows
  rotation again, and so does a removed selection. **Dismiss…** in the pop-up asks
  first, and the pop-up stays at that notice while the displays turn. The question
  sends nothing, so they go on turning however the pop-up is closed under it. The
  answer is one request, the same as that of the bin on Home (`clear`).
  A missing image leaves the full caption available.
- `views/Carousel.svelte` is the one way to turn pictures on Home. The picture
  follows the finger, and the next one is fetched and decoded before it can
  appear. A picture that cannot be had leaves its caption over a placeholder and
  is asked for again, after two seconds and then every ten, without holding up any
  other. One that is only slow holds its caption back for three seconds at most.
  The pictures come from a store in `core/posters.ts`, so the
  pop-up shows what Home already has. Notices have their own, with a lower limit.
  The props are described at the top of the file.
- A matching kitchen timer and ringing indicator form one row. Ringing comes
  first, followed by running, paused and unknown timers. The fixed card can
  show the family countdown and its artwork when all matched timers report idle and silent.
  Incomplete groups retain ordinary readings.
- Countdown follows the active family event and lists up to 32 published
  countdowns. The single-publisher detail pairs the active countdown with
  its existing illustration. It uses the remaining time from AppDaemon and shows target
  dates in New York time when available.
  Its editor takes any words for title, subtitle and picture. A saved row that
  it cannot show or that is too long stays in the list with the reason: it can be
  deleted there and nothing else. Without a title to show it is "Countdown 3", by its place.
- With all four entry locks configured, Locks follows the wall display's
  expectations. Three normally lock and one normally stays unlocked.
  All OK means their readings match those expectations. Tap for actual
  readings, including which lock normally stays unlocked. A missing or
  unknown reading prevents All OK. Other lock sets show counts by state.
- Garage Doors shows each door's reported state in a fixed position. Tap
  the card to watch the garage and see the doors together. The marked
  garage camera starts automatically when live video is enabled, even
  with the nine-camera wall disabled. **Enlarge** grows the running picture over the
  whole screen, and Back or Escape returns to the doors. **Pause video** leaves the door
  controls alone. The viewer labels stills separately from live video.
  If the connection drops, the sheet stays, enlarged or not. An open question goes, and
  the keys and the picture come back by themselves with the new connection.
  While the sheet is open, a picture that ended is tried again after 10 seconds at most
  (the wall: 30).
- On a control display, confirm a door or lock action to start feedback
  on that button. Its pulse starts before the first sensor update. The
  reported position or lock state only changes with Home Assistant.
  A garage door asks on a line above its keys, which otherwise says how far it is open
  or since when. **Confirm** is always in the same spot there, where no key ever is, and
  the whole row of keys becomes **Cancel**, but for a **Stop** that is on offer: it stays
  and asks at once. So no tap that was meant for a key can start a door. **Confirm** for
  **Open** and **Close** takes no tap for 0.4 seconds after the question appears, nor
  until a finger that is there by then has left it that long.
  Nothing moves when a question comes or goes.
  A new reading takes the question back. **Stop** is available with a separate
  grant once the door reports motion. With that grant a door that stands half open
  offers both **Open** and **Close**, and a moving door the way back beside **Stop**:
  the opener stops it and then sends it the other way. A question about a moving door
  stays open while the door keeps moving that way, for the same ten seconds. It
  closes when the door comes to rest or turns, or the connection changes.
  When a question ends by itself, or a report changes the keys, **Open**,
  **Close**, **Lock** and **Unlock** take no tap until that door or lock has had
  none for 1.5 seconds. A late tap can therefore not start it again. **Stop**
  never waits.
  A lock that is jammed or unknown, or whose last request failed, offers both
  **Lock** and **Unlock**, as often as it takes. Here **Confirm** takes the place of
  the key that was pressed and **Cancel** that of the other one, so a place only ever
  confirms its own key. **Confirm** takes a tap a second after the last finger has left
  the row, and looks quiet until then. A lock that Home Assistant cannot reach offers neither and says so.
  Reduced motion keeps the progress indication without the pulse.
- Climate groups readings by thermostat. It shows the current temperature,
  mode, activity, humidity and the reported target or heat and cool range. The
  gateway sends these words finished. With a gateway from before that, only the
  mode, the activity and the temperatures are shown.
  On a display with a setpoint grant, the target can be set over the thermostat's
  whole range in its own steps, with − and + or by sliding. Heat/Cool has one
  slide for each end, and they stay two degrees apart. Presses in a row are one
  command, sent a second after the last. A slide is sent when the finger leaves.
  Mode, preset and fan are rows of keys with what the thermostat offers.
  A room that shows a thermostat has the same keys in the thermostat's sheet.
  What was asked stands on the keys at once, marked as asked, and stays until the
  thermostat reports it or somebody else changes it. A thermostat behind a cloud
  can report minutes later. After three seconds a line says that the change is
  not confirmed yet, and after five minutes the reported values return. Nothing
  is sent again. A change that was refused or never left says so and goes back.
- Lunch shows the selected schools together, whole and without a touch. It
  takes the largest type that fits. A crowded day runs its dishes together
  before the type gets small, and only a menu too long for the smallest
  size scrolls. The heading says which day the menu is for: today,
  tomorrow, or the next listed one. On a day off it says **No school today**
  and shows the first menu after the break. Tap Lunch
  for the Monday-to-Friday comparison, and turn it to any week with a menu.
  Every published school has a tab with its months, also one that is not
  selected. Tap a date for the full menu. Warnings identify stale menus and
  missing schools. If the full menus are unavailable, the detail can still
  show the seven-day rows. On a control display a school's page can also load
  the menu before or after the published one, and **Settings** chooses the
  schools. Both change every display. A menu can take a while: the buttons
  stay in place and grey, first with **Loading menu…** and then with a line
  that it is still on its way. After 30 seconds without one they come back
  with a line that says so. The menu opens by itself when it comes, also after
  that, unless the person has gone to another month. A tap is sent once, and
  only a refused read or a lost connection takes the controls away.
- Schedule shows today and the next school day with their dates. An amber
  clock marks an early release or a delay. On a day off the first row gives
  the calendar's reason, such as a holiday. **Schedule is not updating** or
  **School lunch is not updating** means the source failed; a day off never
  uses those words. Tap it for the six-day rotation: its rows are the periods
  of the day from 1. On a display with controls each class has its teacher and
  room, and the line above names the school. Lunch and
  Advisory, which the card leaves out, are muted. The legend gives the full
  course names, and the line above says when the schedule was last updated and
  whether both of its sources answered. Choose a date to see that day's note,
  classes and reported times. **Rotation** returns to the grid. A partial
  report carries a warning.
- Health on Home lists every dependency and check, faults first with how
  long they have failed, and rings the card in the color of the worst one.
  A dependency that is well shows its own sign, such as a cloud.
  The 1280 x 720 display keeps every fault and counts the healthy checks it
  leaves out. In a half-width place the card says only **All OK**, how many
  are failing, or **Unknown** when a check or the heartbeat is missing. The sheet shows the heartbeat age and groups checks that need attention.
  Tap a checker or dependency to see its reported status, last check time,
  passing count and individual results, with the names and readings of the
  house. The publisher may provide only
  counts for large groups. **Back to checks** returns to the list. A stale
  heartbeat or lost connection clears the results, including passing counts.
  **Alert history** has the newest 20 changes and notes across the published
  checks, each with a sign, and says how many there are. A display without
  controls sees **Note hidden** in place of what somebody wrote. The list
  identifies muted alerts and a check can report when its mute ends. A control display has the buttons of the Home Assistant
  sheet: **Force Re-check** for every check, **Mute 1d**, **Mute 7d**,
  **Mute** and **Unmute** in a check, and **Clear Alert History**, which
  takes a second tap. Each is sent once. What the sheet shows afterwards is
  the controller's own report, so a change that never happened never looks
  done. If a tap did not do what it says, a line in the place of the
  heartbeat gives the reason for eight seconds. A viewer sees the same
  readings without buttons.
  Where the gateway allows repairs, a check that its controller can repair
  also has **Repair**, which takes a second tap that names what it restarts,
  the **Auto-repair** switch and its delay. The controller counts from the
  start of an outage, so on a check that is not OK, turning auto-repair on or
  shortening its delay can start the repair at the next check. That takes a
  second tap, after a line that says so and names the device. A pending repair
  shows its countdown and a one-tap **Cancel** on every page of the sheet. A
  Cancel that arrives after the start says that it is too late. A Cancel only
  puts the repair off: the next failed check starts a new countdown, and the
  sheet says so. The delay can
  be stepped or chosen from a list, and the **Auto-repair** switch takes the
  one on the screen with it. A repair in progress and one that failed say so
  in the controller's words, with the time of the next try and a line for each
  fan, and a failed one has a sign of its own in the list. After a new
  connection the sheet asks the gateway again what it may do. The buttons come
  back by themselves, and no tap from before is sent.

A room or a sheet that waits for its first readings shows its frame and its
title. It says that it waits after 2.5 seconds and not before: an answer is
nearly always there sooner, and words that come and go are all that anyone
would notice. This one rule holds for every such word, also for the way back to
Home. Whatever says "Loading…", "Opening…" or "Connecting" has the class `wait`,
and `quiet` in `core/opening.ts` hides that class for the time. The time counts
from the opening, from a tap on a key, or from the return of the link. It does
not start again when one word takes the place of another, or when someone taps
while something waits. Words that tell of a fault, a refusal or the answer to a tap
("Saving…") do not have the class and come at once.

The file of a room, and the one that all sheets of Home share, come with the
first tap. If that takes longer than 0.3 seconds, `Late.svelte` shows the frame,
the title and Close where they will be.

A sheet with a layout of its own loads that layout when it opens. Until
then it shows only its header, and for Board, Movies and Cameras such a line as
well. If the header stays alone for a second, the
ordinary live text readings stand there while the file is on its way. They
come at once where the layout does not apply, such as timers without the
board or a list in a room. If the file fails, the sheet says that it could
not load (see Version reload).

### History

`History.svelte` shows what one device did in the last 24 hours. The gateway's
`/assets/room-history` route sends it drawn and worded: paths, places in percent and
text. The client only shows it and finds the text for the place a finger touches.
A number has a line with its lowest and highest reading. Any other device has a bar
in the words of its tile and a list of its changes, the newest first. A thermostat
has both, with its targets dashed. Each says when the device last changed. When the
answer is only a sentence, such as "Too many changes to show", the place of the bar
stays empty: an empty bar would say that nothing happened.

- The gateway puts `past` in the row of each device whose history this display may
  open, and `power` in a room's power readings. The client asks for nothing else.
- In a room it stands below the controls of every device sheet, before the reported
  attributes. A power tile draws the last three hours in its lower half.
- On Home it is at the end of the weather sheet, of an opened climate reading and of
  the Board's information, which lists the frames of the day. The music, garage and
  lock sheets have a **Last 24 hours** button.
- A display that only looks has the history of measured values alone: temperature,
  humidity, air quality and the weather. For every other device the gateway sends no
  `past` and no `power`, and refuses the question. Its power tiles show no line then.
  Of a thermostat it has the line of the temperature, with no bar and no list below.

It loads with the sheets and asks when it is shown, when the device changes and once
a minute. After a failed read the last picture stays, and says that it is not the latest.
Its place is kept from the start, so a sheet keeps its size when the history comes in. A
device sheet lists the last changes; **Earlier changes** shows the rest of the day.

The words in a room's header stay when the tile of the same device is hidden.
**Summary** in the room's Arrange leaves one out.

### Compact readings

Home uses `cardOrder` in `src/core/card.ts` to prioritize readings in
the space available. Climate shows thermostats first.
In the smallest positions, both thermostat rows fit under the total count.
The card uses a single reported target first, matching the detail. In automatic
mode with no single target, both bounds appear together even if the current
temperature is missing. Timers shows active
indicators, then running and paused timers, then the remaining timers.
The gateway can supply the current name of a running, paused or ringing
timer. Health gives priority to its heartbeat when it has exactly one
`input_datetime` reading. Other readings follow in key order. Equal
priorities keep their original order. The count includes every entry in detail.

`describe` turns an entry into words. For an ordinary row these are the gateway's
(`said`, see the gateway's README). A door, a lock, a cover, a timer and
a moment in time get theirs here, from the entry's own `state` and `attributes`
only, plus the local clock for times. A row that came without words shows its plain
state. `state: null`, `unavailable` and
`unknown` read "Unavailable" or "Unknown" for every kind, never "Off",
"Closed" or "Clear". The list below a reading in a sheet is the gateway's (`facts`);
only its times become a time of day here. An attribute that was not sent is not shown. A running
timer counts down from the `finishes_at` the gateway sent. The shared clock
ticks every second during a countdown. Otherwise it ticks every 15 seconds
when the Home preview can cycle through at least two populated shelves
and once a minute elsewhere. The Movies card
cycles through populated shelves in category order, showing up to four
titles as space allows. A shelf that was touched, or that a sheet or a room
covered, stays for a while, and the shelf after it is always the next one. Tap the card to browse all four shelves. A changed heartbeat also
refreshes the clock. The gateway reads the helper's wall time in the home's
time zone and sends its moment as `beat`. When the clocks turn back, the hour that runs
twice is told apart by when Home Assistant took the time over. The first
clock update more than 180 seconds after a heartbeat marks it stale. The
detail shows the reported time. If the helper leads the display clock by up
to five seconds, the reading says “Within 5s”. A larger lead or no `beat`
gives an unknown age.

### Home layout

Everyday follows the UniFi Connect dashboard (OP1334). The twelve room
shortcuts sit below all four columns.

| Column | Default cards from top to bottom |
| --- | --- |
| 1 | Weather with up to five forecast days, Music, illustrated Notifications |
| 2 | Garage, Locks and Cameras side by side, Climate, Timers or Countdown, Lunch, Schedule |
| 3 | Board, Calendar, Movies |
| 4 | Photos, then Health with the AppDaemon checks at bottom right |

Tap Board to put something on the Vestaboard. A display that may send opens on Pictures, one that may
not shows Queue: the controller's preview, source, remaining time and sleep schedule. Queue status
switches between the next items and the full reported sequence. Fallback frames resume before pending
frames. Upcoming automations appear in time order. Hold Board or choose More info for the underlying
readings. The preview shows what the controller selected. The physical display can differ while it sleeps
or after a failed write.

Once the program in [`board/`](../../board/README.md) keeps the board (`PANEL_BOARD_URL` of the runtime), Queue is another page, and
the old lists are gone. No display shows both. On the left is what hangs there, why, and until when, with **Skip this one** and, on a
board that knows a school, **No school today**, which asks first and then turns into the way back. On the right, under **Coming up**, is what
comes, each with its time, or "Waits", "Continues at" and "Again at" where that is so. A tap there only chooses. What can be done with the
chosen one is on the keys below, which never move: **Show it now**, **Sooner**, **Later**, **Remove**. **Clear the queue** asks first and
takes all that waits, at night with what goes on in the morning. While the board sleeps nothing can be shown, and the answer says until
when. What the board answers stands beside the heading: done, or why not. It has room for two lines, so the list never moves, and it
goes after 20 seconds, because later it may not be true any more. On the first level the line above the board says it all at once ("School day, until 8:00 AM. Then Weather"). The key
with the time has **After this one**, for a message that does not cover what hangs there. Automations begins with the quiet hours, and
then has each kind of card with how long it stays, how long it rests and its hours. The gateway sends all these words, keys included, so
`BoardDetail.svelte` only draws them. A viewer sees the same page without keys, and reads only what kinds of cards come: no title, no message.

Three large keys are for everybody, small children too. **Pictures** has ready drawings, those of the
season first, and a line for what AI should draw. **Words** has ready messages with a small drawing each,
ideas for AI, and a line for one's own words. **Paint** has seven large colors; the letters and the black
flap, which nobody can see on this board, are one tap away. The board stands on the left and shows what is
there now, or what was chosen, in a dashed line with the words "Not on the board yet". Send to board
is always in the same place. Its time is on the key beside it and opens there. "It is on the board now." is said once
the board has taken the frame, and "Sent. Check the board." where the controller is too old to tell. If it does not answer, that is said instead, and the controller tries again by itself.
What somebody taps leaves at once, also while a reading is slow, and also if the popup is closed right after the tap.
The words follow the house: they change when the board takes the frame, and end when it shows something else. Whatever
else says "On the board now" gives the reason too while the controller's frame does not hang there. When Home Assistant
reads the flaps back, the panel shows those, and they do hang there.

AI draws or writes for an idea, such as `Random film quote`, and only shows it. A person sends it. While it
works a few colors run over the board, everything else goes on working, and on another tab or after the
popup was closed a key leads back to it. Another one asks again: the last one stays on show until the next
is there, which is at once when AI has one left over and otherwise takes about ten seconds. Until then it cannot
be sent, a second tap asks for nothing more, and Stop or a failure leaves it as it was. Save idea makes a tile of the idea, and
Also by itself lets the automation use it too: that is off at first, and the line beside it says when the next one
comes. A failure gives its reason and never a stand-in, for ten seconds. Then the preview shows the board again,
unless somebody has begun something else. What changes by itself never brings another key under a finger: the row
below the preview keeps its places and widths, Try again stays until somebody does something, and the key that says
Stop, Try again or Another one is closed for the first second after it has changed. For the same reason a new idea is
the last tile until the popup is opened again, and the settings of an automation stay open after they were saved. When today's requests of one kind are used up, its keys are closed and
"AI is done for today" stands where an idea would be typed. The next reading after midnight opens them, which comes
with the next tab at the latest. Another one stays open, because it often has a finished one that costs nothing.
An AppDaemon before 1.33.0 has no such desk. Then one sentence says so and the rest works.

Library, Automations and Queue stand back behind them and appear when the controller grants them. Open a
copy from Library to edit a draft, or Edit to change the item itself. Library can be sorted and filtered by creator
and rating, and moves an item between Messages and Artwork. Sending the draft or
saving it is a separate step. Save changes goes over the item only while its own text or drawing is
open: what AI or a ready key brings is a new entry, and Undo has the item again. Undo goes back one draft with each tap, for each
tab on its own, and after the first it comes round to the last one again, so nothing that somebody wrote or painted is lost.
Pictures, Words and Paint each keep a name, creator and
rating of their own to save with, and a save that ends closes only its own form. The small
board preview leads back to Queue. Paint supports single taps and strokes.

Live value, in Words, puts a reading of the house in the text. Choose the card or
room, then the reading; each shows its value now. The text holds its name, such as
`Shed [Shed temperature]`, and the preview shows the line as it will hang. The board
gets new values every 1 to 60 minutes, 5 at first. With no minutes they are filled in
only when the message is sent. Only names from the list work: other brackets are left
blank, like any sign the board does not have. A saved message with live values shows
them in the library and opens as its text. A value that the panel cannot read is `???`,
and the board fills it in all the same. The gateway makes the lists, puts a name in the
text, draws the saved messages and tells what they say; the client draws only the line being typed.
`tests/board-live.json` holds lines that it and the controller must draw alike, and the
gateway's tests run the controller's own code on them.

Photos follows the published Immich frame. Every photo is shown whole. The
gateway draws one of another shape over a blurred copy of itself, at the exact
size of the picture, so the display scales and filters nothing. Only a picture
of more than 800,000 pixels is drawn smaller and enlarged. A control
display can swipe the picture or use previous, pause and next. All of them move
the shared frame, and a step pauses it, as on the original dashboard. The
neighbors load a moment after the photo itself, so a swipe already has its
picture. A viewer gets the picture alone and never loads a neighbor.

With photo settings enabled, tapping the photo or its name opens the frame and
Immich Fetcher together on a control display.
Any photo of the album can be chosen by its number, and the frame pauses on it. The
fetcher names the filter of its last fetch and the photos it brought.
The current filter stays at the top of the list with its saved position.
Tap a filter to edit its source, people, dates, or place. Use Preferences for
batch size, timing, favorite people, and location aliases. Playback changes
and explicit fetches apply immediately. Filter and preference edits wait for
Save changes. The editor loads on demand and stores no settings on the device.
Its fields, limits and words come from the gateway (`photo_form.py`), whose tests
hold them against what it accepts. `PhotoForm.svelte` draws both pages from them.
Other browsers can view the frame without access to the private settings.
The previous photo stays until the next one is loaded and decoded, also when a
new album starts. Under an open sheet the Home card rests and loads nothing.
Timers and Countdown share a single card. Active timers take precedence.
Both details remain accessible from the same sheet. While a timer rings,
a wall can stop that alarm directly on Home. The kitchen display, which the
gateway names (`PANEL_CHIME_TRACKER`), chimes from the start, also after its
storage was cleared. On another control display someone turns the sound on in
the Timers sheet. A room can chime without closing the room or adding a second
connection. Return Home to stop a ring.
Each school's lunch menu scrolls independently when it needs more room.
Tap the Lunch heading for details. After a swipe, Lunch and room lists settle on the
nearest line in browsers with `scrollend` and container units. Room alignment
also needs CSS `round()`. Older browsers keep native scrolling.
Icons use native SVG path attributes in the built
client so their shapes are available in Safari.

The header clock shows local time as `h:mm` with no AM or PM. Tap a card
to open its detail sheet. In **Arrange**, tap two of the twelve movable
cards to swap them. Each place keeps its size. Timers, Lunch and Schedule
stay fixed. Undo steps back through this visit's changes. Reset restores
the current default for this display and preserves the [theme](#theme).

The client saves each change immediately in `localStorage` under
`panel.layout.<display>.everyday`. The record stores the layout version and
an ordered list of stable group IDs. Older records omit the layout version.
An exact match for a previous factory order in one of those records loads
the current default. Other saved orders keep the relative positions of
eligible cards and drop the former separate Countdown slot. A new arrangement
that recreates an earlier default stays as chosen.

**Rooms** place their areas side by side as the original does. `core/room-plan.ts`
measures the sheet and picks the tallest row, from 56 to 132 px, with which the
whole room shows at once. A room that cannot fit scrolls by whole rows and says
"More" at its foot. A tap on a heading opens the group's detail. Device tiles show reported levels as a percentage and a background
fill. As on the original dashboard, tap a light, fan or switch by its name to
switch it, and tap its icon to open details. The original wires one tile the
other way round, and the gateway marks it with `iconSwitch`. Slide across a
dimmable light or fan and release to set the level. New readings leave a slide
alone, on a tile and in the details: a shade moves and a light fades under the
finger, and the release still sends the chosen value once. If the link, the
grant or the device goes meanwhile, nothing is sent and the tile or sheet says
"Not sent" and why, for 5 s or until the next command to the same device. On a
light, a fan, a shade or a speaker that note lies over the words, so a low tile
keeps its height; a lock or a door keeps its state beside it. Hold for details. The tile
shows the press at once and what was asked for until the device answers. A
second tap within 0.7 s does nothing, so a double tap cannot undo itself. With
nothing to switch, such as on a viewer display or an unavailable device, the
whole tile opens details. Garage doors and locks open details first and ask for
confirmation there. A grouped shade carries its scenes as buttons: Tilt Open,
Open, Privacy, Close. The gateway links a scene to its shade with `shade`,
`shadeOrder` and `shadeAction`. A single shade has open, stop and close,
and below them Tilt Open and Tilt Close when it reports both; its tile then takes
two rows. Pressed on a raised shade, the tile says "Coming down to tilt…". Down with its slats open, it says "Closed · Tilt 98%". A
speaker says what it plays, with its cover on the tile and in its sheet, and has previous, play or pause, next and mute in a
second row, and a volume button, which turns the tile into a volume slider until
it is tapped again or left alone for 8 s. A tile that fills a gap below it has its
keys in its second row, whatever they are. A room that would have to scroll for
that leaves its speakers one row with play and volume. A display sees only the
buttons it was granted. A tap activates any other granted scene.
The Front Yard map fills its sheet. A tap toggles a granted light and a hold
opens its details. An unlit light is a pale symbol on a dark disc, a lit one a
colored disc with a ring for its level, and a missing one a dashed ring with a
slash. List shows the named tiles beside the map, in its order. The gateway names no
headings for this room, so it has one for each kind of device. While the picture loads the
markers keep their places. After 2.5 seconds without one the list replaces them.
The header shows up to twelve facts with fixed labels and order when
the gateway matches the room's bindings. Values come from the same entries
as the banks. Missing readings keep their place as unknown or unavailable.
Rooms without matching facts keep their summary of available readings.
Rooms and details slide up from the bottom and leave a shaded margin at
the top and sides. Drag down from the handle or empty, non-scrolling space,
tap the margin or × Close, or press Escape to dismiss one layer. Closing a nested
detail preserves room scroll and focus. A swipe that has started closes: from the
release the sheet goes on at the speed of the finger and leaves within 300 ms. It
returns only when the finger goes back up, moves further to the side than down,
or rests near the start before it lifts. While a field for words
is open, or a form holds changes that are not saved (`data-unsaved`), a swipe
starts at the handle only, so nothing typed is lost. Every other way out uses the same motion. Nothing is taken away, and no
address changes, before the sheet is gone. The shade behind a sheet follows it. The header and room dock stay inactive
behind a sheet. For its first 350 ms a sheet or room takes no press, so the
second tap of a double tap neither closes it nor moves a control in it. Reduced motion skips the slide. CCTV keeps its full-screen wall.
The gateway serves one view at a time.

**A quick second tap** counts only where the same key still lies under the finger. For 350 ms after a tap, and 40 px
around it, a press on another key does nothing, and nor does one on the same key once it has another name ("Turn on"
became "Turn off"). The time starts again when a sheet that the tap has closed is gone, and with each
tap that is dropped, because a child taps on and on. From 1.6 seconds after the last tap that counted, one counts in any
case. A key's name is its `aria-label`, or its text without the numbers, so "+1 min", a step or "Next track" count
however fast they are tapped.
A key drawn anew with the same name counts as the same key. So a key whose row goes with the tap needs the name of
that row in its `aria-label` ("Cancel Printer"), or the next row's key takes the second tap.
A key that folds something, or asks its own question, and keeps its name calls `ending()`. The Board calls `ending(1000)`
where a slow second tap would replace, move or send something: after "Skip this one", because the same key then stands for the next card, after Edit and every other jump to another tab, when the
keys of a saved item come up and when they go. That holds for the place alone, so any other key works at once. A key of
the Board that turns into its question ("Delete for good?") is closed as a whole for the same second, and each further tap starts
that second anew: whoever taps on and on never answers it. A question that replaces what hangs on the board ends as well when
another message has come up there meanwhile. The rows of a
door or a lock (`entry-…` in `EntryControls.svelte`) have an order of their own, and the rule leaves them alone.
All of it is in `core/opening.ts`.

**Back to Home.** Home stays drawn behind a room with the readings it had when
the room opened. Nothing updates them there, because the gateway releases what
no display shows. The way back shows them at once: no notice, no other layout,
every control in its place. Until Home answers they are as old as the visit, so
the controls do nothing, the lock and garage cards are dimmed, no timer rings,
the health card leaves out how long ago AppDaemon reported, and its failing times
stay as they were left. A running timer counts on from the end time it was sent.
An answer that takes more than a second (`GRACE_MS`) is announced with the usual
notice, and after more than ten minutes away (`HELD_MS`) the notice is there at
once. Reconnecting, a silent Home Assistant and a sign-out are told at once, and
each of them drops the Home readings held behind a room.

**Link states.** A view with no data shows one pane: "Connecting" until the
first failure, "The panel cannot reach the house" after it, and "This display
is not signed in" when the gateway closed the socket with 1008, 4401 or 4403.
Retries continue in every state. A refused HTTP upgrade reaches a browser as
close code 1006. The client checks `HEAD /session` on that failure. A 401
clears held readings. An unreachable server, an error or a page from a proxy
leaves the stale warning in place.
An unsigned first visit opens the activation form. While values are on screen but may be
old, the header says so and the last values stay: while reconnecting, while
Home Assistant is not answering, and while a full model is awaited after it
answers again. The notice shows in Arrange too, beside the Arrange bar. A
refusal is the exception: the session drops its model, so a signed-out display
shows the pane and none of the earlier readings.

**What may no longer hold.** An open sheet or room covers the header, so the same
notice (`notice` in `shell/runtime.ts`) stands in the line of their title; in a room it
takes the place of the short readings, and in the narrow sheet of a device that of the
room's name. The state of a door, a lock or a door contact
is then marked `gone` as the view is read: `describe()` says "Last known: Closed", the
counts above the locks say "Last known" and never "All OK", and its card has no color
of a state. Home warns in its header and dims the lock and garage cards. When that has
lasted for three seconds, `main` takes the class `lapsed`, and one rule in `app.css`
turns every color of a state into the muted ink, on Home and in whatever is open. A
new session or a short break is over sooner and makes nothing blink. All of it ends
with the first full model after the break, not with the open socket. A new color with
a meaning belongs into that rule; `tests/home-return.test.ts` says so when it is missing.

**Selectors for browser tests** (`data-testid`):

| Selector | Element |
| --- | --- |
| `panel-home`, `panel-room` (with `data-room`), `panel-diagnostics` | The view on screen. |
| `nav-home`, `nav-<slug>`, `nav-diagnostics`, `rail` | Navigation. The current one has `aria-current="page"`. |
| `group-<group>` | A Home card or a room bank (`overview`, `area0`, `area1`, …), with `data-count`. On Home its wrapper has `data-place` (`0` to `11`, or `fixed`). |
| `entry-<key>` | One line, with `data-tone` (`on`, `idle`, `na`). On a device that can be switched this is the part that opens details, normally the icon. |
| `entry-<key>-power` | The part of a device tile that switches it, normally the name. |
| `entry-<key>-<control>` | A button on a tile: `shade_open`, `shade_stop`, `shade_close`, `key_tilt_open`, `key_tilt_close`, `tilt_open`, `open`, `privacy`, `close`, `playback` or `volume`. |
| `detail`, `detail-<key>`, `back`, `group-<group>-detail` | The detail sheet, its entries, Back, and a room bank's heading. |
| `device-detail` (with `data-kind`), `device-power`, `device-level`, `device-warmth`, `device-color`, `device-position`, `device-tilt`, `device-volume`, `volume-down`, `volume-up` | One room device's sheet and its controls. The other keys are the gateway's list (`details.keys`), drawn by `KeyRows.svelte`: a key's id is its command, such as `key_mute` or `play`, or `<command>-<value>` in a row that is one choice, such as `position-50`. A list of more than six names is closed until its line is tapped. A key can carry a second line that says what a press will do. `device-color` is the original's color wheel: the color goes around it, it gets stronger towards the edge, the middle is white and as wide as a key, a finger that leaves the wheel goes on along its edge, and only the release sends. A light that does not answer keeps it, grey. A TV on a sound bar takes no level, so its volume is the name of a row of keys. A slider shows only where the device reports it and this display may set it. A shade on its way takes any position, also the one it is passing. Tilt is grey with "Close the shade to tilt" unless the shade reports position 0, or a tilt above 0 while it stands still. |
| `arrange`, `arrange-bar`, `arrange-undo`, `arrange-reset` | Arrange mode. Cards carry `data-arr` (`movable`, `picked`, `fixed`). |
| `panel-state` (with `data-state`), `stale-banner` | `connecting`, `offline` or `unauthorized`, and the header notice. |
| `clock`, `date`, `room-count`, `room-scroll` | Header clock and room details. |
| `theme-open`, `theme`, `theme-close` | The Theme button (`aria-expanded`), the picker and Back. |
| `theme-noctis`, `theme-ha`, `theme-graphite`, `theme-everyday` | The palettes. The one in use has `aria-pressed="true"`. |
| `mode-auto`, `mode-light`, `mode-dark` | The modes, marked the same way. |

## Theme

The Theme button loads the picker on demand. The saved palette and mode
apply immediately at startup. It offers
seven palettes and three modes, and a choice applies at once, with no reload.

| Palette | Look |
| --- | --- |
| Liquid Glass (`glass`) | Translucent panels over a shaded blue canvas, with static highlights. |
| Christmas (`christmas`) | Evergreen, cranberry and gold with a static string of lights. |
| Princess (`princess`) | Rose, violet and gold, with the panel's own drawings. |
| Noctis (`noctis`) | Navy, after the Noctis theme of the Movies and Vestaboard pages, with tighter corners. The default. |
| Home Assistant (`ha`) | Neutral grays with the cyan-blue and amber of the original Home dashboard. |
| Graphite (`graphite`) | Charcoal and paper grays with a quiet steel accent. |
| Everyday (`everyday`) | The green the panel shipped with, unchanged. |

Each palette has a light and a dark side. Light and Dark fix the side. Auto
follows the device's setting, and its changes, through the browser's own
`color-scheme` handling: the client adds no listener for it. A browser with no
saved choice starts on Noctis in Dark, whatever the device prefers.

How it works:

- `src/styles/app.css`, `glass.css`, `christmas.css` and `princess.css` hold one block per palette. A block gives each role
  token (`--canvas`, `--surface`, `--high`, `--ink`, `--muted`, `--line`,
  `--primary`, `--selected`, `--attention`, `--error` and their `--on-` text
  colors) a light and a dark color with `light-dark()`, plus the two corner
  radii. Fonts, sizes and the layout are the same in every palette. To change
  or add a color, edit that block. A new palette also needs an entry in
  `PALETTES` in `src/core/theme-choices.ts` and its ID in `src/core/theme.ts`.
- `src/core/theme.ts` validates the saved choice at startup and applies it.
  `src/core/theme-choices.ts` names the choices and stores a new one. The
  runtime puts `data-palette` and `data-mode` on the document root. With
  neither attribute the stylesheet paints Noctis Dark, so the page has the
  default before any script runs.
- The choice is kept per browser in `localStorage` under `panel.theme`, as
  `{ v, palette, mode }`. Only a known palette and a known mode are written or
  read: an unknown value becomes the default for that field, and unreadable
  text becomes Noctis Dark. The key is separate from the layout keys, so Reset
  layout does not change the theme.
- When the browser blocks storage, the choice still applies and lasts until
  the page is loaded again. The picker says so, and so does the Theme row in
  Diagnostics.

The picker temporarily covers the view inside `main`. The header keeps any
connection or sign-out warning visible. The view stays mounted underneath,
so its detail sheet, scroll
position and readings are there again on Back. Opening it changes no gateway
view and no subscription. Back, Escape or a second tap on Theme closes it and
returns focus to the Theme button. Navigating to Home, a room or Diagnostics
closes it too. The Theme button is not offered while arranging. A palette
swatch is drawn from that palette's own tokens in the mode in use, and a mode
swatch from the palette in use: they show colors and corners, never a reading.

`tests/theme.test.ts` covers saved, unknown and wrongly shaped values, blocked
storage, the separation from the layout, every palette in every mode, and a
contrast of at least 4.5:1 for every text and fill pairing the stylesheet
uses, muted text included. It reads the colors from the stylesheet. How the
palettes look on a display is not covered by a test and needs a browser.

## Data source

One WebSocket to `/ws` on the origin that served the page. The address comes
from `location`. No origin, host, token or identity is compiled in, and there
is no build variable that selects another source. The same origin serves
assets, `version.json`, session checks and authorized media.

## Wire behavior

JSON text frames with camelCase keys. A frame that is not valid JSON, has an
unknown `type` or fails a field check is dropped and counted (Diagnostics,
"Dropped frames"). Unknown extra fields are discarded.

**Client to gateway**

| Frame | When |
| --- | --- |
| `{"type":"hello","version":1,"viewId":"home","requestId","build"}` | First frame on every connection. `viewId` is always `home`. `build` is the version of the running page, which the gateway writes to its log. After a close with 4400 it is left out, because a gateway from before this field refuses it. |
| `{"type":"view","viewId","requestId","given"}` | On navigation to a route with a gateway view, on a diff gap, and straight after `hello` when the current route's view is not `home`. A new request ID every time. Navigating to the view already requested sends nothing. `given` is there only while commands of cards have not ended: their numbers, at most 32 (see "Leaving a view"). It is left out unless the last snapshot said `given: true`, because an older gateway refuses it. |
| `{"type":"command","requestId","epoch","actionId","args"}` | At the tap, only while controls are enabled. `epoch` is the active epoch. Never queued, retried or replayed. A door or lock command also has `heard`, how many ms ago the last heartbeat or snapshot was read, if the snapshot says `heard: true`. The gateway refuses such a command when it comes more than about 3 s after the tap. |
| `{"type":"heartbeat","id","available"}` | Echo of each gateway heartbeat with the same `id` and `available`. |
| `{"type":"telemetry","metrics"}` | At most once per 60 s, only on a live session, and only with the six gateway fields listed under Telemetry. |

**Gateway to client**

| Frame | Accepted when |
| --- | --- |
| `snapshot` | `requestId` equals the latest `hello` or `view` sent on this connection, `viewId` equals the requested view, `epoch` is a positive integer above every epoch already accepted on this connection, `seq` is `0`, `schemaVersion` is `1`, `model` is an object and `available` is boolean. It replaces the whole model and starts a new epoch. The same request ID is accepted again under a strictly newer epoch: that is the gateway's recovery snapshot. Anything else is dropped and counted, with no resync and no reconnect: an earlier request (a view navigated away from), a replay, an equal or older epoch, or a view other than the one requested. Epochs may start again on a new connection. |
| `diff` | A snapshot is active (none outstanding) and `epoch` equals the active epoch. `seq == last + 1` applies: each key in `changes` replaces that top-level model key and each name in `removed` deletes one. `seq <= last` is dropped. `seq > last + 1` is a gap: the client sends `view` for the same view and ignores diffs until its snapshot arrives. |
| `result` | `requestId` matches a command still in flight. `accepted` keeps it pending. `confirmed` ends pending. `rejected` and `error` end pending with feedback. Results for unknown or finished requests are dropped. |
| `heartbeat` | Always. Sets upstream availability and is echoed. `available:false` disables controls and cancels pending commands. `available:true` alone never re-enables controls. |

**Controls** are enabled only when the socket is open, the snapshot for the
latest request has been accepted, the gateway reports upstream available,
liveness is not lost, and no outage has been reported since that snapshot. A
refused tap sends nothing.

**Leaving a view.** The next view is asked for at once, whatever is still on its way. So nothing
holds up the Stop of a door that is opened next. What was given on the view before still ends:

- Every command of a card gets a number (`session.give`), and each of its requests carries it in
  the header `X-Panel-Command`. Some commands take more than one: a timer is read first, and a
  notice is turned to before it is dismissed.
- The `view` frame names the numbers that have not ended. The gateway takes the requests of these,
  and of no others, for up to 10 s after the change. Its README has the rules ("Leaving a view").
- `session.keeps(epoch)` says for the same time whether a command begun on that epoch may go on.
  Nothing new can be given on a view that was left. A lost link ends all of it.
- A gateway from before this, after a rollback, is told nothing, and then `keeps` is never true. A
  command that still needs a request when the view changes is not sent there.
- A result that comes after the change shows nowhere. A sheet that opens over Home changes no view
  and stops none of these commands.

**Upstream recovery.** The gateway reports a lost Home Assistant with a
heartbeat `available:false`, then `available:true`, then a snapshot of the
current view under a new epoch that reuses the request ID of the `hello` or
`view` that opened the view. A short outage may arrive as `available:true` and
the snapshot only. The client:

1. On `available:false`: disables controls, keeps the last model on screen and
   cancels every unconfirmed command with the feedback "Home Assistant is
   unavailable. Change not confirmed." Nothing is re-sent. A later `result` for
   a cancelled command is dropped.
2. On `available:true`: keeps controls disabled and shows "Connecting." The
   epoch in hand predates the outage, and the gateway rejects commands on it.
3. On the recovery snapshot: replaces the model, adopts the new epoch and
   enables controls. A snapshot whose own `available` is `false` leaves them
   disabled until the next one.

If no snapshot follows `available:true` within five seconds, the client sends
one `view` for the current view. That request then has the usual five seconds
before the connection is replaced. Navigation during recovery sends its own
`view`, whose snapshot is the one that counts; the recovery snapshot of the
view left behind is dropped.

**Commands.** The tap sets pending and shows the optimistic value. One
command per action ID may be in flight. On `rejected`, `error`, disconnect,
upstream unavailable or three seconds without `confirmed`, pending clears,
feedback shows for five seconds and the display returns to the last
authoritative value. The feedback for a missing confirmation, a lost
connection and an outage says "Change not confirmed": the command may have
reached the device, so the client does not claim that nothing changed.
A door or a lock has no row to read this on while the link is down. Its five
seconds begin when the row is back, up to a minute after the link was lost. A
refused door or lock says "Nothing was sent": the gateway answers `rejected`
only before anything goes to Home Assistant.
`confirmed` ends the command and removes the optimistic value: the display is
the latest model again, and the next tap starts from it. The client does not
depend on the order of a `diff` and the `confirmed` result. A confirmation
reports a value seen at some point after dispatch, so it can arrive before the
`diff` that carries that value, after a later `diff` that changed the value
back elsewhere, or with both changes merged into no `diff` at all. In each
case the model is whatever the accepted diffs have made it, and `confirmed`
only ends the command. The test fixture happens to send the `diff` first and
`confirmed` second; nothing relies on that. Optimistic values are shown only
for the epoch they were sent in.

**Liveness and reconnect.** Any valid frame counts as liveness. Eight seconds
without one marks the session stale, closes the socket and reconnects; the
banner shows at once. A connect or view request with no accepted snapshot within
five seconds is abandoned the same way. Retries wait 250 ms, doubling to a cap
of 2 s; jitter only shortens the wait, and only for the first 40 attempts, about
a minute. Retries continue without any browser event. `online`, `pageshow`,
becoming visible and a touch retry immediately, and replace an open socket whose
liveness is overdue. The first attempt of a page is a socket. After a refused
one, `HEAD /session` decides: a 204 lets the next attempt open a socket, and
after any other answer or a failed request the next attempt asks again first.
Chromium holds new sockets back by up to five seconds after a row of failed
ones, even once the link is back, and does not hold plain requests. A request
without an answer within 1.5 s (`ASK_MS`) means a silent link, and the next
attempt opens a socket: Chromium would give the next request the same unanswered
connection. One socket exists at a time and frames from an earlier socket are
ignored. While stale the last model stays on screen with controls disabled.

**Keys of an open sheet.** A sheet asks the gateway once what this display may
do. When that read fails, `firstRead` in `core/first-read.ts` asks again after
about 2, 4, 8 and 16 s and then every half minute, and `FirstRead.svelte` says
so beside the title of the sheet, where it moves nothing. Only reads are repeated, never a change, and a 403, 404
or 422 ends it. If an earlier session of the same sheet had an answer, those do not end
it either: the sheet keeps what it holds, says that it is unavailable and goes on asking.
`sheetKeys` gives the sheet new keys with each new session, so a gateway that restarts
under an open sheet needs no touch. After such a gap each display waits a random second or
so before it asks. What was asked or armed in one session is never sent in the next. A
message within a session changes no key, so
a "Tap again" stands while readings arrive. Movies keeps the open title and the place in
its lists, and drops likes, hidden titles and showtimes until they are read again.

**Forms that outlive a session.** The Board, countdowns, lunch and photo settings keep
whatever is typed, drawn or chosen in them. The form stays, also while the link is away,
and every change is paused until the new session has answered. A display that comes back as
a viewer loses the draft with the form. The shared part is in `core/first-read.ts`:

- `sheetKeys` marks the old keys as `over` when the link goes, another session comes or the
  sheet closes. Whatever belongs to a session is derived from its keys, such as
  `let fresh = $derived((void keys, false))`, so it starts anew with the next one.
- `within(keys, request)` gives an answer only for as long as its session is there. After that
  neither the answer nor a failure comes, so nothing old can touch the form.
- `FirstRead` asks in each session. What it reads never replaces a draft. It tells what became
  of a change whose answer was lost, and nothing is sent a second time without a tap. A change
  that was refused is not among those: its message stays with the draft.
  - A countdown keeps its key when the gateway starts again, so the first reading takes the change along as `sent`,
    with the keys of the rows that were there. The gateway compares the rows and says what became of it (`said`).
    Its revision does not last, so a request that comes late from an old session is refused.
  - Lunch compares the list and the selection. A place in another list is another school.
  - Photos send the draft along as `check`. The gateway writes nothing and says `made` or `taken`.
- If somebody else has changed the same thing, the draft stays to be read and is not put on top of
  that: the sheet says so, and the gateway refuses the old revision.
- A number with a key of its own is a draft as well: the slide interval, and the two of the photo frame. Those two
  are not in a revision, so the gateway has nothing to refuse. The sheet compares them itself, and Set waits for the
  reload.

The Board has a queue for each session as well, so a change that still waited when its session
ended is refused and not sent late. A release loads the page anew only when nothing unsaved is
open, or ten minutes after the last touch (`data-unsaved`, see Version reload).

**Builds and permissions.** The default shell uses `ReadOnlyPanelSession`.
The controls build uses `HomePanelSession`, which keeps the current view's
grants. `CommandDesk` in `core/commands.ts` checks them before it submits a device
command. It loads with the first controls that need it. Diagnostics offers no commands.

**Telemetry.** The collector keeps ten integer aggregates on the device for
Diagnostics (`tapCount`, `tapP95Ms`, `tapMaxMs`, `longTaskCount`,
`longTaskMaxMs`, `longTaskTotalMs`, `heapUsedBytes`, `reconnectCount`,
`reconnectMaxMs`, `reconnectTotalMs`). They never go on the wire under those
names. `metrics` holds only the gateway's allowlist (`TELEMETRY_FIELDS` in
`panel/gateway/panel_gateway/protocol.py`), mapped in `toWireMetrics` and
applied by the session to whatever it is asked to send:

| Wire field | Range | Source aggregate | Sent when |
| --- | --- | --- | --- |
| `tapMs` | 0 to 60000 | `tapP95Ms`, the 95th percentile tap to paint | `tapCount` is above 0 |
| `longTaskMs` | 0 to 60000 | `longTaskMaxMs`, the longest long task | `longTaskCount` is above 0 |
| `longTaskCount` | 0 to 10000 | `longTaskCount` | always |
| `heapBytes` | 0 to 8589934592 | `heapUsedBytes`, the last reading | the engine exposes it |
| `reconnectCount` | 0 to 10000 | `reconnectCount` | always |
| `reconnectMs` | 0 to 600000 | `reconnectMaxMs`, the longest reconnect | `reconnectCount` is above 0 |

Each duration is the window's p95 (taps) or maximum (long tasks, reconnects),
never a total. A source that is absent, not a number, not finite or negative
is rejected: the field is left out, not defaulted. A value above the range is
sent as the range's maximum. Values are integers. No other key is ever sent,
and a report with no valid field is not sent. The gateway drops a whole report
for one unknown key or out-of-range value, so the tests pin the exact JSON
keys and both ends of every range. Tap samples are capped at 256. No text,
URL, entity ID or identifier is collected.

**Version reload.** The build computes one version,
`<release>+<digest of the build inputs>`, compiles it into the client and writes
it to `version.json`. The running client compares its own compiled version with
the served file at load and every five minutes. The first fetch is never the
baseline, so an old build that was cached or in flight during a deploy sees
the new version on its first read. If the file cannot be read, nothing happens
and it is read again at the next poll. A different served version shows
"Update ready" and loads the new build once there has been no touch for 60 s
and no command is pending. What was typed or picked in an open sheet holds it
too, until the sheet closes, but for at most 10 minutes after the last touch.
Typing needs no mark. A form that is changed with buttons or a slider sets
`data-unsaved`. A reload that had to wait for that reads
`version.json` again at the moment the display is idle and acts on that read
only: it reloads for the version served then, and not at all if the build is
no longer behind or the file cannot be read. Touch and pending commands are
checked again after that read returns, and a touch during it starts the wait
over. The load keeps the hash route and adds
`?panelVersion=<served version>&panelReload=<attempt>`, which makes it a fresh
document request and tells the next page what it was reloaded for and how many
times. A page that still does not match that version (a cached index, a
half-finished rollout) retries: it waits 2 minutes, doubling per retry up to
30, reads `version.json` again, and reloads only if that version is still
served, the display is idle and no command is pending. One version gets at
most four reloads in total; after that the page stays put until a different
version is served, which starts again at one. A page reloads at most once in
its life, so there is no loop. Nothing is stored for this, so it behaves the
same with browser storage disabled. An address with a target and no count
counts as one reload, and a count that cannot be read counts as used up.

**A script or style file that did not load.** Chromium keeps a failed script
failed for as long as the page lives, also when only a file that it imports
failed. A later tap cannot load it. A style file can load on a later tap, but
not after a rollout that removed it. So `runtime.ts` watches for a failed script
or style file of any view and hands it to the same watcher. The watcher reads `version.json` at once, and
every 5 seconds while the server does not answer. When it answers, the page
reloads by the rules above, with one difference: it waits for 2 seconds without
a touch or a key instead of 60 when no sheet, picker or arrangement is open. The
next tap then opens the card. If the file fails again after each reload, the
reloads come after about 2, 120, 240 and 480 seconds. The page then stays for
half an hour and starts the same series again, for as long as the file is
missing and someone opens a card that needs it. A file that is cut off halfway
is not seen, because the browser reports it as delivered.

Until then the view says that it could not load, and so does one whose file
gives no answer for ten seconds (`Lost.svelte`). A read of `version.json` is given
up after the same time, so the next one can find the server again. Rolldown moves the failure
handler of an `import()` to a place where a missing style file never reaches it;
`failuresOutside` in `vite.config.ts` moves it back, for every view. A room says
so in the middle of the dimmed Home, and "Opening …" there when its file takes
longer than a second. A sheet from Home says it under its own header, or in the
middle of the dimmed Home when the frame of all sheets is missing. The new page
opens the same room or sheet, so it comes back by itself. For that the page keeps
which card and which reading were open in `sessionStorage` (`panel.sheet`), and no
value of them. The sheet waits for the first answer of the house. Whoever has gone
to a room, pressed Home or opened the picker or Arrange by then keeps that, and the
sheet stays away. "Try again" asks for the new page at once, whatever the count says.
"Back to Home", a pull down on the message and a tap beside it return Home.

A rollout can take the file and the link at the same time. The message then stays
until the new page comes, also on Garage, whose sheet with content closes with
its session. The kept sheet opens with the first live session, once.
Another reload before that keeps it. Another sheet, another view or a refused
session ends the wait. A garage file that comes only after a new
session closes the sheet, so an old camera never stands beside new door keys.

A page that a reload opened carries the target and the count in its address. When
the next reload would have the same address, the page is loaded again in place:
going to the address that is already open only follows its hash.

## Checks

Run serially from `panel/client`, as CI does:

```sh
npm ci --no-audit --no-fund
npm run lint
npm run check
npm test
npm run build
npm run check:bundle
npm run build:controls
npm run check:controls
```

The bundle check sets the same gzip limits for cold Home and each navigation
after Home. Each can load up to 60,000 bytes of JS, 15,000 bytes of CSS and
150,000 bytes in total. The check follows the built HTML, scripts, preloads,
stylesheets and Vite manifest. It reserves unproven files on Home. If the
manifest lacks a reachable JS entry, Home carries the whole build.

Each loader counts its targets together with their eager dependencies, once
per file. For example, a sheet that imports Home does not trigger all the
other sheets. Only Home's eager dependencies count as already loaded. Each
navigation pays for shared lazy files even if another navigation could have
cached them. Imports in the same loader branch count together. This static
check cannot infer every runtime interaction between separate callbacks.
The [runtime checks](../runtime/README.md) verify Chromium's cold Home requests.

The checker also reports the whole packaged output, including every file
once. The viewer package ceiling is 190,000 gzip bytes. The controls build
allows 246,000 bytes for the whole package, including the editors for Photos,
Board, calendars and other cards. Each detail loads on demand. `chunkGroups`
in `vite.config.ts` puts related sheets in one file, because a file per sheet
compresses worse and takes more requests. The first tap on a sheet loads the
shared sheet file, that sheet's group and one of the two files that hold the
views' styles. Calendar, Schedule and Lunch share theirs with the rooms. No view
may use styles from both, or one tap loads more than 15,000 bytes. The first touch
loads the file `common`: what a press on a card does, and Arrange. No view with styles
of its own may join it, or a press would wait for those styles and fail with them.
`check:bundle` looks for that. Diagnostics and Music Assistant share the file `apart`,
which needs no sheet either. Rooms, the running timers with the ring, and Theme with the
dresses keep files of their own: a display with a dressed palette loads Theme as soon as
it starts. The editors use the current wall
session and fall back to readings on other browsers.
The default package ceiling for other callers stays at 150,000 gzip bytes. The CLI accepts
`--packaged-limit=BYTES` and the Node API accepts
`checkBundle(directory, { packagedLimit: bytes })`. This setting applies
only to the package. The Home and navigation limits stay fixed.

The build leaves out what Svelte does only on pages that a server has
rendered: the branches for hydration, and about 700 calls in the views that do
nothing without it (`whileHydrating` in `vite.config.ts`). It reads those
functions in the installed Svelte and stops if one of them may do more. It also
leaves out the list of slots that the compiler writes beside snippets (`mountOnly`),
and stops if a view uses `<slot>` or `$$slots`. A button's `type="button"` goes in the
same step and stays in the sources: only a `<form>` needs it, and the build stops when a
view has one, or a `<svelte:element>`, which may become one. Styles and scripts must not
look for that attribute, because it is missing on the page.

The compiler also writes code for cases that no view here has, and the build shortens it
(`asCalled`). `onclick={close}` is called with its event alone, because no handler reads
`this`. A snippet's parameter loses its default where every place that draws the snippet
passes it. And a component keeps the stores it reads by number instead of by name
(`storeKeys`).

In each built file the templates of its views stand together (`templatesTogether`),
because markup compresses best beside markup. The events that the views hear at the
root are one list in Svelte's own file (`collectEvents`), not one per view. Both
change where the code stands and not what it does.

The build gives the panel's own CSS properties, such as `--device-accent`, names of one
or two letters in styles and scripts alike (`css-names.ts`). Write the words in the
sources, each in one piece. `node css-names.ts` prints the short names, to read a
built file or an error from one. A name that the gateway sends or a browser test
reads stays a word: add it to `KEPT`. `tests/css-names.test.ts` finds one that is missing.

A lazy file calls what Home exports by its exported name (`sharedNames` in
`vite.config.ts`): `import{An}` in each of them, and not `An as n` in one and
`An as r` in the next. Only names inside the files differ from a build without it.
To prove that after an update, make a second build with `sharedNames()` taken out of
the list of plugins, and compare the two. The script gives the first difference of each file:

```sh
npm run build:controls -- --outDir /tmp/without
node scripts/compare-builds.mjs dist-controls /tmp/without
```

Beside each `import()` stands the list of files that the view needs (`viewNeeds` in
`vite.config.ts`), for `src/shell/load-view.ts`: it asks for them all at once and shows
the view when its styles are there. The lists are those that Vite would write into a table
in every file, in the same order, without Home's own script and styles, which are on the
page already. A build with source maps keeps Vite's tables.

A file with several views gives out each one as an object of its exports. Rolldown's helper
for these objects would be a file of its own that every first touch loads. The build writes
the objects out instead (`ownExports`) and leaves that file away.

### Keeping details out of Home

Home loads every module it can reach through a static import, whole: all the
exports that any view uses, not just its own. To add to a detail or room
without adding to Home:

- Put new functions in a `src/core/` file that only lazy views import, such as
  `notice-detail.ts` beside `notice-view.ts`. Never import or re-export that
  file from a module Home uses.
- Put new styles in the view's own `<style>`. Classes shared with its child
  components go in a `:global { … }` block there. First check that no view
  outside it uses the class.
- Keep component state raw: `$state.raw` with a replacement value, a callback
  instead of `$bindable`, and no default for an optional property. One
  exception puts 900 or more gzip bytes of Svelte's proxy code in Home, so
  `tests/build-config.test.ts` checks every component.
- Load a nested view with raw state and an effect, as `AccessDetail.svelte`
  does. The build stops on an `{#await}` block, see below.
- Check fields that only a detail reads in that detail, as for health reports
  and the class rotation. Home passes the object on.

Code in a separate file compresses less well, so moving it out of Home adds
to the package. Check both limits.

### What the build leaves out of Svelte

`svelte-runtime.ts` lists values in Svelte's runtime that never change in the
panel, because it uses no async components, `{#await}`, forks, `pending`
snippets, `settled`, `getAbortSignal`, `$state.eager`, `$inspect`, transitions,
`animate:` or custom renderers. The build writes them in, and the bundler drops
the code behind them: about 2,200 gzip bytes of Home and of the package.
The page is mounted once and stays, so what only `unmount` needs goes as well,
and so does what serves `<select multiple>`, a `<select>` with a `defaultValue`
and `style:…|important`. The bundles that browser tests build for themselves
(`runtime/tests/test-bundle.cjs`) put up many views in turn, so they keep
`unmount`. Rules of Svelte that the panel does run are left as they are.

- To use one of these features, take what belongs to it off the lists. Until
  then the build stops and names the feature.
- With another version of Svelte the build stops as well, and so does
  `tests/svelte-runtime.test.ts`. Read each listed place in the new source and
  correct the lists. Then make proof builds and run the browser suites on them:

  ```sh
  VITE_PANEL_SVELTE_PROOF=1 npm run build
  VITE_PANEL_SVELTE_PROOF=1 npm run build:controls
  ```

  A proof build keeps all of Svelte's code and compares each value whenever it
  is read or written. A wrong one empties the page and shows its name. When the
  suites pass, write the version in `REVIEWED` and build again without the
  variable. The image build never sets it, and both size checks refuse a proof
  build.
- The suites can also prove it on GitHub: set the variable for the `fixture` job
  in one commit of the pull request, and take it out again in the next.

Tests use a mock transport and Node's fake timers. No test opens a socket,
starts a browser or reads the clock.

The `panel-guardrails` tests run in `npm test` for OP1140. The R11 check
starts at the client entry, follows the Home route and registered card through
the slot boundary, and inspects the shell, fallback and in-place detail
templates. It checks text and icon markup, internal navigation, imports and
stylesheet assets, and the grid and overflow declarations that constrain the
three Home lanes. The R12 check inspects client styles for blur, backdrop
filters and layout-changing transitions or keyframes. It classifies direct scheduling
calls and checks the live timer defaults. Clock alignment can schedule a
short wait to the next minute, movie shelf or countdown boundary. Reconnect backoff
and version reload deadlines have separate, identified scheduling paths.

The test prints the Home templates, elements and slot sites, style files and
declarations, script blocks and files, and direct timer sites it inspected.
Seeded source variants verify that prohibited markup, styles and timers fail
and that missing entry, card or stylesheet coverage fails. These are static
regression checks. They do not resolve computed CSS, arbitrary component or
timer indirection, or the behavior of a newly introduced script abstraction.
Device idle cadence, layout, visual behavior and full R11/R12 acceptance need
runtime evidence.

## Browser smoke

Not run by the client story: it needs the gateway. Serve the build from the
gateway's origin and open it at 1920 × 1080.

1. With no gateway the page shows "Connecting", then "The panel cannot reach
   the house". No card, room or value appears. All requests are same origin.
2. With the gateway, Home shows fifteen cards, the local clock and date,
   and twelve room shortcuts. On the default layout, check Music below
   Weather, Notifications below Music and Health below Photos at bottom right.
3. Tap a card: its detail opens in place with every entry. Back returns.
4. Arrange: tap two movable cards and they swap. Timers, Lunch and Schedule
   say "Stays here". Undo, Reset and a reload keep or restore the order.
5. Tap each room on the rail: its own groups appear, a dense room scrolls, and
   a line opens its detail.
6. Stop the gateway: the header says "Reconnecting" and the last values stay.
7. Open Diagnostics and check the connection, command permissions and module
   fault count. The connected browser test in `panel/runtime/tests/connected.cjs`
   injects a one-time render failure and verifies recovery and the fault count.
   The dashboard has no failure injection control.
8. Edit `dist/version.json` to another valid value: "Update ready" shows, and
   with no touch for 60 s the page reads the file again and loads
   `?panelVersion=<that value>&panelReload=1`.

## Optional controls build

`npm run build:controls` writes `dist-controls`. Run `npm run check:controls`
for the same leakage and size checks as the default build.

The controls build receives permissions only in an admitted, current snapshot. Entry actions
require confirmation and a new snapshot invalidates existing gestures.

The bundled Roboto is made by `scripts/make-font.py` from the Latin variable font
of `@fontsource-variable/roboto` 5.3.1. The script holds the checksum of that file
and the commands to run it. It makes the same bytes each time.

- It keeps kerning, the standard ligatures and the weights 400 through 800. The
  weather value also uses 350, for digits, the minus sign, decimal punctuation and
  the degree symbol. The units and signs beside it keep a width of their own there.
- It leaves out what a browser does not read: hinting, the table of widths `HVAR`
  (`gvar` gives the same widths), the style list `STAT` and most names.
- It leaves out 31 signs, such as `€`, `§` and `¿`. Neither the panel nor the Board
  has them, and no text of the house did when this was made. When one does arrive,
  the display's own font draws it. On the wall that is a Roboto too.
- It draws on a grid of 1,024 steps in place of 2,048. All digits have one width at
  every weight, as before.
- A weight other than 400 leaves out each point that the browser places within two of
  those steps by itself. No outline moves by more than three thousandths of the text
  size, all changes together, and at weight 400 by less than one. Widths and kerning
  stay as they are.

`tests/font.test.ts` checks that the font has every sign the panel itself writes.
The license of the font is included in the image.
