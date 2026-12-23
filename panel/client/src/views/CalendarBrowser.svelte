<script lang="ts">
  import { untrack } from 'svelte'
  import { civilToday } from '../core/civil.ts'
  import {
    customRange, dateLabel, daysOf, monthOf, moveRange, rangeLabel, shift, when,
    type CalendarEvent, type CalendarSource, type Page, type Range,
  } from '../core/calendar-range.ts'
  import type { CalendarSession } from '../core/calendar-session.ts'
  import CalendarEditor from './CalendarEditor.svelte'

  let { initial, session, now, exit }: {
    initial: Page; session: CalendarSession; now: number; exit: () => void
  } = $props()

  let page = $state.raw(untrack(() => initial))
  let picked = $state(untrack(() => initial.today))
  let monthly = $state(true)
  let hidden = $state.raw<string[]>([])
  let pending = $state(false)
  let failed = $state(false)
  let notice = $state('')
  let choosing = $state(false)
  let first = $state('')
  let last = $state('')
  let opened = $state.raw<{ calendar: CalendarSource; event?: CalendarEvent }>()
  const today = $derived(civilToday(now) ?? page.today)
  const live = $derived(Number.isFinite(now) && session.live())
  const range = $derived(customRange(first, last))
  const days = $derived(daysOf(page, hidden))
  const day = $derived(days.find(item => item.date === picked))
  const shown = $derived(page.calendars.filter(source => source.available && !hidden.includes(source.source)))
  const blank = $derived(new Date(page.start).getUTCDay())

  function choose(): void {
    first = page.start
    last = shift(page.end, -1)
    choosing = true
  }

  async function load(bounds: Range, month: boolean, focus = bounds.start, message = ''): Promise<void> {
    if (pending || !session.live()) return
    pending = true
    notice = ''
    choosing = false
    opened = undefined
    try {
      page = await session.request<Page>({ op: 'read', start: bounds.start, end: bounds.end })
      monthly = month
      picked = focus
      failed = false
      notice = message
    } catch {
      failed = true
      notice = message + ' Could not load these dates. Choose a shorter range or go back to the week.'
    } finally {
      pending = false
    }
  }

  async function save(body: Record<string, unknown>): Promise<void> {
    if (pending || !opened || failed || !session.live()) return
    pending = true
    notice = ''
    try {
      const reply = await session.request<{ confirmed: boolean }>(body)
      if (reply.confirmed !== true) throw new Error('unconfirmed')
    } catch (error) {
      failed = true
      opened = undefined
      notice = error instanceof Error && error.message === 'conflict'
        ? 'Calendar changed or event already exists. Refresh before making changes.'
        : error instanceof Error && error.message === 'rejected'
          ? 'Change refused. Check the date and use plain text without links.'
          : 'Change not confirmed. Check the calendar before trying again.'
      return
    } finally {
      pending = false
    }
    // A successful write is followed by a view refresh, never another write.
    await load(page, monthly, picked, body.op === 'delete' ? 'Event deleted.' : 'Event saved.')
  }
</script>

