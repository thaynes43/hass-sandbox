<script lang="ts">
  import { accessCounts, accessFlag, garageName } from '../core/access-view.ts'
  import { planGlance, PLACE_ROWS, weatherIcon } from '../core/weather-view.ts'
  import { timerCard } from '../core/timer-view.ts'
  import { countdownGlance, countdownMark, countdownTurn, countdownTurns, type CountdownHold } from '../core/countdown-view.ts'
  import { homeAgenda, previewCue } from '../core/agenda.ts'
  import { calendarColor } from '../core/calendar-color.ts'
  import { planCard } from '../core/card.ts'
  import { climateGlance } from '../core/climate-glance.ts'
  import { movieGlance, movieTurn, type ShelfHold } from '../core/movie-view.ts'
  import { glanceFit, keyStep, noticeGlance, noticeMark, noticeTurn, swipeStep, type NoticeHold } from '../core/notice-view.ts'
  import { EVERYDAY_LAYOUT } from '../core/layout.ts'
  import { accessState, describe, healthReadings } from '../core/view-model.ts'
  import { bannerText } from '../core/status.ts'
  import { lunchGlance, scheduleGlance } from '../core/school-glance.ts'
  import ClimateGlance from './ClimateGlance.svelte'
  import Photo from './Photo.svelte'
  import PhotoGlance from './PhotoGlance.svelte'
  import { photoFrame } from '../core/photo-reel.ts'
  import BoardFrame from './BoardFrame.svelte'
  import ScheduleGlance from './ScheduleGlance.svelte'
  import LunchGlance from './LunchGlance.svelte'
  import TimerGlance from './TimerGlance.svelte'
  import WeatherGlance from './WeatherGlance.svelte'
  import MovieGlance from './MovieGlance.svelte'
  import MusicGlance from './MusicGlance.svelte'
  import MusicPlayback from './MusicPlayback.svelte'
  import Icon from '../shell/Icon.svelte'
  import { arrange, detail, foreground, themeOpen, now, movieDeadline, pickGroup, route, session, slotOrder, homeView as view } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  // Rows that fit under the heading in each place, and in each fixed card.
  const FIXED_LINES: Record<string, number> = { timers: 6, lunch: 7, schedule: 2 }
  // All four columns now have similar widths.
  const perLine = 32

  const group = $derived(slotId.slice(slotId.indexOf('.') + 1))
  const place = $derived($slotOrder.indexOf(group))
  const source = $derived($view.byGroup[group] ?? [])
  const onlyCountdown = $derived(group === 'timers' && !source.length && !!$view.byGroup.countdown?.length)
  const live = session.state
  const checkKinds = ['dependency', 'checker']
  const health = $derived(group === 'health' ? healthReadings(source, $now, !!bannerText($live)) : null)
  const checks = $derived(health && health.length > 2 && health.every((row) =>
    row.healthHeartbeat || row.kind === 'appdaemon' || checkKinds.includes(row.kind)))
  const entries = $derived(onlyCountdown ? $view.byGroup.countdown : health ?? source)
  // The Timers board, read once for the heading, the tap and the rows. Null for every other group.
  const timers = $derived(group === 'timers' ? timerCard(entries, $view.byGroup.countdown ?? [], $now) : null)
  // Keep the ordinary detail button until the ringing controls load. A
  // covered or retained Home never mounts a second set of timer controls.
  const alarm = $derived(timers?.board.rows[0]?.status === 'ringing' && $route.kind === 'home' &&
    'grants' in $live && $foreground && !$detail && !$themeOpen && !$arrange.on)
  let TimerAlarm = $state.raw<typeof import('./TimerAlarm.svelte').default>()
  $effect(() => {
    if (import.meta.env.VITE_PANEL_CONTROLS === '1' && alarm && !TimerAlarm) {
      void import('./TimerAlarm.svelte').then(module => TimerAlarm = module.default, () => {})
    }
  })
  // While the countdown stands in for a quiet board, the card is named for it and opens its detail.
  // The slot, the place and the arrangement stay those of the group itself.
  const face = $derived(timers?.stand || onlyCountdown ? 'countdown' : group)
  const label = $derived(
    face === 'garage' ? 'Garage Doors' : face === 'countdown' ? 'Countdown' : [...EVERYDAY_LAYOUT.slots, ...EVERYDAY_LAYOUT.fixed].find((slot) => slot.id === face)?.label ?? face,
  )
  const room = $derived(place >= 0 ? (PLACE_ROWS[place] ?? 3) : (FIXED_LINES[group] ?? 3))
  // Keep each garage door in the same place when its state changes.
  const doors = $derived(group === 'garage' ? entries.filter(accessState) : [])
  const counts = $derived(group === 'locks' ? accessCounts(entries) : [])
  const more = $derived(counts.slice(1).reduce((sum, { flag, count }) => (flag ? sum + count : sum), 0))
  const lost = $derived(entries.filter((entry) => entry.kind === 'camera' && describe(entry, $now).tone === 'na').length)
  const floors = $derived(entries.filter((entry) => group === 'climate' && entry.kind === 'climate').slice(0, 4))
  /** One line has no room for the longer word. */
  const reached = (text: string) => (text === 'Unavailable' ? 'Offline' : text)
  // The reading under the name: what the locks add up to, how the cameras are, what the thermostats do.
  // One lock that is not as expected gives the card its own name and state.
  const one = $derived(counts[0]?.entry)
  const doing = $derived([...new Set(floors.map((floor) => climateGlance(floor).doing))])
  const fact = $derived(one ? reached(describe(one, $now).value)
    : counts.length ? counts[0].text + (more ? ` +${more}` : '')
    : group === 'cameras' && entries.length ? (lost ? `${lost} offline` : 'All online')
    : reached(doing.length > 1 ? 'Mixed' : doing[0] ?? ''))
  // A short place holds the facts beside the icon. While arranging it holds only the heading.
  const facts = $derived(!!(fact || doors.length) && (room > 2 || !$arrange.on))
  const title = $derived(facts && one ? one.label : label)
  /** The surface behind a lock or a door: blue while it moves, red for a fault, amber for anything else to look at. */
  const surface = (flag?: string, status?: string | null) =>
    status === 'moving' ? 'tint busy' : flag === 'fail' ? flag : flag && 'warn'
  const plan = $derived(planCard(entries.filter((entry) => !floors.includes(entry)), room, perLine))
  const mode = $derived(!$arrange.on ? undefined : place < 0 ? 'fixed' : $arrange.picked === group ? 'picked' : 'movable')

  const weather = $derived(group === 'weather' && entries.some((entry) => entry.forecast?.length)
    ? planGlance(entries, place, $now) : null)
  const badge = $derived(group === 'weather'
    ? weatherIcon((weather?.primary ?? entries.find((entry) => entry.kind === 'weather'))?.state)
    : doors.some((door) => door.state === 'open') ? 'garage-open'
    : counts[0]?.flag && counts[0].status === 'unlocked' ? 'lock-open' : face)
  const agenda = $derived(group === 'calendar' ? homeAgenda(entries, $now) : null)
  // Lunch: both schools keep their own space on the published date.
  const lunch = $derived(group === 'lunch' ? lunchGlance(entries) : null)
  // Schedule: today and the next rotation as two fixed rows. Without them the summary text shows as before.
  const schedule = $derived(group === 'schedule' ? scheduleGlance(entries, $now) : null)
  const music = $derived(group === 'music' ? entries.find((entry) => entry.kind === 'media_player' && entry.state === 'playing')
    ?? entries.find((entry) => entry.kind === 'media_player') : undefined)
  // An empty note reserves room for a granted button. Undefined means the button is absent.
  let playbackNote = $state.raw<string>()
  // Board: the cells on the display now. Without a valid frame the usual rows show.
  const frame = $derived(group === 'photos' ? entries.find((entry) => entry.photoRevision) : undefined)
  const board = $derived(entries.find((entry) => entry.boardFrame)?.boardFrame)
  // Movies: one shelf of titles at a time, chosen by the shared clock. Without titles the usual rows show.
  // A swipe or an arrow key pages the shelf shown and holds it for a while, on the same clock.
  let held: ShelfHold | null = $state.raw(null)
  // When a sheet covers the shelf, a ticking timer must not advance it.
  let movieTime = $state.raw(now.get())
  $effect.pre(() => {
    if (group === 'movies' && !$detail && !$themeOpen) movieTime = $now
  })
  const movies = $derived(group === 'movies' ? movieGlance(entries, movieTime, room, held) : null)
  // Notifications: the text on the display now. A swipe or an arrow key reads the others in the list, and
  // the text chosen stays through the publisher's rotation until the reader steps back onto the one on
  // the display, or it is no longer listed. Nothing is sent: the place is kept here only.
  let pinned: NoticeHold | null = $state.raw(null)
  const notice = $derived(group === 'notifications' ? noticeGlance(entries, $now, pinned) : null)
  const paused = $derived(notice?.entry.notificationPaused === true)
  const fit = $derived(notice?.shown ? glanceFit(notice.shown.text, room, perLine, paused || !notice.live) : null)
  // Countdown: a swipe or an arrow key shows another countdown for a while, then the card follows the
  // publisher again. A timer that takes the card ends the choice. Nothing is sent.
  let chosen: CountdownHold | null = $state.raw(null)
  const countdowns = $derived(timers?.stand ? countdownGlance(timers.stand.rows.map((row) => row.entry), $now, chosen) : null)
  const reel = $derived(countdowns?.find(countdownTurns))
  // What a swipe set out to turn. A gesture that ends on something else turns nothing.
  const mark = $derived(movies?.label ?? countdownMark(reel) ?? noticeMark(notice))

  $effect(() => {
    // A chosen text that is no longer listed is forgotten, even if it is listed again later.
    if (pinned && notice?.live !== false) pinned = null
    if (chosen && !countdowns?.some((face) => !face.live)) chosen = null
  })

  // Measure full, naturally wrapped rows, including after a font change or a swap.
  // Keeping the overflow rows in layout means they can return when the card grows.
  let preview = $state.raw<globalThis.HTMLSpanElement>()
  let visible = $state.raw(0)
  const rowCount = $derived(agenda?.rows.length)
  $effect(() => {
    const box = preview
    if (!box || !rowCount) return
    const rows = [...box.children]
    const observer = new globalThis.ResizeObserver(() => {
      const bottom = box.getBoundingClientRect().bottom
      visible = rows.filter(row => row.getBoundingClientRect().bottom <= bottom + 0.5).length
    })
    observer.observe(box)
    for (const row of rows) observer.observe(row)
    return () => observer.disconnect()
  })

  interface Contact { clientX: number; clientY: number; identifier: number }
  interface Gesture {
    target: unknown
    touches: ArrayLike<Contact>
    changedTouches: ArrayLike<Contact>
    cancelable: boolean
    preventDefault(): void
  }
  let from: { x: number; y: number; label: string; id: number } | undefined

  function turn(step: number, event: { cancelable: boolean; preventDefault(): void }): void {
    if (!step || mark === undefined || $arrange.on) return
    if (event.cancelable) event.preventDefault()
    if (reel) chosen = countdownTurn(reel, step, movieDeadline())
    else if (notice) pinned = noticeTurn(notice, pinned, step)
    else held = movieTurn(entries, $now, room, held, step, movieDeadline())
  }

  function press(event: Gesture): void {
    const at = event.touches[0]
    from = mark !== undefined && !$arrange.on && event.touches.length === 1
      ? { x: at.clientX, y: at.clientY, label: mark, id: at.identifier } : undefined
  }

  function release(event: Gesture): void {
    const start = from
    from = undefined
    const at = event.changedTouches[0]
    if (!start || !at || at.identifier !== start.id || event.touches.length) return
    const dx = at.clientX - start.x, dy = at.clientY - start.y
    const step = swipeStep(dx, dy)
    // Chromium may suppress the synthetic click of a tap right after a swipe.
    // Handle a stationary touch here on the paging cards, exactly once.
    if (!step) {
      if (movies && mark !== start.label && event.cancelable) event.preventDefault()
      if (event.cancelable && mark === start.label && !$arrange.on && Math.hypot(dx, dy) < 9) {
        event.preventDefault()
        tap(event)
      }
      return
    }
    if (mark === start.label) turn(step, event)
    else if (event.cancelable) event.preventDefault()
  }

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
    // A stationary touch on the carousel follows the target's native action.
    // release() already suppressed the synthetic click.
    if (movies && !$arrange.on && event.target instanceof globalThis.Element) {
      const button = event.target.closest('button')
      if (button) return button.click()
    }
    // Arranging always concerns the card's own group, whatever it shows.
    if ($arrange.on) pickGroup(group)
    else open(event.target, face)
  }

  /** Opens the detail of the group the card shows: the countdown's while it stands in, its own otherwise. */
  function open(target: unknown, group: string): void {
    // An overflowing lunch menu keeps its touch and keyboard scroll area.
    if (group === 'lunch' && target instanceof globalThis.Element && target.closest('[data-meal-overflow]')) return
    if (entries.length > 0) detail.set({ title: label, group })
  }
