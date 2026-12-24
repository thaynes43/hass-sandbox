<script module lang="ts">
  // Outside the card: Home leaves the page behind a room, and the shelf is still there on the way back.
  const turn: ShelfTurn = { time: 0, next: 0 }
</script>

<script lang="ts">
  import { untrack } from 'svelte'
  import { accessCounts, accessFlag, garageName, type AccessStatus } from '../core/access-view.ts'
  import { planGlance, PLACE_ROWS } from '../core/weather-view.ts'
  import { timerCard } from '../core/timer-view.ts'
  import { countdownScenes, listedCountdowns } from '../core/countdown-view.ts'
  import { previewCue } from '../core/agenda.ts'
  import { planCard } from '../core/card.ts'
  import { climateGlance } from '../core/climate-glance.ts'
  import { GLANCE_MS, movieGlance, turnShelf, type ShelfHold, type ShelfTurn } from '../core/movie-view.ts'
  import { noticeCard } from '../core/notice-view.ts'
  import { EVERYDAY_LAYOUT, LABELS } from '../core/layout.ts'
  import { accessState, boardNote, describe, healthFact, healthReadings, isCheck } from '../core/view-model.ts'
  import { bannerText } from '../core/status.ts'
  import { civilToday } from '../core/civil.ts'
  import CalendarGlance from './CalendarGlance.svelte'
  import ClimateGlance from './ClimateGlance.svelte'
  import CountdownGlance from './CountdownGlance.svelte'
  import PhotoGlance from './PhotoGlance.svelte'
  import { photoFrame } from '../core/photo-reel.ts'
  import BoardFrame from './BoardFrame.svelte'
  import ScheduleGlance from './ScheduleGlance.svelte'
  import LunchGlance from './LunchGlance.svelte'
  import HealthGlance from './HealthGlance.svelte'
  import TimerGlance from './TimerGlance.svelte'
  import WeatherGlance from './WeatherGlance.svelte'
  import MovieGlance from './MovieGlance.svelte'
  import NoticeGlance from './NoticeGlance.svelte'
  import MusicGlance from './MusicGlance.svelte'
  import Icon from '../shell/Icon.svelte'
  import { arrange, detail, homeHeld, themeOpen, now, movieDeadline, pickGroup, route, session, slotOrder, homeView as view } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  // Rows that fit under the heading in each place, and in each fixed card.
  const FIXED_LINES: Record<string, number> = { timers: 6, lunch: 7, schedule: 2 }
  // All four columns now have similar widths.
  const perLine = 32

  const LOCK_ICONS: Partial<Record<AccessStatus, string>> = { unlocked: 'lock-open', moving: 'lock-moving', jammed: 'alert', failed: 'alert' }

  const group = $derived(slotId.slice(slotId.indexOf('.') + 1))
  const place = $derived($slotOrder.indexOf(group))
  const source = $derived($view.byGroup[group] ?? [])
  const onlyCountdown = $derived(group === 'timers' && !source.length && !!$view.byGroup.countdown?.length)
  const live = session.state
  // Behind a room, and until Home answers after it, the checks are as old as the visit. Their ages are those
  // of the moment they were last sent: neither newer nor already failing.
  // An answer to Home that is late makes them old news after all.
  let sent = now.get()
  const healthTime = $derived.by(() => {
    if (!$homeHeld) sent = $now
    return sent
  })
  const health = $derived(group === 'health' ? healthReadings(source, healthTime, $route.kind === 'home' && !!bannerText($live)) : null)
  const checks = $derived(health && health.length > 2 && health.every((row) => row.healthHeartbeat || isCheck(row)))
  const entries = $derived(onlyCountdown ? $view.byGroup.countdown : health ?? source)
  // The Timers board, read once for the heading, the tap and the rows. Null for every other group.
  const timers = $derived(group === 'timers' ? timerCard(entries, $view.byGroup.countdown ?? [], $now) : null)
  // The board with the buttons takes the card while a timer is not idle, on every display. It loads with
  // the first timer. Until then the plain rows show.
  const ticking = $derived(!!timers?.board.rows.length && !$arrange.on)
  let TimerAlarm = $state.raw<typeof import('./TimerAlarm.svelte').default>()
  $effect(() => {
    if (ticking && !TimerAlarm) void import('./TimerAlarm.svelte').then(module => TimerAlarm = module.default, () => {})
  })
  // While the countdown stands in for a quiet board, the card is named for it and opens its detail.
  // The slot, the place and the arrangement stay those of the group itself.
  const face = $derived(timers?.stand || onlyCountdown ? 'countdown' : group)
  const label = $derived(
    face === 'garage' ? 'Garage Doors' : face === 'countdown' ? 'Countdown' : LABELS.get(face) ?? face,
  )
  const half = $derived(EVERYDAY_LAYOUT.places[place]?.fit === 'half')
  const room = $derived(place >= 0 ? (PLACE_ROWS[place] ?? 3) : (FIXED_LINES[group] ?? 3))
  // Keep each garage door in the same place when its state changes.
  const doors = $derived(group === 'garage' ? entries.filter(accessState) : [])
  const counts = $derived(accessCounts(group === 'locks' ? entries : doors))
  const more = $derived(counts.slice(1).reduce((sum, { flag, count }) => (flag ? sum + count : sum), 0))
  const lost = $derived(entries.filter((entry) => entry.kind === 'camera' && describe(entry, $now).tone === 'na').length)
  const thermostats = $derived(entries.filter((entry) => group === 'climate' && entry.kind === 'climate'))
  // A third cell would cut the temperatures that are set. A tall place gives the others a line of their own.
  const floors = $derived(thermostats.slice(0, 2))
  /** One line has no room for the longer word. */
  const reached = (text: string) => text.replace('Unavailable', 'Offline').replace('unavailable', 'offline')
  // The reading under the name: what the doors or locks add up to, how the cameras are, what the thermostats do,
  // and whether all checks are well in a place too narrow to list them.
  // One lock that is not as expected gives the card its own name and state.
  const one = $derived(counts[0]?.entry)
  const doing = $derived([...new Set(thermostats.map((entry) => climateGlance(entry).doing))])
  const fact = $derived(one ? reached(describe(one, $now).value)
    : counts.length ? (counts[0].status === 'closed' ? 'Closed' : reached(counts[0].text) + (more ? ` +${more}` : ''))
    : group === 'cameras' && entries.length ? (lost ? `${lost} offline` : 'All online')
    : checks && half ? healthFact(entries)
    : reached(doing.length > 1 ? 'Mixed' : doing[0] ?? ''))
  // A short place holds the facts beside the icon. While arranging it holds only the heading.
  const facts = $derived(!!fact && (room > 2 || !$arrange.on))
  const title = $derived(!facts ? label : one ? one.label : doors.length && room < 3 ? 'Garage' : label)
  /** The surface behind a lock or a door: blue while it moves, red for a fault, amber for anything else to look at. */
  const surface = (flag?: string, status?: string | null) =>
    status === 'moving' ? 'tint busy' : flag === 'fail' ? flag : flag && 'warn'
  // The rows left under the reading and the cells, on the lower display too. What a cell says needs no row.
  const left = $derived(room - (fact ? 2 : 0) - (doors.length || floors.length ? 2 : 0))
  const plan = $derived(planCard(entries.filter((entry) => ![...doors, ...floors].includes(entry)), left, perLine))
  const mode = $derived(!$arrange.on ? undefined : place < 0 ? 'fixed' : $arrange.picked === group ? 'picked' : 'movable')

  const weather = $derived(group === 'weather' ? planGlance(entries, place, $now) : null)
  // A small weather card has no other line for its age. The large one says it beside the temperature.
  const old = $derived(mode || weather?.hero ? undefined : weather?.primary?.old)
  const badge = $derived(group === 'weather'
    ? weather?.primary?.sky?.icon
    : doors.some((door) => door.state === 'open') ? 'garage-open'
    : group === 'locks' && counts[0]?.flag ? LOCK_ICONS[counts[0].status] ?? face : face)
  const agenda = $derived(entries.find((entry) => entry.agenda)?.agenda)
  // Lunch and Schedule: the gateway's ready card. Its day words hold only while its today is still today.
  const school = $derived(entries.length === 1 ? entries[0].schoolCard : undefined)
  const fresh = $derived(school?.today === civilToday($now))
  const lunch = $derived(group === 'lunch' && (school?.when || school?.rows.length) ? school : null)
  const schedule = $derived(group === 'schedule' && school?.rows.length ? school : null)
  const music = $derived(group === 'music' ? entries.find((entry) => entry.kind === 'media_player' && entry.state === 'playing')
    ?? entries.find((entry) => entry.kind === 'media_player') : undefined)
  const frame = $derived(group === 'photos' ? entries.find((entry) => entry.photoRevision) : undefined)
  // Board: the cells on the display now. Without a valid frame the flaps are blank and a line says why.
  const board = $derived(group === 'board' ? entries.find((entry) => entry.boardFrame || entry.boardStatus) : undefined)
  const blank = $derived(group === 'board' ? boardNote(board) : '')
  // Movies: one shelf of titles at a time, turned by the shared clock. Without titles the usual rows show.
  // A touch holds the shelf shown for a while, on the same clock, and the shelf after it is next.
  // The row itself scrolls natively.
  let held: ShelfHold | null = $state.raw(null)
  // Every card runs this script. Another one that appears must not end a hold on the shelf.
  if (untrack(() => group) === 'movies') turn.next = 0
  const movieTime = $derived.by(() => {
    void held
    return turnShelf(turn, $now, !!$detail || $themeOpen || $route.kind !== 'home')
  })
  const movies = $derived(group === 'movies' ? movieGlance(entries, movieTime, held) : null)
  function hold(label: string) {
    turn.time = movies!.shelves.findIndex(shelf => shelf.label === label) * GLANCE_MS
    turn.next = Math.floor(movieDeadline() / GLANCE_MS) + 1
    held = { label, until: turn.time + GLANCE_MS }
  }
  // The countdowns take the whole card. In Arrange it stays a single move target.
  const scenes = $derived(timers?.stand && !$arrange.on ? countdownScenes(listedCountdowns(timers.stand, $now)) : [])

  /** Calendar rows that fit, for the count of the others. */
  let visible = $state.raw(0)
  /** What the Health rows that do not fit hold. */
  let cue = $state.raw('')

  // Chromium delivers a touch hold as a context menu. Pointer duration also
  // covers mouse presses and displays whose webview disables that menu.
  let start: globalThis.PointerEvent | undefined
  function boardInfo(event: { preventDefault(): void }): void {
    if (group !== 'board' || $arrange.on || !entries.length) return
    event.preventDefault()
    if (!$detail && !$themeOpen) detail.set({ title: label, group, boardInfo: true })
  }

  function tap(event: { target: unknown }): void {
    if ($detail) return
    // Arranging always concerns the card's own group, whatever it shows.
    if ($arrange.on) pickGroup(group)
    else open(event.target, face)
  }

  /** Opens the detail of the group the card shows: the countdown's while it stands in, its own otherwise. */
  function open(target: unknown, group: string): void {
    // An overflowing lunch menu keeps its touch and keyboard scroll area.
    if (group === 'lunch' && target instanceof globalThis.Element && target.closest('[data-meal-overflow]')) return
    const title = group === 'movies' ? 'Media & Movies' : group === 'calendar' ? 'Family Calendar' : label
    if (entries.length > 0) detail.set({ title, group, from: target })
  }
