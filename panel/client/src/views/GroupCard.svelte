<script lang="ts">
  import { planGlance } from '../core/weather-view.ts'
  import { timerCard } from '../core/timer-view.ts'
  import { homeAgenda } from '../core/agenda.ts'
  import { planCard } from '../core/card.ts'
  import { movieGlance, movieTurn, type ShelfHold } from '../core/movie-view.ts'
  import { glanceFit, keyStep, noticeGlance, noticeMark, noticeTurn, swipeStep, type NoticeHold } from '../core/notice-view.ts'
  import { EVERYDAY_LAYOUT } from '../core/layout.ts'
  import { describe } from '../core/view-model.ts'
  import { lunchGlance, scheduleGlance } from '../core/school-view.ts'
  import BoardFrame from './BoardFrame.svelte'
  import ScheduleGlance from './ScheduleGlance.svelte'
  import TimerGlance from './TimerGlance.svelte'
  import WeatherGlance from './WeatherGlance.svelte'
  import Icon from '../shell/Icon.svelte'
  import { arrange, detail, now, movieDeadline, pickGroup, slotOrder, view } from '../shell/runtime.ts'

  let { slotId }: { slotId: string } = $props()

  // Rows that fit under the heading in each place, and in each fixed card.
  const LINES = [3, 2, 2, 4, 4, 4, 4, 4, 4, 3, 2, 3, 3]
  const FIXED_LINES: Record<string, number> = { timers: 6, lunch: 7, schedule: 2 }
  // About how many letters of a text fit on one line: the large place, a narrow column, a lane.
  const WIDE_PLACES = 9
  const PER_LINE = { hero: 46, narrow: 22, lane: 36 }

  const group = $derived(slotId.slice(slotId.indexOf('.') + 1))
  const place = $derived($slotOrder.indexOf(group))
  const entries = $derived($view.byGroup[group] ?? [])
  // The Timers board, read once for the heading, the tap and the rows. Null for every other group.
  const timers = $derived(group === 'timers' ? timerCard(entries, $view.byGroup.countdown ?? [], $now) : null)
  // While the countdown stands in for a quiet board, the card is named for it and opens its detail.
  // The slot, the place and the arrangement stay those of the group itself.
  const face = $derived(timers?.stand ? 'countdown' : group)
  const label = $derived(
    [...EVERYDAY_LAYOUT.slots, ...EVERYDAY_LAYOUT.fixed].find((slot) => slot.id === face)?.label ?? face,
  )
  const room = $derived(place >= 0 ? (LINES[place] ?? 3) : (FIXED_LINES[group] ?? 3))
  const perLine = $derived(place === 0 ? PER_LINE.hero : place > 0 && place < WIDE_PLACES ? PER_LINE.narrow : PER_LINE.lane)
  // The first place is the large one: its first entry is set in large type.
  const plan = $derived(planCard(entries, room, place === 0, perLine))
  const mode = $derived(!$arrange.on ? undefined : place < 0 ? 'fixed' : $arrange.picked === group ? 'picked' : 'movable')

  // The calendar lists whole local days, so its rows scroll inside the card when they do not fit.
  const weather = $derived(group === 'weather' && entries.some((entry) => entry.forecast?.length)
    ? planGlance(entries, place, $now) : null)
  const agenda = $derived(group === 'calendar' ? homeAgenda(entries, $now) : null)
  // Lunch: the whole menu for the date of the published summary, scrolled inside the card.
  const lunch = $derived(group === 'lunch' ? lunchGlance(entries) : null)
  // Schedule: today and the next rotation as two fixed rows. Without them the summary text shows as before.
  const schedule = $derived(group === 'schedule' ? scheduleGlance(entries, $now) : null)
  // Board: the cells on the display now. Without a valid frame the usual rows show.
  const board = $derived(entries.find((entry) => entry.boardFrame)?.boardFrame)
  // Movies: one shelf of titles at a time, chosen by the shared clock. Without titles the usual rows show.
  // A swipe or an arrow key pages the shelf shown and holds it for a while, on the same clock.
  let held: ShelfHold | null = $state(null)
  const movies = $derived(group === 'movies' ? movieGlance(entries, $now, room, held) : null)
  // Notifications: the text on the display now. A swipe or an arrow key reads the others in the list, and
  // the text chosen stays through the publisher's rotation until the reader steps back onto the one on
  // the display, or it is no longer listed. Nothing is sent: the place is kept here only.
  let pinned: NoticeHold | null = $state(null)
  const notice = $derived(group === 'notifications' ? noticeGlance(entries, $now, pinned) : null)
  const paused = $derived(notice?.entry.notificationPaused === true)
  const fit = $derived(notice?.shown ? glanceFit(notice.shown.text, room, place === 0, perLine, paused || !notice.live) : null)
  // What a swipe set out to turn. A gesture that ends on something else turns nothing.
  const mark = $derived(movies?.label ?? noticeMark(notice))

  $effect(() => {
    // A chosen text that is no longer listed is forgotten, even if it is listed again later.
    if (pinned && notice?.live !== false) pinned = null
  })
  /** The parts of the scrolling rows this card reads. */
  interface Scroller {
    scrollHeight: number
    clientHeight: number
    scrollTop: number
    contains(other: unknown): boolean
  }
  let scroller: Scroller | undefined = $state()
  let overflow = $state(false)
  let atEnd = $state(false)

  function measure(): void {
    overflow = scroller !== undefined && scroller.scrollHeight > scroller.clientHeight + 1
    atEnd = scroller !== undefined && scroller.scrollTop + scroller.clientHeight >= scroller.scrollHeight - 1
  }

  $effect(() => {
    // Measured again whenever the rows, the place or the mode change.
    void [agenda, lunch, place, mode]
    measure()
  })

  interface Contact { clientX: number; clientY: number; identifier: number }
  interface Gesture {
    touches: ArrayLike<Contact>
    changedTouches: ArrayLike<Contact>
    cancelable: boolean
    preventDefault(): void
  }
  let from: { x: number; y: number; label: string; id: number } | undefined

  function turn(step: number, event: { cancelable: boolean; preventDefault(): void }): void {
    if (!step || mark === undefined || $arrange.on) return
    if (event.cancelable) event.preventDefault()
    if (notice) pinned = noticeTurn(notice, pinned, step)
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
    const step = swipeStep(at.clientX - start.x, at.clientY - start.y)
    if (!step) return
    // Cancel only this gesture's click. The next tap must open detail immediately.
    if (mark === start.label) turn(step, event)
    else if (event.cancelable) event.preventDefault()
  }

  function tap(event: { target: unknown }): void {
    // Arranging always concerns the card's own group, whatever it shows.
    if ($arrange.on) pickGroup(group)
    else open(event.target, face)
  }

  /** Opens the detail of the group the card shows: the countdown's while it stands in, its own otherwise. */
  function open(target: unknown, group: string): void {
    // A touch on rows that scroll is for scrolling. The heading and the footer still open the detail.
    if (overflow && scroller?.contains(target)) return
    else if (entries.length > 0) detail.set({ title: label, group })
  }
