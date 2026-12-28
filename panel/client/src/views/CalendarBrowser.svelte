<script lang="ts">
  import { tick, untrack } from 'svelte'
  import Icon from '../shell/Icon.svelte'
  import { calendarColor } from '../core/calendar-color.ts'
  import { civilToday } from '../core/civil.ts'
  import {
    cellFit, cellRows, daysOf, frame, known, shift, type Ask, type CalendarEvent, type CalendarSource, type Choice, type Page,
  } from '../core/calendar-range.ts'
  import type { CalendarSession } from '../core/calendar-session.ts'
  import { link } from '../core/card-actions.ts'
  import { firstRead, type Waiting } from '../core/first-read.ts'
  import { swipeStep } from '../core/swipe.ts'
  import { storage } from '../shell/runtime.ts'
  import CalendarEditor from './CalendarEditor.svelte'

  let { session, now, start, forecast, week }: {
    session: CalendarSession; now: number; start: string; forecast: ReadonlyMap<string, readonly string[]>; week?: Page
  } = $props()
  const HIDDEN = 'panel.calendar-hidden.v1'
  const AGAIN = ' The panel tries again by itself.'
  const VIEWS = [['month', 'Month'], ['week', 'Week'], ['list', 'List']] as const

  // The month, or the day tapped on Home, stands in its place from the start. Its first answer fills it.
  const unfilled = (): Page => {
    const today = civilToday(now) ?? '1970-01-01'
    return frame(start || today, today)
  }
  let own = $state.raw(untrack(unfilled))
  const empty = $derived(!own.calendars.length)
  // While the dates cannot be read, the seven days that came with Home stand in for them, as a week or as a list.
  let standing = $state.raw<'' | 'week' | 'list'>('')
  /** A person chose them, or began to read them. They stay until a key asks for other dates. */
  let kept = false
  const page = $derived<Page>(standing && week ? { ...known(week, own), view: standing, hours: standing === 'week' ? week.hours : undefined } : own)
  let picked = $state.raw(untrack(() => start))
  let hidden = $state.raw((storage()?.getItem(HIDDEN) ?? '').split(','))
  let pending = $state.raw(false)
  let failed = $state.raw(false)
  let notice = $state.raw('')
  /** Why nothing of the calendar's own is here: the first read failed, or this display may not. */
  let lost = $state.raw<Waiting>('')
  const again = $derived(lost === 'no' ? '' : AGAIN)
  const said = $derived(notice || (!lost || !empty ? '' : week ? 'Month unavailable. Showing this week.' : 'Could not load these dates.' + again))
  let choosing = $state.raw(false)
  let first = $state.raw('')
  let last = $state.raw('')
  let opened = $state.raw<{ calendar?: CalendarSource; event?: CalendarEvent; date?: string; hour?: readonly string[] }>()
  const today = $derived(civilToday(now) ?? page.today)
  const live = $derived(!!$link && Number.isFinite(now) && session.live())
  const ready = $derived(live && !empty)

  /** The dates to read. They stay wanted until they have come, and a new connection wants what is on view. */
  interface Wanted { ask: Ask; focus: string; message: string; quiet?: boolean }
  let wanted = $state.raw<Wanted | undefined>(untrack(() => ({ ask: start ? { at: start } : {}, focus: start, message: '' })))
  /** What is on view. */
  const same = (): Ask => ({ view: page.view, at: page.at, last: page.last })
  /** The same dates without the hours. Those from Home begin today, so for them it is not a week from Sunday. */
  const span = (): Ask => standing && week ? { view: 'dates', at: week.start, last: shift(week.end, -1) } : same()
  const quietly = (): Wanted => ({ ask: span(), focus: picked, message: '', quiet: true })
  $effect(() => {
    if (!live) {
      untrack(() => {
        wanted ??= quietly()
        if (!opened) pending = false
      })
      return
    }
    const next = wanted
    return next && untrack(() => firstRead(() => fetchDates(next), waiting => unread(next, waiting))).close
  })

  // Dates older than a minute are read again, unless someone is changing an event. Only a change is drawn.
  let read = 0
  $effect(() => {
    if (now - read < 60_000 || !live || wanted || pending || opened) return
    read = now
    const before = own
    void ask(span()).then(next => {
      // A change does not wait for this. An answer from before it may still show what was deleted.
      if (!pending && !wanted && own === before && !next.text && JSON.stringify(next) !== JSON.stringify(own)) own = next
    }, () => {})
  })
  /** The gateway answers in words instead when it does not show these dates. In a week it leaves no room for a hidden calendar. */
  const ask = (next: Ask) => session.request<Page & { text?: string }>({ op: 'read', ...next, ...(next.view === 'week' && { hidden }) })
  const days = $derived(daysOf(page, hidden))
  const day = $derived(days.find(item => item.date === picked))
  const shown = $derived(page.calendars.filter(source => source.available && !hidden.includes(source.source)))
  /** What stands in place of the events. While a calendar cannot be read, its days must not look free. */
  const nothing = $derived.by(() => {
    const missing = page.calendars.filter(source => !source.available).map(source => source.label)
    return !page.calendars.length && !lost ? 'Loading calendar…' : missing.length === page.calendars.length ? 'Calendar unavailable.' + again
      : (shown.length ? 'Nothing listed on the visible calendars.' : 'All available calendars are hidden.') + (missing.length ? ` ${missing.join(', ')} unavailable.` : '')
  })
  const blank = $derived(new Date(page.start).getUTCDay())

  let height = $state.raw(0)
  const fit = $derived(cellFit(height, Math.ceil((blank + days.length) / 7)))
  // A line of text in the week. It is smaller where an hour has no room for two.
  const line = $derived(page.hours && height / page.hours.length < 50 ? 16 : 22)
  /** Whole lines only: what an event over the hours has room for, and one above them. */
  const linesOf = ({ share = 0 }: Choice) => Math.max(1, Math.floor(share * height / line))

  function show(source: string, visible: boolean): void {
    hidden = visible ? hidden.filter(name => name !== source) : [...hidden, source]
    try {
      storage()?.setItem(HIDDEN, hidden.join())
    } catch { /* This display only forgets it. */ }
    // Always a new one: what is on its way was laid out for the calendars before this tap.
    if (page.hours && !standing) wanted = { ...wanted ?? quietly() }
  }

  function open(choice: NonNullable<typeof opened>): void {
    opened = choice
    notice = ''
  }

  const adds = $derived(import.meta.env.VITE_PANEL_CONTROLS === '1' && !!own.into?.length)
  /** A new event in the hour of the week that was tapped, or that day where this display adds none. */
  function begin(date: string, part: number): void {
    if (adds && ready && !wanted) open({ date, hour: page.hours!.at(part * page.hours!.length) })
    else select(date)
  }

  function select(date: string): void {
    const id = date ? 'calendar-return' : 'date-' + picked
    seen = date || picked
    picked = date
    notice = ''
    void tick().then(() => document.getElementById(id)?.focus({ preventScroll: true }))
  }

  // The list opens at the day someone comes back from, or at today. A quiet read leaves it where it is.
  let seen = ''
  const listing = $derived(page.view === 'list' && !opened && !picked && !failed && page.at)
  $effect(() => {
    if (listing) untrack(() => document.getElementById('date-' + seen) ?? document.getElementById('date-' + today))?.scrollIntoView()
  })

  /** The next or previous day, or the next dates when no day is drawn. A failure hides the open day. */
  function step(go: number): void {
    if (opened || !go) return
    if (!day || failed) return ready ? load({ ...same(), go }) : undefined
    const next = days[days.indexOf(day) + go]
    if (next) select(next.date)
  }

  // A sideways swipe moves like the arrows. The browser takes over a vertical move to scroll.
  let from: globalThis.PointerEvent | undefined
  let swiped = false
  let browser: globalThis.HTMLElement
  // Left alone, Chromium takes the end of a quick swipe for a fling and the next tap, on any button,
  // for the finger that stops it: no click follows. It must not be passive, so it is not in the markup.
  $effect(() => browser.addEventListener('touchmove', event => {
    const { clientX, clientY } = event.touches[0]
    if (from && !opened && Math.abs(clientX - from.clientX) > Math.abs(clientY - from.clientY)) event.preventDefault()
  }, { passive: false }))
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

  function load(ask: Ask, focus = '', message = ''): void {
    if (pending) return
    pending = true
    notice = ''
    choosing = false
    opened = undefined
    kept = false
    wanted = { ask, focus, message }
  }

  /** The view of these dates, or the one of the days from Home as long as nothing else has come. */
  function look(view: typeof VIEWS[number][0]): void {
    if (ready) return load({ view, at: page.near })
    standing = view === 'list' ? view : 'week'
    kept = true
  }

  async function fetchDates(next: Wanted): Promise<void> {
    await session.idle()
    if (wanted !== next) return
    try {
      const dates = await ask(opened ? span() : next.ask)
      if (wanted !== next) return
      wanted = undefined
      lost = ''
      if (notice.endsWith(AGAIN)) notice = ''
      if (dates.text) {
        notice = dates.text
        choosing = !!next.ask.last
        return
      }
      const stays = standing && (opened || kept || picked !== next.focus)
      // Someone who fills in a form keeps it, and the read only opens the way for it. A display that may
      // no longer write gets no such choices, and what was typed must not stay on it.
      if (opened && dates.into && !stays) return
      if (!stays || !opened?.event) opened = dates.into && opened
      own = dates
      if (stays) {
        // The days from Home stay, and are read next: this answer may lack some of them.
        kept = true
        return
      }
      read = now
      standing = ''
      // The dates are here, so a failure from before the break, or of a form that is gone, says nothing more.
      if (failed) notice = ''
      failed = false
      if (next.quiet) return
      picked = next.focus
      notice = next.message
    } finally {
      if (!opened) pending = false
    }
  }

  function unread(next: Wanted, waiting: Waiting): void {
    if (waiting !== 'lost' && waiting !== 'no') return
    lost = waiting
    if (waiting === 'no') {
      own = unfilled()
      opened = undefined
      failed = false
    }
    if (empty) standing ||= 'week'
    else if (next.quiet) notice ||= 'Calendar unavailable.' + AGAIN
    else {
      failed = true
      notice = next.message + ' Could not load these dates.' + AGAIN
    }
  }

  /** A change that may have arrived without a clear answer. The gateway then looks for it first. */
  let unsure = ''
  async function save(body: Record<string, unknown>): Promise<void> {
    if (pending || !opened || !session.live()) return
    pending = true
    notice = ''
    await session.idle(true)
    const asked = JSON.stringify(body)
    const reply = await session.request<{ confirmed: boolean; text: string; open?: boolean }>({ ...body, ...(asked === unsure && { again: true }) })
      .catch(() => ({ confirmed: false, open: true, text: 'Not confirmed. Check the calendar, then try again.' }))
    unsure = reply.open ? asked : ''
    pending = false
    // A successful write is followed by a view refresh, never another write.
    if (reply.confirmed) {
      // What was just saved must not stay out of sight.
      for (const source of body.into as string[] ?? []) show(source, true)
      return load(same(), picked, reply.text)
    }
    // Otherwise the form stays open as it was typed, and leaving it reads the dates again.
    failed = true
    notice = reply.text
  }