</script>

{#if alarm && timers && TimerAlarm}
  {#key $live.epoch}
    <TimerAlarm board={timers.board} count={entries.length} />
  {/key}
{:else if movies && !$arrange.on}
  <MovieGlance data-testid="movie-glance" {movies} {room} count={entries.length}
    {press} {release} {turn} cancel={() => from = undefined}
    select={label => held = { label, page: 0, until: movieDeadline() }} />
{:else if frame && !$arrange.on}
  <PhotoGlance entry={frame} count={entries.length} open={() => tap({ target: null })} />
{:else}
<button
  type="button"
  class="card group {surface(counts[0]?.flag, counts[0]?.status)}"
  class:hero={place === 0 && group === 'weather'}
  class:schedule-ready={!!schedule}
  class:shared={playbackNote !== undefined}
  class:brief={facts && room < 3}
  data-slot={slotId}
  data-testid="group-{group}"
  data-arr={mode}
  data-count={entries.length}
  aria-label={board ? label : undefined}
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
  onkeydown={(event) => turn(keyStep(event), event)}
  ontouchstart={press}
  ontouchcancel={() => (from = undefined)}
  ontouchend={release}
>
  {#if !music || $arrange.on}
  <span class="head">
    {#if badge}<span class="badge tint" class:warn={lost || badge === 'garage-open'}><Icon name={badge} /></span>{/if}
    <span class="title grow ell">{title}</span>
    {#if mode === 'fixed'}
      <span class="tag quiet">Stays here</span>
    {:else if mode === 'picked'}
      <span class="tag">Picked</span>
    {:else if agenda}
      <span class="cal-open" data-testid="calendar-open">
        <span>{previewCue(agenda, visible)}</span>
      </span>
    {:else if checks}
      {@const beat = plan.rows[0]?.entry}
      <span class="beat">AppDaemon · {beat?.healthHeartbeat ? describe(beat, $now).value : 'Unknown'}</span>
    {:else if weather?.hidden}
      <span class="muted">{weather.hidden} more</span>
    {/if}
  </span>
  {/if}
  {#if facts && fact}<span class="fact" data-active={doing.length > 1 ? undefined : fact}>{fact}</span>{/if}
  {#if facts && (doors.length || floors.length)}
    <span class="cells">
      {#each doors as door (door.key)}
        {@const status = accessState(door)?.status}
        <span data-testid="entry-{door.key}" class={surface(accessFlag(status ?? null, false), status)}>
          <span>{garageName(door)}</span> <span>{reached(describe(door, $now).value)}</span>
        </span>
      {/each}
      {#each floors as floor (floor.key)}<ClimateGlance entry={floor} />{/each}
    </span>
  {/if}
  {#if timers}
    <TimerGlance card={timers} {countdowns} />
  {:else if music}
    <MusicGlance entry={music} others={entries.length - 1} note={playbackNote} />
  {:else if checks}
    <span class="checkers" data-testid="health-glance">
      {#each checkKinds as kind (kind)}
        <span class={kind}>
          {#each entries.filter((entry) => entry.kind === kind) as entry (entry.key)}
            {@const state = entry.state ?? 'unknown'}
            <span data-testid="entry-{entry.key}" data-state={state}>
              <span role="img" aria-label={state}></span>{entry.label}
            </span>
          {/each}
        </span>
      {/each}
    </span>
  {:else if board}
    <BoardFrame frame={board} />
  {:else if weather}
    <WeatherGlance now={$now} plan={weather} />
  {:else if agenda}
    <span class="stack cal-preview" bind:this={preview} data-testid="calendar-preview">
      {#each agenda.rows as row, index (index)}
        <span class="cal-row" data-testid="entry-{row.entry.key}" data-tone={row.tone} data-day={row.day}
          data-calendar-color={calendarColor(row.entry.label)} aria-hidden={index >= visible}>
          <span class="cal-time"><span>{row.date}</span><span>{row.when}</span></span>
          <span>{row.title}</span>
        </span>
      {/each}
    </span>
  {:else if lunch}
    <LunchGlance card={lunch} />
  {:else if schedule}
    <ScheduleGlance rows={schedule.rows} partial={schedule.partial} />
  {:else if notice?.shown && fit}
    {#if notice.shown.art && room > 2}
      <Photo art revision={notice.shown.art} />
    {/if}
    <span class="note l{fit.lines}" class:dense={fit.dense} data-testid="notice-glance">{notice.shown.text}</span>
    {#if paused || !notice.live}
      <span class="reading muted">
        {#if paused}
          <span class="grow ell" data-testid="notice-paused">Paused</span>
        {/if}
        {#if !notice.live}
          <span data-testid="notice-browsing">{paused ? '' : 'Browsing '}{notice.index + 1}/{notice.notices.length}</span>
        {/if}
      </span>
    {/if}
  {:else if movies}
    <!-- In Arrange the whole card remains a single move target. -->
    <span class="reading muted">{movies.label}</span>
  {:else if group === 'photos' && entries.length}
    <!-- Arranging keeps the photo. With no photo, the frame alone says why: its picker and fetcher do not. -->
    <span class="still" inert>{#if frame}<PhotoGlance entry={frame} still />{:else}<Icon name="photos" />{/if}</span>
    {#if !frame}
      {@const row = photoFrame(entries)}
      <span class="reading">
        <span class="grow ell">{row ? describe(row, $now).title : 'Photo frame'}</span>
        <span class="val ell">{row ? describe(row, $now).value : 'Unavailable'}</span>
      </span>
    {/if}
  {:else if room > 3 || !(fact || doors.length)}
  {#each plan.rows as row (row.entry.key)}
    {@const reading = describe(row.entry, $now)}
    {#if reading.note}
      <span class="note l{row.lines}" class:dense={row.dense} data-testid="entry-{row.entry.key}" data-tone={reading.tone}>
        {reading.value}
      </span>
    {:else if plan.tall}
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
  {:else if plan.hidden > 0 && plan.rows.length < room}
    <span class="reading more">
      {plan.hidden} more{plan.hiddenAttention ? ` · ${plan.hiddenAttention} need${plan.hiddenAttention === 1 ? 's' : ''} attention` : ''}<Icon name="next" />
    </span>
  {/if}
  {/if}
</button>
{#if import.meta.env.VITE_PANEL_CONTROLS === '1' && music && $route.kind === 'home' && !$arrange.on}
  <MusicPlayback entry={music} report={(note) => (playbackNote = note)} />
{/if}

{/if}

<style>
  /* The card shares the one cell of its place with Play or Pause. */
  .shared { grid-area: 1 / 1; }
  .shared :global(.music) { padding-right: calc(82px - var(--pad)); }
  .still { display: flex; flex: 1; min-height: 0; color: var(--muted); }
  .still > :global(svg) { width: 56px; height: 56px; margin: auto; opacity: .4; }
  /* Keep the schedule name and the two dates together for assistive technology. */
  .schedule-ready:not([data-arr]) > .head { position: absolute; clip-path: inset(50%); }
</style>
