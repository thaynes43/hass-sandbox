<script lang="ts">
  import { accessFlag, accessView } from '../core/access-view.ts'
  import { planGlance, PLACE_ROWS, weatherIcon } from '../core/weather-view.ts'
  import { timerCard } from '../core/timer-view.ts'
  import { countdownGlance, countdownMark, countdownTurn, countdownTurns, type CountdownHold } from '../core/countdown-view.ts'
  import { homeAgenda } from '../core/agenda.ts'
  import { planCard } from '../core/card.ts'
  import { movieGlance, movieTurn, type ShelfHold } from '../core/movie-view.ts'
  import { glanceFit, keyStep, noticeGlance, noticeMark, noticeTurn, swipeStep, type NoticeHold } from '../core/notice-view.ts'
  import { EVERYDAY_LAYOUT } from '../core/layout.ts'
  import { accessState, describe, healthReadings } from '../core/view-model.ts'
  import { bannerText } from '../core/status.ts'
  import { lunchGlance, scheduleGlance } from '../core/school-view.ts'
  import Photo from './Photo.svelte'
  import BoardFrame from './BoardFrame.svelte'
  import ScheduleGlance from './ScheduleGlance.svelte'
  import LunchGlance from './LunchGlance.svelte'
  import TimerGlance from './TimerGlance.svelte'
  import WeatherGlance from './WeatherGlance.svelte'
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
    face === 'countdown' ? 'Countdown' : [...EVERYDAY_LAYOUT.slots, ...EVERYDAY_LAYOUT.fixed].find((slot) => slot.id === face)?.label ?? face,
  )
  const room = $derived(place >= 0 ? (PLACE_ROWS[place] ?? 3) : (FIXED_LINES[group] ?? 3))
  // Keep each garage door in the same place when its state changes. Detail sorts by urgency.
  const doors = $derived(group === 'garage' ? entries.filter(accessState) : [])
  const counts = $derived(group === 'locks' ? accessView(entries, $now).counts : [])
  const plan = $derived(planCard(entries, room, perLine))
  const mode = $derived(!$arrange.on ? undefined : place < 0 ? 'fixed' : $arrange.picked === group ? 'picked' : 'movable')

  const weather = $derived(group === 'weather' && entries.some((entry) => entry.forecast?.length)
    ? planGlance(entries, place, $now) : null)
  const badge = $derived(group === 'weather'
    ? weatherIcon((weather?.primary ?? entries.find((entry) => entry.kind === 'weather'))?.state)
    : face)
  // The calendar lists whole local days, so its rows scroll inside the card when they do not fit.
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
  /** The parts of the scrolling rows this card reads. */
  type Scroller = globalThis.Element & {
    scrollHeight: number
    clientHeight: number
    scrollTop: number
    contains(other: unknown): boolean
  }
  let scroller: Scroller | null | undefined = $state.raw()
  let overflow = $state.raw(false)
  let atEnd = $state.raw(false)

  function measure(): void {
    const box = scroller
    // How far the rows can move.
    const reach = box ? box.scrollHeight - box.clientHeight : 0
    overflow = reach > 1
    atEnd = !!box && box.scrollTop >= reach - 1
  }

  $effect(() => {
    // Measured again whenever the rows, the place or the mode change.
    void [agenda, place, mode]
    measure()
    if (!scroller) return
    const observer = new globalThis.ResizeObserver(measure)
    observer.observe(scroller)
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
    // Arranging always concerns the card's own group, whatever it shows.
    if ($arrange.on) pickGroup(group)
    else open(event.target, face)
  }

  /** Opens the detail of the group the card shows: the countdown's while it stands in, its own otherwise. */
  function open(target: unknown, group: string): void {
    // An overflowing lunch menu keeps its touch and keyboard scroll area.
    if (group === 'lunch' && target instanceof globalThis.Element && target.closest('[data-meal-overflow]')) return
    // A touch on rows that scroll is for scrolling. The heading and the footer still open the detail.
    if (overflow && scroller?.contains(target)) return
    else if (entries.length > 0) detail.set({ title: label, group })
  }
</script>

{#if alarm && timers && TimerAlarm}
  {#key $live.epoch}
    <TimerAlarm board={timers.board} count={entries.length} />
  {/key}
{:else}
<button
  type="button"
  class="card group"
  class:hero={place === 0 && group === 'weather'}
  class:schedule-ready={!!schedule}
  class:shared={playbackNote !== undefined}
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
    {#if badge}<span class="badge tint"><Icon name={badge} /></span>{/if}
    <span class="title grow ell">{label}</span>
    {#if mode === 'fixed'}
      <span class="tag quiet">Stays here</span>
    {:else if mode === 'picked'}
      <span class="tag">Picked</span>
    {:else if checks}
      {@const beat = plan.rows[0]?.entry}
      <span class="beat">AppDaemon · {beat?.healthHeartbeat ? describe(beat, $now).value : 'Unknown'}</span>
    {:else if weather?.hidden}
      <span class="muted">{weather.hidden} more</span>
    {:else if group === 'climate' && plan.hidden && plan.rows.length === room}
      <span class="muted">{plan.hidden} more</span>
    {/if}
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
  {:else if group === 'cameras' && entries.length}
    <span class="counts">{describe(entries.find((entry) => !entry.state) ?? entries[0], $now).value}</span>
  {:else if doors.length}
    <span class="doors">
      {#each doors as door (door.key)}
        <span data-testid="entry-{door.key}">
          {door.label}
          <span class={accessFlag(accessState(door)?.status ?? null, false)}>{describe(door, $now).value}</span>
        </span>
      {/each}
    </span>
  {:else if counts.length}
    <span class="counts">
      <span class={counts[0].flag}>{counts[0].text}</span>
      {#if counts.length > 1}
        {@const rest = counts.slice(1).filter((item) => item.flag).reduce((sum, item) => sum + item.count, 0)}
        {#if rest}<span class="warn">+{rest} alert{rest === 1 ? '' : 's'}</span>{/if}
      {/if}
    </span>
  {:else if frame?.photoRevision && $detail?.group !== group}
    {@const reading = describe(frame, $now)}
    <span class="photo-frame"><Photo revision={frame.photoRevision} album={frame.photoFilter} /></span>
    <span class="reading" data-testid="entry-{frame.key}">
      <span class="grow ell">{reading.title}</span>
      <span class="val">{reading.value}</span>
    </span>
  {:else if board}
    <BoardFrame frame={board} />
  {:else if weather}
    <WeatherGlance now={$now} plan={weather} />
  {:else if agenda}
    <span class="cal-scroll" bind:this={scroller} onscroll={measure} data-testid="calendar-scroll" data-overflow={overflow || undefined}>
      {#each agenda.rows as row (row.entry.key)}
        <span class="reading cal-row" data-testid="entry-{row.entry.key}" data-tone={row.tone} data-day={row.day}>
          <span class="grow ell">{row.title}</span>
          <span class="val ell">{row.when}</span>
        </span>
      {/each}
      {#each agenda.others as entry (entry.key)}
        {@const reading = describe(entry, $now)}
        <span class="reading cal-row" data-testid="entry-{entry.key}" data-tone={reading.tone}>
          <span class="grow ell">{reading.title}</span>
          <span class="val ell">{reading.glance ?? reading.value}</span>
        </span>
      {/each}
    </span>
    {#if overflow || agenda.later > 0}
      <span class="reading cal-foot" data-testid="calendar-foot">
        {#if overflow}
          <span class="cal-cue" data-testid="calendar-cue">{atEnd ? 'End of list' : 'Scroll for more'}</span>
        {/if}
        <span class="grow"></span>
        {#if agenda.later > 0}
          <span class="cal-later" data-testid="calendar-later">{agenda.later} later<Icon name="next" /></span>
        {/if}
      </span>
    {/if}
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
    <span data-testid="movie-glance">
      <span class="reading muted">{movies.label}{movies.pages > 1 ? ` · ${movies.page + 1}/${movies.pages}` : ''}</span>
      {#each movies.titles as title, at (at)}
        {@const poster = movies.art?.[at]}
        <span class="reading">
          {#if poster && room > 2}
            <Photo art revision={poster} />
          {/if}
          <span class="grow ell">{title}</span>
        </span>
      {/each}
    </span>
  {:else}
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
  .shared :global(.music) { padding-right: 68px; }
  /* Keep the schedule name and the two dates together for assistive technology. */
  .schedule-ready:not([data-arr]) > .head { position: absolute; clip-path: inset(50%); }
</style>