</script>

{#snippet add()}
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && (adds || empty)}
    <button type="button" class="chip primary add" data-testid="calendar-add" disabled={!ready || !!wanted}
      onclick={() => open({})} onkeydown={picked ? back : undefined}>+ Add event</button>
  {/if}
{/snippet}

{#snippet card(choice: Choice)}
  {@const { calendar, event } = choice}
  <article class="card" data-calendar-color={calendarColor(calendar.label)}>
    <p class="source">{calendar.label}{event.recurring ? ' · ' + (event.repeat || 'Repeats') : ''}</p>
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && (event.edit || event.remove)}
      <button type="button" class="agenda-title" onclick={() => open(choice)} onkeydown={picked ? back : undefined}>
        <span>{event.title || 'Untitled event'}</span><Icon name="next" />
      </button>
    {:else}
      <h2 class="agenda-title">{event.title || 'Untitled event'}</h2>
    {/if}
    <p>{event.when}</p>
    {#if event.location}<p class="muted">{event.location}</p>{/if}
    {#if event.notes}<p class="muted">{event.notes}</p>{/if}
  </article>
{/snippet}

{#snippet words({ event, time }: Choice)}
  {#if time}<span class="time">{time}</span>{/if}
  {event.title || 'Untitled event'}
{/snippet}

{#snippet slot(choice: Choice, date: string)}
  <button type="button" class="entry" style:inset={choice.inset} data-calendar-color={calendarColor(choice.calendar.label)}
    onclick={() => import.meta.env.VITE_PANEL_CONTROLS === '1' ? open(choice) : select(date)}>
    <span class="two" style:-webkit-line-clamp={linesOf(choice)}>{@render words(choice)}</span>
  </button>
{/snippet}

<section class="browser" class:standing aria-label="Calendar dates" aria-busy={pending} inert={pending && !empty} data-testid="calendar-browser" bind:this={browser}
  onpointerdown={event => { from = event.isPrimary ? event : undefined; swiped = false }} onpointerup={release} onpointercancel={() => from = undefined}
  onclickcapture={event => { if (swiped && event.detail) event.stopPropagation() }}>
  {#if !live && !opened}
    <p role="status">Calendar disconnected. It comes back by itself.</p>
  {:else if said && !opened}
    <p role="status" class:long={said.length > 140}>{said}</p>
  {/if}
  {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && opened}
    <CalendarEditor page={own} calendar={opened.calendar} event={opened.event} date={opened.date ?? (picked || page.fresh)} hour={opened.hour} {pending} live={live && !wanted} notice={said}
      {save} back={() => failed && session.live() ? load(same(), picked, notice) : opened = undefined} />
  {:else if day && !failed}
    <div class="tools">
      <button type="button" class="chip" id="calendar-return" onclick={() => select('')} onkeydown={back}>
        <Icon name="back" />Back to {page.view}
      </button>
      <button type="button" class="chip icon" aria-label="Previous day" disabled={day === days[0]} onclick={() => step(-1)}><Icon name="back" /></button>
      <button type="button" class="chip icon" aria-label="Next day" disabled={day === days.at(-1)} onclick={() => step(1)}><Icon name="next" /></button>
      <h2>{day.name}</h2>
      {@render add()}
    </div>
    <section class="listed" aria-label="Selected date" data-testid="calendar-list">
      {#each day.events as choice (choice.event)}
        {@render card(choice)}
      {:else}
        <p class="muted" class:wait={!page.calendars.length && !lost}>{nothing}</p>
      {/each}
    </section>
  {:else}
    <div class="tools">
      <!-- Both before the name, whose length would push "Today" under a finger that taps on. -->
      <button class="chip icon" type="button" aria-label="Previous" disabled={!ready}
        onclick={() => step(-1)}><Icon name="back" /></button>
      <button class="chip icon" type="button" aria-label="Next" disabled={!ready}
        onclick={() => step(1)}><Icon name="next" /></button>
      <h2>{page.label}</h2>
      <button class="chip tint" type="button" disabled={!ready} onclick={() => load({ view: page.view === 'dates' ? 'month' : page.view })}>Today</button>
      {#if !page.calendars.length}
        <span class="filters" class:wait={!said} role="status">{said ? '' : 'Loading calendar…'}</span>
      {:else if !failed}
        <div class="tools filters" role="group" aria-label="Calendars to show">
          {#each page.calendars as calendar (calendar.source)}
            {@const off = hidden.includes(calendar.source)}
            <button type="button" class="chip source" data-calendar-color={calendarColor(calendar.label)}
              aria-label={calendar.available ? undefined : calendar.label + ' unavailable'}
              disabled={!calendar.available} aria-pressed={!off && calendar.available} onclick={() => show(calendar.source, off)}>
              {calendar.label}
            </button>
          {/each}
        </div>
      {/if}
      <div class="tools views" role="group" aria-label="View">
        {#each VIEWS as [view, name] (view)}
          <!-- Until the calendar answers, Week and List show the days from Home. -->
          <button class="chip" class:tint={page.view === view} type="button" aria-pressed={page.view === view} data-testid="calendar-{view}"
            disabled={!ready && (view === 'month' || !week)} onclick={() => look(view)}>{name}</button>
        {/each}
      </div>
      <button class="chip icon" type="button" aria-label="Date range" disabled={!ready} aria-expanded={choosing}
        onclick={() => choosing ? choosing = false : choose()}><Icon name="calendar" /></button>
      {#if failed}
        <button class="chip" type="button" disabled={!ready} onclick={() => load(same())}>Refresh</button>
      {:else}
        {@render add()}
      {/if}
    </div>
    {#if choosing}
      <div class="tools">
        <label>From <input type="date" value={first} oninput={e => first = e.currentTarget.value} /></label>
        <label>Through <input type="date" value={last} oninput={e => last = e.currentTarget.value} /></label>
        <button class="chip primary" type="button" disabled={!first || !last || !live}
          onclick={() => load({ view: 'dates', at: first, last })}>Show dates</button>
        <button class="chip" type="button" disabled={!first || !live}
          onclick={() => load({ at: first })}>Show month</button>
      </div>
    {/if}
    {#if failed}
      <!-- The notice above says why. -->
    {:else if page.hours}
      <div class="week" class:compact={line < 22} role="group" aria-label="Days" style:--hours={page.hours.length}>
        <div class="hours" aria-hidden="true"><div>{#each page.hours as [from, , name] (from)}<span>{name}</span>{/each}</div></div>
        {#each days as item (item.date)}
          {@const whole = item.events.filter(choice => !choice.inset)}
          {@const more = whole.length > 3 ? whole.length - 2 : 0}
          <div aria-current={today === item.date ? 'date' : undefined}>
            <button type="button" class="day" id="date-{item.date}" data-testid="calendar-day-{item.date}"
              aria-label="{item.name}, {item.events.length} listed" onclick={() => select(item.date)}>
              {item.head[0]} <span class="number">{item.head[1]}</span>
            </button>
            <div>
              {#each more ? whole.slice(0, 2) : whole as choice (choice.event)}{@render slot(choice, item.date)}{/each}
              {#if more}<button type="button" class="entry" onclick={() => select(item.date)}>+{more} more</button>{/if}
            </div>
            <div class="slots" bind:clientHeight={height}>
              <button type="button" aria-label="{item.name}, {adds ? 'add an event' : 'open'}" onclick={event => begin(item.date, event.offsetY / height)}></button>
              {#each item.events.filter(choice => choice.inset) as choice (choice.event)}{@render slot(choice, item.date)}{/each}
              {#if live && page.now && today === item.date}<span class="now" style:top={page.now}></span>{/if}
            </div>
          </div>
        {/each}
      </div>
    {:else if page.view === 'list'}
      {#key page.at}
        <div class="list" data-testid="calendar-agenda">
          {#each days.filter(item => item.events.length || item.date === today) as item (item.date)}
            <section>
              <button type="button" id="date-{item.date}" aria-current={today === item.date ? 'date' : undefined}
                aria-label="{item.name}, {item.events.length} listed" onclick={() => select(item.date)}>
                {item.head[0]} <span class="number">{item.head[1]}</span>
              </button>
              <div class="listed">
                {#each forecast.get(item.date) as line (line)}<p class="muted">{line}</p>{/each}
                {#each item.events as choice (choice.event)}{@render card(choice)}{:else}<p class="muted">{nothing}</p>{/each}
              </div>
            </section>
          {:else}
            <p class="muted">{nothing}</p>
          {/each}
        </div>
      {/key}
    {:else}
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
            class:outside={item.out}
            aria-current={today === item.date ? 'date' : undefined} data-count={item.events.length}
            aria-label="{item.name}, {item.events.length} listed" onclick={() => select(item.date)}>
            <span class="day">
              <span class="number">{item.head[1]}</span>
              {#if extra > 0}<span class="more">+{extra} more</span>{/if}
            </span>
            {#each cellRows(item.events, fit.limit) as [choice, lines] (choice.event)}
              <span class="entry" class:two={lines > 1} data-calendar-color={calendarColor(choice.calendar.label)}>{@render words(choice)}</span>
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
    display: flex;
    flex: 1;
    flex-direction: column;
    min-height: 0;
    gap: clamp(4px, .65vh, 8px);
    overflow-y: auto;
    touch-action: pan-y;
    font: 450 clamp(15px, 1vw, 19px)/1.3 var(--font);
  }
  /* Close shares the row of the month or day, which leaves each week another line. It lies above
   * that row, whose empty start would otherwise take its taps. */
  :global(.detail:has(> .browser > .tools) > .line) { position: relative; z-index: 1; width: max-content; height: 48px; margin-bottom: calc(-48px - var(--gap)); }
  /* No notice of a lost link either, which would cover that row. The calendar tells it in a line of its own. */
  :global(.detail:has(> .browser > .tools) > .line > :is(h1, .banner)) { display: none; }
  :global(.detail:has(> .browser > .tools) > .line > .close) { min-height: 48px; }
  .browser > .tools:first-of-type { order: -1; padding-left: 116px; }
  /* The link or a read goes and comes back while a finger is on its way to a day. So this line takes no room of
   * its own: it stands left of the grip, where nothing else is. Only a text of three rows stays above the days. */
  @media (min-width: 861px) {
    .browser > p:not(.long) { position: absolute; z-index: 2; top: 10px; left: 24px; max-width: calc(50% - 56px); pointer-events: none; }
  }
  [aria-busy='true'] > .dates { opacity: .5; }
  .tools { display: flex; flex: none; flex-wrap: wrap; align-items: center; gap: 6px; }
  .chip:not(.icon), input { padding: 0 12px; font: inherit; }
  input { min-height: var(--tap); border: 1px solid var(--line); border-radius: var(--control); color: inherit; background: var(--surface); }
  h2 { font: 600 clamp(22px, 1.55vw, 30px)/1.15 var(--font); letter-spacing: -.02em; }
  .tools h2 { margin-inline: 6px; }
  /* The days from Home can stand here for long, so what needs the calendar is clearly off. */
  .standing .tools > :disabled:not(.source) { opacity: .4; }
  .filters { margin-inline: auto; }
  .add { margin-left: auto; }
  .filters ~ .add { margin-left: 0; }
  .source { display: flex; align-items: center; gap: 8px; font-weight: 550; }
  .source::before { content: ''; width: .75em; height: .75em; border-radius: 50%; background: var(--calendar-color); }
  .source[aria-pressed='true'] { background: color-mix(in srgb, var(--calendar-color) 17%, var(--surface)); }
  .source[aria-pressed='false']::before { background: none; box-shadow: inset 0 0 0 2px var(--muted); }
  .source[aria-pressed='false']:enabled { text-decoration: line-through; color: var(--muted); }
  /* Marked like a tile in a room that is unavailable. The word itself would make the key longer and move the ones after it. */
  .source:disabled { outline: 1px dashed; outline-offset: -1px; background: none; }
  .source:disabled::before { background: linear-gradient(var(--muted) 0 0) center / 50% 2px no-repeat; }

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
  .dates.compact button { padding: 2px 3px; font-size: 14px; line-height: 18px; }
  .dates.compact .entry { line-height: 16px; margin-top: 2px; }

  /* Heading, whole days and hours share their rows over the seven days. The hours take what is left,
   * and scroll below the headings where that is too little. */
  .week {
    display: grid; flex: 1; min-height: 0; overflow-y: auto; touch-action: pan-y; gap: 0 4px; font: 500 clamp(15px, .91vw, 18px)/22px var(--font);
    grid-template: var(--tap) auto minmax(calc(var(--hours) * 36px), 1fr) / auto repeat(7, minmax(0, 1fr));
  }
  .week.compact { font-size: 14px; line-height: 16px; }
  .week > * { display: grid; grid-row: 1 / -1; grid-template-rows: subgrid; border-radius: 9px; background: var(--surface); }
  .week > [aria-current] { background: color-mix(in srgb, var(--primary) 12%, var(--surface)); box-shadow: inset 0 0 0 2px var(--primary); }
  .week .day {
    grid-area: 1 / 1 / -1; align-self: start; position: sticky; top: 0; z-index: 1; justify-content: center; gap: .2em;
    padding: 2px; border-radius: 9px; background: inherit; background-clip: content-box; font-size: 1.1em;
  }
  .week > * > div { grid-area: 2 / 1; }
  .week .entry:not([data-calendar-color]) { --calendar-color: var(--muted); }
  .week .entry { position: relative; overflow: visible; width: calc(100% - 6px); min-height: 36px; margin: 0 3px 4px; padding-block: 0; line-height: inherit; text-align: left; }
  .week .slots, .hours > div { grid-row: 3; }
  .slots { position: relative; background: repeating-linear-gradient(var(--line) 0 1px, transparent 1px calc(100% / var(--hours))); }
  .slots > * { position: absolute; }
  .slots > button:first-child { z-index: -2; inset: 0; width: 100%; }
  .week .two { overflow: hidden; overflow-wrap: anywhere; }
  /* The line of the time now passes behind the words. */
  [aria-current] > .slots .two { position: relative; z-index: 3; border-radius: inherit; background: inherit; }
  .week .slots > .entry { position: absolute; display: flex; align-items: start; width: auto; min-width: 0; min-height: 0; margin: 1px 2px 1px 1px; }
  /* A short event is easy to hit: its free surroundings belong to it, but never the next event. */
  .week > * > div { isolation: isolate; }
  .week .entry::after { content: ''; position: absolute; z-index: -1; inset: min(0px, (100% - 48px) / 2) 0; }
  .week > .hours { background: none; color: var(--muted); font-size: .85em; text-align: right; }
  .hours > * { display: grid; grid-auto-rows: 1fr; }
  .now { inset-inline: 0; z-index: 2; border-top: 3px solid var(--critical); pointer-events: none; }
  .views { gap: 2px; }

  .list { flex: 1; min-height: 0; overflow-y: auto; touch-action: pan-y; }
  .list > section { display: grid; grid-template-columns: 8em minmax(0, 1fr); gap: var(--gap); padding-block: 8px; border-top: 1px solid var(--line); }
  .list > section > button { display: block; align-self: start; min-height: var(--tap); padding: 4px 8px; font: 600 1.2em/1.3 var(--font); text-align: left; }
  /* The day has the notes whole. */
  .list p.muted { display: -webkit-box; overflow: hidden; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; }
  .listed { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr)); align-items: start; gap: var(--gap); }
  .listed .card { display: grid; gap: 8px; border-top: 5px solid var(--calendar-color); overflow-wrap: anywhere; }
  .agenda-title { display: flex; align-items: center; justify-content: space-between; font-size: 1.2em; font-weight: 600; line-height: 28px; letter-spacing: normal; text-align: left; }
  /* The touch target reaches past the line, so titles stay level across cards. */
  button.agenda-title { margin-block: -10px; }
  .listed .muted { white-space: pre-line; }
  .listed > .muted { grid-column: 1 / -1; padding-top: 6px; }
  @media (hover: hover) and (pointer: fine) {
    .dates button:hover:not(:active) { box-shadow: inset 0 0 0 2px var(--primary); }
  }
</style>