</script>

{#if ticking && timers && TimerAlarm}
  <TimerAlarm board={timers.board} count={entries.length} />
{:else if scenes.length}
  <CountdownGlance {scenes} count={entries.length} />
{:else if movies && !$arrange.on}
  <MovieGlance data-testid="movie-glance" {movies} {room} count={entries.length} {hold} />
{:else if music && !$arrange.on}
  <MusicGlance entry={music} count={entries.length} />
{:else if group === 'notifications' && entries.length && !$arrange.on}
  <NoticeGlance data-testid="group-notifications" {entries} now={$now} open={() => tap({ target: null })} />
{:else if frame && !$arrange.on}
  <PhotoGlance entry={frame} count={entries.length} open={() => tap({ target: null })} />
{:else}
<button
  type="button"
  class="card group {group === 'locks' ? surface(counts[0]?.flag, counts[0]?.status) : ''}"
  class:hero={weather?.hero}
  class:schedule-ready={!!schedule}
  class:brief={facts && room < 3}
  data-slot={slotId}
  data-testid="group-{group}"
  data-arr={mode}
  data-count={entries.length}
  aria-label={group === 'board' ? blank || label : undefined}
  aria-pressed={mode === 'picked' ? true : undefined}
  aria-disabled={mode === 'fixed' || (!$arrange.on && entries.length === 0) ? true : undefined}
  onclick={tap}
  oncontextmenu={boardInfo}
  onpointerdown={event => start = group === 'board' && !$arrange.on && event.isPrimary && !event.button ? event : undefined}
  onpointercancel={() => start = undefined}
  onpointerleave={() => start = undefined}
  onpointerup={event => {
    if (start && event.pointerId === start.pointerId && event.timeStamp - start.timeStamp >= 500 &&
        Math.hypot(event.clientX - start.clientX, event.clientY - start.clientY) < 9) boardInfo(event)
    start = undefined
  }}
>
  <span class="head">
    {#if badge}<span class="badge tint" class:warn={lost || badge === 'garage-open'}><Icon name={badge} /></span>{/if}
    <span class="title grow ell" class:old>{old ?? title}</span>
    {#if mode === 'fixed'}
      <span class="tag quiet">Stays here</span>
    {:else if mode === 'picked'}
      <span class="tag">Picked</span>
    {:else if agenda}
      <span class="cal-open" data-testid="calendar-open">
        <span>{previewCue(agenda, visible)}</span>
      </span>
    {:else if checks && !half}
      {@const beat = plan.rows[0]?.entry}
      <!-- What the rows that the card cannot show whole hold stands before the age, in the room of the heartbeat's name. -->
      <span class="fact" hidden={!cue}>{cue}</span>
      <span class="beat">{cue ? '' : 'AppDaemon '}<span>· {beat?.healthHeartbeat ? describe(beat, healthTime).value : 'Unknown'}</span></span>
    {:else if lunch}
      {#if lunch.flag}<span class="tag" data-testid="lunch-stale">{lunch.flag}</span>{/if}
      <span class="meal-date" data-testid="lunch-date">{fresh ? lunch.when : ''}{lunch.title}</span>
    {:else if weather?.hidden}
      <span class="muted">{weather.hidden} more</span>
    {/if}
  </span>
  {#if facts}<span class="fact" data-active={doing.length > 1 ? undefined : fact}>{fact}</span>{/if}
  {#if facts && (doors.length || floors.length)}
    <span class="cells">
      {#each doors as door (door.key)}
        {@const status = accessState(door)?.status}
        <span data-testid="entry-{door.key}" class="{surface(accessFlag(status ?? null, false), status)}">
          <span>{garageName(door)}</span> <span>{reached(describe(door, $now).value)}</span>
        </span>
      {/each}
      {#each floors as floor (floor.key)}<ClimateGlance entry={floor} />{/each}
    </span>
  {/if}
  {#if timers}
    <TimerGlance card={timers} />
  {:else if music}
    <!-- In Arrange the whole card remains a single move target. -->
    <span class="reading muted">{music.label}</span>
  {:else if checks}
    <HealthGlance {entries} now={healthTime} fitted={(text) => (cue = text)} />
  {:else if group === 'board'}
    <BoardFrame frame={board?.boardFrame} note={blank} />
  {:else if weather}
    <WeatherGlance now={$now} plan={weather} />
  {:else if agenda}
    <CalendarGlance {agenda} {visible} fitted={rows => visible = rows} />
  {:else if entries.some(({ kind }) => kind === 'calendar')}
    <!-- From a gateway of an earlier version, until this page is replaced as well. -->
    <span class="reading muted">Tap to see the calendar</span>
  {:else if lunch}
    <LunchGlance card={lunch} />
  {:else if schedule}
    <ScheduleGlance card={schedule} {fresh} />
  {:else if group === 'notifications'}
    {@const card = noticeCard(entries, $now)}
    <span class="note" data-testid="notice-glance">{card?.slides[card.at].text}</span>
  {:else if movies}
    <!-- In Arrange the whole card remains a single move target. -->
    <span class="reading muted">{movies.shelf.label}</span>
  {:else if group === 'photos' && entries.length}
    <!-- Arranging keeps the photo. With no photo, the frame alone says why: its picker and fetcher do not. -->
    <span class="still" inert>{#if frame}<PhotoGlance entry={frame} still />{:else}<Icon name="photos" />{/if}</span>
    {#if !frame}
      {@const row = photoFrame(entries)}
      {@const said = row && describe(row, $now)}
      <span class="reading">
        <span class="grow ell">{said?.title ?? 'Photo frame'}</span>
        <span class="val ell">{said?.value ?? 'Unavailable'}</span>
      </span>
    {/if}
  {:else if room > 3 || !(fact || doors.length)}
  {#each plan.rows as row (row.entry.key)}
    {@const reading = describe(row.entry, $now)}
    {#if reading.note}
      <span class="note l{row.lines}" class:dense={row.dense} data-testid="entry-{row.entry.key}" data-tone={reading.tone}>
        {reading.value}
      </span>
    {:else if plan.tall && !half}
      <span class="reading tall" data-testid="entry-{row.entry.key}" data-tone={reading.tone}>
        <span class="ell">{reading.title}</span>
        <span class="sub">
          <span class="val ell">{reading.value}</span>
          {#if reading.detail}
            <span class="muted grow ell">{reading.detail}</span>
          {/if}
        </span>
      </span>
    {:else}
      <span class="reading" data-testid="entry-{row.entry.key}" data-tone={reading.tone}>
        <span class="grow ell">{reading.title}</span>
        <span class="val ell">{reading.glance ?? reading.value}</span>
      </span>
    {/if}
  {/each}
  {#if entries.length === 0}
    <span class="reading muted">Nothing reported</span>
  {:else if plan.hidden > 0 && plan.rows.length < left}
    <span class="reading more">
      {plan.hidden} more{plan.hiddenAttention ? ` · ${plan.hiddenAttention} need${plan.hiddenAttention === 1 ? 's' : ''} attention` : ''}<Icon name="next" />
    </span>
  {/if}
  {/if}
</button>

{/if}

<style>
  .still { display: flex; flex: 1; min-height: 0; color: var(--muted); }
  .still > :global(svg) { width: 56px; height: 56px; margin: auto; opacity: .4; }
  /* Keep the schedule name and the two dates together for assistive technology. */
  .schedule-ready:not([data-arr]) > .head { position: absolute; clip-path: inset(50%); }
</style>