</script>

<button
  type="button"
  class="card group"
  class:hero={place === 0}
  data-slot={slotId}
  data-testid="group-{group}"
  data-arr={mode}
  data-count={entries.length}
  aria-label={board ? label : undefined}
  aria-pressed={mode === 'picked' ? true : undefined}
  aria-disabled={mode === 'fixed' || (!$arrange.on && entries.length === 0) ? true : undefined}
  onclick={tap}
  onkeydown={(event) => turn(keyStep(event), event)}
  ontouchstart={press}
  ontouchcancel={() => (from = undefined)}
  ontouchend={release}
>
  <span class="head">
    <span class="badge tint"><Icon name={group} /></span>
    <span class="title grow ell">{label}</span>
    {#if mode === 'fixed'}
      <span class="tag quiet">Stays here</span>
    {:else if mode === 'picked'}
      <span class="tag">Picked</span>
    {:else if weather?.hidden}
      <span class="muted">{weather.hidden} more</span>
    {:else if schedule?.partial}
      <span class="school-flag" data-testid="schedule-partial">Partial</span>
    {:else if entries.length > 1 && !timers}
      <span class="muted">{entries.length}</span>
    {/if}
  </span>
  {#if timers}
    <TimerGlance card={timers} now={$now} />
  {:else if board}
    <BoardFrame frame={board} />
  {:else if weather}
    <WeatherGlance {entries} now={$now} plan={weather} />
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
    <!-- A new date or selection starts again from the top. A refresh of the same menu keeps the place. -->
    {#key lunch.mark}
      <span class="lunch-scroll" bind:this={scroller} data-testid="lunch-scroll" data-date={lunch.date} data-overflow={overflow || undefined}>
        <span class="lunch-day">
          <span class="grow" data-testid="lunch-date">{lunch.heading}</span>
          {#if lunch.stale}
            <span class="lunch-stale" data-testid="lunch-stale">Stale</span>
          {/if}
        </span>
        {#each lunch.rows as row, at (at)}
          <span class="lunch-school">{row.title}</span>
          <span class="lunch-menu">{row.text}</span>
        {/each}
      </span>
    {/key}
  {:else if schedule}
    <ScheduleGlance rows={schedule.rows} />
  {:else if notice?.shown && fit}
    <span class="note l{fit.lines}" class:large={place === 0} class:dense={fit.dense} data-testid="notice-glance">{notice.shown.text}</span>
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
        <span class="reading"><span class="grow ell">{title}</span></span>
      {/each}
    </span>
  {:else}
  {#if plan.lead}
    {@const reading = describe(plan.lead.entry, $now)}
    {#if reading.note}
      <span class="note large l{plan.lead.lines}" data-testid="entry-{plan.lead.entry.key}" data-tone={reading.tone}>
        {reading.value}
      </span>
    {:else}
      <span class="lead" data-testid="entry-{plan.lead.entry.key}" data-tone={reading.tone}>
        <span class="big ell">{reading.value}</span>
        <span class="ell">{reading.title}</span>
        {#if reading.detail}
          <span class="muted ell">{reading.detail}</span>
        {/if}
      </span>
    {/if}
  {/if}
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
    <span class="reading more">{plan.hidden} more<Icon name="next" /></span>
  {/if}
  {/if}
</button>