<section class="agenda browser" aria-label="Calendar dates" aria-busy={pending} data-testid="calendar-browser">
  {#if !live}
    <p role="status">Calendar disconnected. Reopen the calendar to refresh.</p>
  {:else if notice}
    <p role="status">{notice}</p>
  {/if}
  {#if opened}
    <CalendarEditor {page} calendar={opened.calendar} event={opened.event} date={picked} {pending} {live}
      {save} back={() => opened = undefined} />
  {:else}
    <div class="tools">
      <button class="chip" type="button" onclick={exit} disabled={pending}>Week</button>
      <button class="chip" type="button" disabled={pending || !live}
        onclick={() => load(moveRange(page, -1, monthly), monthly)}>Previous</button>
      <h2>{rangeLabel(page, monthly)}</h2>
      <button class="chip" type="button" disabled={pending || !live}
        onclick={() => load(moveRange(page, 1, monthly), monthly)}>Next</button>
      <button class="chip" type="button" disabled={pending || !live}
        onclick={() => load(monthOf(today), true, today)}>Today</button>
      <button class="chip" type="button" disabled={pending || !live} aria-expanded={choosing}
        onclick={() => choosing ? choosing = false : choose()}>Date range</button>
      <button class="chip" type="button" disabled={pending || !live}
        onclick={() => load(page, monthly, picked)}>Refresh</button>
    </div>
    {#if choosing}
      <div class="tools">
        <label>From <input type="date" bind:value={first} /></label>
        <label>Through <input type="date" bind:value={last} /></label>
        <button class="chip primary" type="button" disabled={!range || !live}
          onclick={() => range && load(range, false)}>Show dates</button>
        <button class="chip" type="button" disabled={!first || !live}
          onclick={() => load(monthOf(first), true, first)}>Show month</button>
        {#if !range}<span role="status">Choose 1 to 42 days.</span>{/if}
      </div>
    {/if}
    {#if pending}
      <p role="status">Loading calendar…</p>
    {:else if !failed}
      <div class="tools" role="group" aria-label="Calendars to show">
        {#each page.calendars as calendar (calendar.source)}
          {@const off = hidden.includes(calendar.source)}
          <button type="button" class="chip" class:tint={!off && calendar.available} disabled={!calendar.available}
            aria-pressed={!off && calendar.available} onclick={() => hidden = off
              ? hidden.filter(name => name !== calendar.source) : [...hidden, calendar.source]}>
            {calendar.label}{!calendar.available ? ' unavailable' : off ? ' hidden' : ''}
          </button>
        {/each}
      </div>
      <div class="split">
        <div class="grid" role="group" aria-label="Days">
          {#each ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'] as name (name)}
            <span class="muted">{name}</span>
          {/each}
          {#each Array.from({ length: blank }, (_, index) => index) as index (index)}<span></span>{/each}
          {#each days as item (item.date)}
            <button type="button" class:tint={picked === item.date} aria-pressed={picked === item.date}
              aria-current={today === item.date ? 'date' : undefined} data-testid="calendar-day-{item.date}"
              aria-label="{dateLabel(item.date)}, {item.events.length} listed" onclick={() => picked = item.date}>
              {monthly ? Number(item.date.slice(-2)) : item.date.slice(5).replace('-', '/')}
              {#if item.events.length}<span class="count">{item.events.length}</span>{/if}
            </button>
          {/each}
        </div>
        <section class="card listed" aria-label="Selected date">
          <h2>{dateLabel(picked)}</h2>
          <div class="tools">
            {#each shown.filter(source => source.create) as calendar (calendar.source)}
              <button type="button" class="chip tint" disabled={!live} onclick={() => opened = { calendar }}>
                + Add to {calendar.label}
              </button>
            {/each}
          </div>
          {#each day?.events ?? [] as choice (choice.event)}
            <button type="button" class="agenda-event" onclick={() => opened = choice}>
              <span class="agenda-title">{choice.event.title || 'Untitled event'}</span>
              <span class="agenda-when">{when(choice.event)}</span>
              <span class="muted">{choice.calendar.label}{choice.event.recurring ? ' · Repeats' : ''}</span>
            </button>
          {:else}
            <p class="muted">{shown.length ? 'Nothing listed on the visible calendars.' : 'All available calendars are hidden.'}</p>
          {/each}
        </section>
      </div>
    {/if}
  {/if}
</section>

<style>
  .browser { overflow-y: auto; touch-action: pan-y; font: var(--detail); }
  .tools { display: flex; flex: none; flex-wrap: wrap; align-items: center; gap: 8px; }
  .chip, input { padding: 0 14px; min-height: 48px; font: var(--detail); }
  input { border: 1px solid var(--line); border-radius: var(--control); color: inherit; background: var(--surface); }
  h2 { font: var(--label); }
  .split { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: var(--gap); flex: 1; min-height: 350px; }
  .grid {
    display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); align-content: start;
    gap: 5px; text-align: center; overflow-y: auto;
  }
  .grid button {
    display: flex; align-items: center; justify-content: center; gap: 4px;
    min-width: 0; min-height: clamp(48px, 6vh, 70px); border-radius: var(--control);
  }
  .grid button:not(.tint) { background: var(--surface); }
  .grid button[aria-current] { box-shadow: inset 0 0 0 2px var(--primary); }
  .count {
    display: grid; place-items: center; min-width: 20px; height: 20px; font-size: 14px;
    border-radius: var(--pill); background: var(--primary); color: var(--on-primary);
  }
  .listed { overflow-y: auto; overflow-wrap: anywhere; }
  .listed .tools { margin: 10px 0; }
  .agenda-event { width: 100%; touch-action: pan-y; }
  @media (max-width: 1000px) {
    .split { display: flex; flex-direction: column; min-height: auto; }
    .grid, .listed { flex: none; }
  }
</style>
