<script lang="ts">
  import { tick, untrack } from 'svelte'
  import Icon from '../shell/Icon.svelte'
  import { calendarColor } from '../core/calendar-color.ts'
  import { civilToday } from '../core/civil.ts'
  import {
    cellFit, cellRows, cellTime, customRange, dateLabel, daysOf, inMonth, monthOf, moveRange, newDate, rangeLabel, shift,
    type CalendarEvent, type CalendarSource, type Page, type Range,
  } from '../core/calendar-range.ts'
  import type { CalendarSession } from '../core/calendar-session.ts'
  import { link } from '../core/card-actions.ts'
  import { firstRead, type Waiting } from '../core/first-read.ts'
  import { swipeStep } from '../core/swipe.ts'
  import { storage } from '../shell/runtime.ts'
  import CalendarEditor from './CalendarEditor.svelte'

  let { session, now, start, exit }: {
    session: CalendarSession; now: number; start: string; exit: (failure?: Waiting) => void
  } = $props()
  const HIDDEN = 'panel.calendar-hidden.v1'

  // The month, or the day tapped on Home, stands in its place from the start. Its first answer fills it.
  let page = $state.raw<Page>(untrack(() => {
    const today = civilToday(now) ?? '1970-01-01'
    return { ...monthOf(start || today), today, calendars: [] }
  }))
  const empty = $derived(!page.calendars.length)
  let picked = $state.raw(untrack(() => start))
  let monthly = $state.raw(true)
  let hidden = $state.raw((storage()?.getItem(HIDDEN) ?? '').split(','))
  let pending = $state.raw(false)
  let failed = $state.raw(false)
  let notice = $state.raw('')
  let choosing = $state.raw(false)
  let first = $state.raw('')
  let last = $state.raw('')
  let opened = $state.raw<{ calendar?: CalendarSource; event?: CalendarEvent }>()
  const today = $derived(civilToday(now) ?? page.today)
  const live = $derived(!!$link && Number.isFinite(now) && session.live())
  const ready = $derived(live && !empty)

  /** The dates to read. They stay wanted until they have come, and a new connection wants what is on view. */
  interface Wanted { bounds?: Range; month: boolean; focus: string; message: string; quiet?: boolean }
  let wanted = $state.raw<Wanted | undefined>(untrack(() => ({ bounds: start ? page : undefined, month: true, focus: start, message: '' })))
  $effect(() => {
    if (!live) {
      session.lost()
      untrack(() => {
        wanted ??= { bounds: page, month: monthly, focus: picked, message: '', quiet: true }
        if (!opened) pending = false
      })
      return
    }
    const next = wanted
    return next && untrack(() => firstRead(() => fetchDates(next), waiting => unread(next, waiting))).close
  })

  // Dates older than a minute are read again, unless someone is changing an event. Only a change is drawn.
  let read = 0
  /** The request on its way, which can be from before a break. The next one waits for it. */
  let behind: Promise<void> | undefined
  $effect(() => {
    if (now - read < 60_000 || !live || wanted || pending || opened) return
    read = now
    void ask(page).then(next => {
      if (!pending && JSON.stringify(next) !== JSON.stringify(page)) page = next
    }, () => {})
  })
  function request<T>(body: Record<string, unknown>): Promise<T> {
    const answer = session.request<T>(body)
    behind = answer.then(() => {}, () => {})
    return answer
  }
  const ask = (bounds?: Range) => request<Page>({ op: 'read', ...(bounds && { start: bounds.start, end: bounds.end }) })
  const range = $derived(customRange(first, last))
  const days = $derived(daysOf(page, hidden))
  const day = $derived(days.find(item => item.date === picked))
  const shown = $derived(page.calendars.filter(source => source.available && !hidden.includes(source.source)))
  const blank = $derived(new Date(page.start).getUTCDay())

  let height = $state.raw(0)
  const fit = $derived(cellFit(height, Math.ceil((blank + days.length) / 7)))

  function show(source: string, visible: boolean): void {
    hidden = visible ? hidden.filter(name => name !== source) : [...hidden, source]
    try {
      storage()?.setItem(HIDDEN, hidden.join())
    } catch { /* This display only forgets it. */ }
  }

  function open(choice: { calendar?: CalendarSource; event?: CalendarEvent }): void {
    opened = choice
    notice = ''
  }

  function select(date: string): void {
    const id = date ? 'calendar-return' : 'date-' + picked
    picked = date
    notice = ''
    void tick().then(() => document.getElementById(id)?.focus({ preventScroll: true }))
  }

  /** The next or previous day, or the month or range when no day is drawn. A failure hides the open day. */
  function step(direction: number): void {
    if (opened || !direction) return
    if (!day || failed) void load(moveRange(page, direction as -1 | 1, monthly), monthly)
    else if (days.some(item => item.date === shift(picked, direction))) select(shift(picked, direction))
  }

  // A sideways swipe moves like the arrows. The browser takes over a vertical move to scroll.
  let from: globalThis.PointerEvent | undefined
  let swiped = false
  function release(event: globalThis.PointerEvent): void {
    const direction = from?.pointerId === event.pointerId ? swipeStep(event.clientX - from.clientX, event.clientY - from.clientY) : 0
    from = undefined
    swiped = direction !== 0
    step(direction)
  }

  function back(event: globalThis.KeyboardEvent): void {
    if (event.key !== 'Escape' || event.repeat) return
    event.preventDefault()
    select('')
  }

  function choose(): void {
    first = page.start
    last = shift(page.end, -1)
    choosing = true
  }

  function load(bounds?: Range, month = true, focus = '', message = ''): void {
    if (pending) return
    pending = true
    notice = ''
    choosing = false
    opened = undefined
    wanted = { bounds, month, focus, message }
  }

  async function fetchDates(next: Wanted): Promise<void> {
    await behind
    try {
      const dates = await ask(opened ? page : next.bounds)
      if (wanted !== next) return
      wanted = undefined
      if (notice === AGAIN) notice = ''
      // Someone who fills in a form keeps it, and the read only opens the way for it. A display that may
      // no longer write gets no such choices, and what was typed must not stay on it.
      if (opened && dates.into) return
      opened = undefined
      page = dates
      read = now
      // The dates are here, so a failure from before the break, or of a form that is gone, says nothing more.
      if (failed) notice = ''
      failed = false
      if (next.quiet) return
      monthly = next.month
      picked = next.focus
      notice = next.message
    } finally {
      if (!opened) pending = false
    }
  }

  const AGAIN = 'Calendar unavailable. The panel tries again by itself.'
  function unread(next: Wanted, waiting: Waiting): void {
    if (waiting !== 'lost' && waiting !== 'no') return
    if (empty || waiting === 'no') return exit(waiting)
    if (next.quiet) notice ||= AGAIN
    else {
      failed = true
      notice = next.message + ' Could not load these dates. The panel tries again by itself.'
    }
  }

  /** A change that may have arrived without a clear answer. The gateway then looks for it first. */
  let unsure = ''
  async function save(body: Record<string, unknown>): Promise<void> {
    if (pending || !opened || !session.live()) return
    pending = true
    notice = ''
    await behind
    const asked = JSON.stringify(body)
    const reply = await request<{ confirmed: boolean; text: string; open?: boolean }>({ ...body, ...(asked === unsure && { again: true }) })
      .catch(() => ({ confirmed: false, open: true, text: 'Not confirmed. Check the calendar, then try again.' }))
    unsure = reply.open ? asked : ''
    pending = false
    // A successful write is followed by a view refresh, never another write.
    if (reply.confirmed) {
      // What was just saved must not stay out of sight.
      for (const source of body.into as string[] ?? []) show(source, true)
      return load(page, monthly, picked, reply.text)
    }
    // Otherwise the form stays open as it was typed, and leaving it reads the dates again.
    failed = true
    notice = reply.text
  }
</script>

{#snippet add()}
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && (page.into?.length || empty)}
    <button type="button" class="chip primary add" data-testid="calendar-add" disabled={!ready || !!wanted}
      onclick={() => open({})} onkeydown={picked ? back : undefined}>+ Add event</button>
  {/if}
{/snippet}

<section class="agenda browser" aria-label="Calendar dates" aria-busy={pending} inert={pending && !empty} data-testid="calendar-browser"
  onpointerdown={event => { from = event.isPrimary ? event : undefined; swiped = false }} onpointerup={release} onpointercancel={() => from = undefined}
  onclickcapture={event => { if (swiped && event.detail) event.stopPropagation() }}>
  {#if !live && !opened}
    <p role="status">Calendar disconnected. It comes back by itself.</p>
  {:else if notice && !opened}
    <p role="status">{notice}</p>
  {/if}
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && opened}
    <CalendarEditor {page} calendar={opened.calendar} event={opened.event} date={newDate(page, picked, today, monthly)} {pending} live={live && !wanted} {notice}
      {save} back={() => failed && session.live() ? load(page, monthly, picked, notice) : opened = undefined} />
  {:else if day && !failed}
    <div class="tools">
      <button type="button" class="chip" id="calendar-return" onclick={() => select('')} onkeydown={back}>
        <Icon name="back" />Back to {monthly ? 'month' : 'dates'}
      </button>
      <button type="button" class="chip icon" aria-label="Previous day" disabled={picked <= page.start} onclick={() => step(-1)}><Icon name="back" /></button>
      <h2>{dateLabel(picked)}</h2>
      <button type="button" class="chip icon" aria-label="Next day" disabled={shift(picked, 1) >= page.end} onclick={() => step(1)}><Icon name="next" /></button>
      {@render add()}
    </div>
    <section class="listed" aria-label="Selected date" data-testid="calendar-list">
      {#each day.events as choice (choice.event)}
        {@const { calendar, event } = choice}
        {@const editable = import.meta.env.VITE_PANEL_CONTROLS === '1' && (event.edit || event.remove)}
        <article class="card" data-calendar-color={calendarColor(calendar.label)}>
          <p class="source">{calendar.label}{event.recurring ? ' · ' + (event.repeat || 'Repeats') : ''}</p>
          {#if editable}
            <button type="button" class="agenda-title" onclick={() => open(choice)} onkeydown={back}>
              <span>{event.title || 'Untitled event'}</span><Icon name="next" />
            </button>
          {:else}
            <h2 class="agenda-title">{event.title || 'Untitled event'}</h2>
          {/if}
          <p>{event.when}</p>
          {#if event.location}<p class="muted">{event.location}</p>{/if}
          {#if event.notes}<p class="muted">{event.notes}</p>{/if}
        </article>
      {:else}
        <p class="muted">{empty ? 'Loading calendar…' : shown.length ? 'Nothing listed on the visible calendars.' : 'All available calendars are hidden.'}</p>
      {/each}
    </section>
  {:else}
    <div class="tools">
      <button class="chip icon" type="button" aria-label="Previous" disabled={!ready}
        onclick={() => step(-1)}><Icon name="back" /></button>
      <h2>{rangeLabel(page, monthly)}</h2>
      <button class="chip icon" type="button" aria-label="Next" disabled={!ready}
        onclick={() => step(1)}><Icon name="next" /></button>
      <button class="chip tint" type="button" disabled={!ready} onclick={() => load(monthOf(today), true)}>Today</button>
      {#if empty}
        <span class="filters" role="status">Loading calendar…</span>
      {:else if !failed}
        <div class="tools filters" role="group" aria-label="Calendars to show">
          {#each page.calendars as calendar (calendar.source)}
            {@const off = hidden.includes(calendar.source)}
            <button type="button" class="chip source" data-calendar-color={calendarColor(calendar.label)}
              disabled={!calendar.available} aria-pressed={!off && calendar.available} onclick={() => show(calendar.source, off)}>
              {calendar.label}{!calendar.available ? ' unavailable' : ''}
            </button>
          {/each}
        </div>
      {/if}
      <button class="chip" type="button" data-testid="calendar-week" onclick={() => exit()}>Week</button>
      <button class="chip" type="button" disabled={!ready} aria-expanded={choosing}
        onclick={() => choosing ? choosing = false : choose()}>Date range</button>
      <button class="chip" type="button" disabled={!ready}
        onclick={() => load(page, monthly)}>Refresh</button>
      {#if !failed}{@render add()}{/if}
    </div>
    {#if choosing}
      <div class="tools">
        <label>From <input type="date" bind:value={first} /></label>
        <label>Through <input type="date" bind:value={last} /></label>
        <button class="chip primary" type="button" disabled={!range || !live}
          onclick={() => range && load(range, false)}>Show dates</button>
        <button class="chip" type="button" disabled={!first || !live}
          onclick={() => load(monthOf(first), true)}>Show month</button>
        {#if !range}<span role="status">Choose 1 to 42 days.</span>{/if}
      </div>
    {/if}
    {#if !failed}
      <div class="weekdays" aria-hidden="true">
        {#each ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'] as name (name)}
          <span>{name}</span>
        {/each}
      </div>
      <div class="dates" class:compact={fit.compact} role="group" aria-label="Days" inert={empty} bind:clientHeight={height}>
        {#each Array.from({ length: blank }, (_, index) => index) as index (index)}<span></span>{/each}
        {#each days as item (item.date)}
          {@const extra = item.events.length - fit.limit}
          <button type="button" id="date-{item.date}" data-testid="calendar-day-{item.date}"
            class:outside={monthly && item.date.slice(0, 7) !== inMonth(page).slice(0, 7)}
            aria-current={today === item.date ? 'date' : undefined} data-count={item.events.length}
            aria-label="{dateLabel(item.date)}, {item.events.length} listed" onclick={() => select(item.date)}>
            <span class="day">
              <span class="number">{monthly ? Number(item.date.slice(-2)) : item.date.slice(5).replace('-', '/')}</span>
              {#if extra > 0}<span class="more">+{extra} more</span>{/if}
            </span>
            {#each cellRows(item.events, fit.limit) as [choice, lines] (choice.event)}
              {@const time = cellTime(choice.event, item.date)}
              <span class="entry" class:two={lines > 1} data-calendar-color={calendarColor(choice.calendar.label)}>
                {#if time}<span class="time">{time}</span>{/if}
                {choice.event.title || 'Untitled event'}
              </span>
            {/each}
          </button>
        {/each}
      </div>
    {/if}
  {/if}
</section>

<style>
  /* Leave the shell, its dismiss area and the room dock reachable. */
  :global(.frame main .home > .detail:has(> .browser)) { inset: 1.2vh 2.5vw; gap: var(--gap); }
  .browser {
    --tap: 48px;
    gap: clamp(4px, .65vh, 8px);
    overflow-y: auto;
    touch-action: pan-y;
    font: 450 clamp(15px, 1vw, 19px)/1.3 var(--font);
  }
  /* Close shares the row of the month or day, which leaves each week another line. It lies above
   * that row, whose empty start would otherwise take its taps. */
  :global(.detail:has(> .browser > .tools) > .line) { position: relative; z-index: 1; width: max-content; height: 48px; margin-bottom: calc(-48px - var(--gap)); }
  :global(.detail:has(> .browser > .tools) > .line > h1) { display: none; }
  :global(.detail:has(> .browser > .tools) > .line > .close) { min-height: 48px; }
  .browser > .tools:first-of-type { order: -1; padding-left: 116px; }
  [aria-busy='true'] > .dates { opacity: .5; }
  .tools { display: flex; flex: none; flex-wrap: wrap; align-items: center; gap: 6px; }
  .chip:not(.icon), input { padding: 0 12px; font: inherit; }
  input { min-height: var(--tap); border: 1px solid var(--line); border-radius: var(--control); color: inherit; background: var(--surface); }
  h2 { font: 600 clamp(22px, 1.55vw, 30px)/1.15 var(--font); letter-spacing: -.02em; }
  .tools h2 { margin-inline: 6px; }
  .filters { margin-inline: auto; }
  .add { margin-left: auto; }
  .filters ~ .add { margin-left: 0; }
  .source { display: flex; align-items: center; gap: 8px; font-weight: 550; }
  .source::before { content: ''; width: .75em; height: .75em; border-radius: 50%; background: var(--calendar-color); }
  .source[aria-pressed='true'] { background: color-mix(in srgb, var(--calendar-color) 17%, var(--surface)); }
  .source[aria-pressed='false']::before { background: none; box-shadow: inset 0 0 0 2px var(--muted); }
  .source[aria-pressed='false']:enabled { text-decoration: line-through; color: var(--muted); }

  .weekdays, .dates { display: grid; gap: 4px; grid-template-columns: repeat(7, minmax(0, 1fr)); }
  .weekdays { text-align: center; color: var(--muted); font-weight: 550; }
  .dates { flex: 1; min-height: 0; grid-auto-rows: minmax(56px, 1fr); }
  .dates button {
    display: flex; flex-direction: column; min-width: 0; padding: 4px;
    background: var(--surface); border-radius: 9px; font: 500 clamp(15px, .91vw, 18px)/22px var(--font);
  }
  .dates button:nth-child(7n+1), .dates button:nth-child(7n) { background: color-mix(in srgb, var(--surface) 80%, var(--high)); }
  .dates button[aria-current] { background: color-mix(in srgb, var(--primary) 12%, var(--surface)); box-shadow: inset 0 0 0 2px var(--primary); }
  /* Today keeps its ring over the light of a press. */
  .dates button[aria-current]:active { box-shadow: inset 0 0 0 2px var(--primary), inset 0 0 0 50vmax color-mix(in srgb, currentColor 18%, transparent); }
  .day { display: flex; align-items: center; justify-content: space-between; font-weight: 600; }
  .number { padding-inline: .38em; }
  [aria-current] .number { border-radius: var(--pill); background: var(--primary); color: var(--on-primary); }
  .outside > * { opacity: .55; }
  .more { font-size: .9em; line-height: 1; color: var(--primary); margin-right: 4px; }
  .entry {
    display: block; overflow: hidden; margin-top: 3px; padding-inline: .32em; text-overflow: ellipsis; white-space: nowrap;
    background: color-mix(in srgb, var(--calendar-color) 21%, var(--surface));
    border-left: 4px solid var(--calendar-color); border-radius: 5px;
  }
  .time { margin-right: .3em; font-size: .9em; font-weight: 650; color: color-mix(in srgb, var(--calendar-color) 55%, var(--ink)); }
  .two { display: -webkit-box; white-space: normal; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
  .compact button { padding: 2px 3px; font-size: 14px; line-height: 18px; }
  .compact .entry { line-height: 16px; margin-top: 2px; }
  .listed { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr)); align-items: start; gap: var(--gap); }
  .listed .card { display: grid; gap: 8px; border-top: 5px solid var(--calendar-color); overflow-wrap: anywhere; }
  .agenda-title { display: flex; align-items: center; justify-content: space-between; font-size: 1.2em; font-weight: 600; line-height: 28px; letter-spacing: normal; text-align: left; }
  /* The touch target reaches past the line, so titles stay level across cards. */
  button.agenda-title { margin-block: -10px; }
  .listed .muted { white-space: pre-line; }
  @media (hover: hover) and (pointer: fine) {
    .dates button:hover:not(:active) { box-shadow: inset 0 0 0 2px var(--primary); }
  }
</style>
