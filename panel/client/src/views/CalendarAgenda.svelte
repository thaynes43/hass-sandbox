<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import CalendarBrowser from './CalendarBrowser.svelte'
  import CalendarEvent from './CalendarEvent.svelte'
  import Icon from '../shell/Icon.svelte'
  import { calendarEpoch, calendarRequest, link } from '../core/card-actions.ts'
  import { firstRead, type Waiting } from '../core/first-read.ts'
  import { detail } from '../shell/runtime.ts'
  import { calendarSession } from '../core/calendar-session.ts'
  import { isEmptySource } from '../core/agenda.ts'
  import { weekAgenda, type AgendaItem } from '../core/agenda-week.ts'
  import { weekWeather } from '../core/agenda-weather.ts'
  import { attributeRows } from '../core/attribute-rows.ts'
  import { sheetReading } from '../core/sheet-words.ts'
  import type { Entry } from '../core/view-model.ts'

  // The live week is also the fallback if the on-demand month cannot be read.
  let { entries, now, weather }: { entries: readonly Entry[]; now: number; weather?: readonly Entry[] } = $props()

  const session = calendarSession(calendarEpoch, calendarRequest)
  onMount(() => session.close)
  // The day of the row that was tapped on Home.
  let day = $state.raw((detail.get()?.from as globalThis.Element | undefined)?.closest?.<globalThis.HTMLElement>('[data-day]')?.dataset.day ?? '')
  let week = $state(false)
  let failed = $state.raw<Waiting>('')
  const live = $derived(!!$link && Number.isFinite(now) && session.live())

  $effect(() => {
    if (!live) session.lost()
  })

  /** The month reads its dates as it opens. When that fails, the week says so and goes on asking. */
  function showWeek(failure: Waiting = ''): void {
    failed = failure
    if (!failure) day = ''
    week = true
  }
  $effect(() => {
    if (!live || failed !== 'lost') return
    return untrack(() => firstRead(async () => {
      await session.request({ op: 'read' })
      failed = ''
      // Someone who has begun to read the week stays there.
      if (!picked && !opened) week = false
    }, waiting => { if (waiting === 'no') failed = waiting }, true)).close
  })

  const plan = $derived(weekAgenda(entries, now))
  const forecast = $derived(weekWeather(weather ?? [], now))
  const rest = $derived([...plan.empty, ...plan.others])

  // The day chosen, or null for the whole week. A day that leaves the week at midnight returns to the week.
  let picked: string | null = $state.raw(null)
  const at = $derived(plan.days.findIndex((day) => day.iso === picked))
  const shown = $derived(at < 0 ? plan.days : [plan.days[at]])

  // The event on view, with the row that opened it and how far the list was scrolled.
  let opened: { key: string; row: string; top: number } | null = $state.raw(null)
  let list: { scrollTop: number } | null | undefined = $state.raw()

  function pick(day: string | null): void {
    picked = day
    if (list) list.scrollTop = 0
  }

  function open(item: AgendaItem): void {
    opened = { key: item.entry.key, row: hook(item), top: list?.scrollTop ?? 0 }
  }

  /** Back to the same day, the same place in the list and the same row, when it is still listed. */
  function back(): void {
    const from = opened
    opened = null
    void tick().then(() => {
      if (list && from) list.scrollTop = from.top
      const row = document.querySelector<globalThis.HTMLElement>(`[data-testid="${from?.row}"]`)
      ;(row ?? document.getElementById('detail-back'))?.focus({ preventScroll: true })
    })
  }

  function hook(item: AgendaItem): string {
    return `${item.first ? 'detail' : 'agenda-repeat'}-${item.entry.key}`
  }
</script>

{#snippet event(item: AgendaItem)}
  <button type="button" class="agenda-event" data-testid={hook(item)} data-tone={item.tone} data-state={item.state || undefined} onclick={() => open(item)}>
    <span class="agenda-when">
      {item.when}
      {#if item.state === 'now'}
        <span class="agenda-flag">Now</span>
      {:else if item.state === 'ended'}
        <span class="agenda-flag quiet">Ended</span>
      {/if}
    </span>
    <span class="agenda-title">{item.title}</span>
    {#if item.source || item.span || item.recurring}
      <span class="agenda-sub muted">{[item.source, item.span, item.recurring && 'Repeats'].filter(Boolean).join(' · ')}</span>
    {/if}
  </button>
{/snippet}

{#if !week}
  <CalendarBrowser {session} {now} start={day} {forecast} exit={showWeek} />
{:else if opened}
  <CalendarEvent entry={entries.find((entry) => entry.key === opened?.key)} {now} {back} />
{:else}
<div class="agenda" data-testid="agenda" data-events={plan.events}>
  <p class="agenda-status" data-testid="agenda-status">
    <span class="agenda-range">{plan.range}</span>
    <span class="muted">{plan.summary}</span>
    {#if plan.caution}
      <span class="agenda-caution" data-testid="agenda-caution">{plan.caution}</span>
    {/if}
    {#if failed}
      <span role="status" class="muted">Month unavailable. Showing this week.</span>
    {/if}
  </p>
  <div class="agenda-nav" role="group" aria-label="Choose a day">
    <!-- Off and never away: a finger on its way to a day must not meet another one. -->
    <button type="button" class="chip primary" data-testid="agenda-month" disabled={!live || failed === 'no'} onclick={() => week = false}>Month</button>
    <button type="button" class="chip" aria-label="Previous day" data-testid="agenda-prev" disabled={at < 1} onclick={() => pick(plan.days[at - 1].iso)}><Icon name="back" /></button>
    <button type="button" class="chip" class:tint={at < 0} aria-pressed={at < 0} data-testid="agenda-week" onclick={() => pick(null)}>Week</button>
    {#each plan.days as day, index (day.iso)}
      <button type="button" class="chip" class:tint={at === index} aria-pressed={at === index} aria-label="{day.name}, {day.date}" data-testid="agenda-pick-{day.iso}" onclick={() => pick(day.iso)}>
        {day.today ? 'Today' : day.date.replace(/, .* /, ' ')}
      </button>
    {/each}
    <button type="button" class="chip" aria-label="Next day" data-testid="agenda-next" disabled={at === plan.days.length - 1} onclick={() => pick(plan.days[at + 1].iso)}><Icon name="next" /></button>
  </div>
  <div class="agenda-days" class:one={at >= 0} bind:this={list}>
    {#each shown as day (day.day)}
      <section class="card agenda-day" class:today={day.today} data-testid="agenda-day-{day.iso}" data-count={day.items.length}>
        <header class="agenda-dayhead">
          <h2>{day.name}</h2>
          <span class="muted">{day.date}</span>
          {#each forecast.get(day.iso) as line, i (i)}
            <span class="agenda-weather muted" data-testid="agenda-weather">{line}</span>
          {/each}
        </header>
        {#each day.items as item (item.entry.key)}
          {@render event(item)}
        {:else}
          <p class="agenda-none muted">Nothing reported</p>
        {/each}
      </section>
    {/each}
    {#if at < 0 && plan.later.length > 0}
      <section class="card agenda-day" data-testid="agenda-later" data-count={plan.later.length}>
        <header class="agenda-dayhead">
          <h2>Later</h2>
          <span class="muted">After {plan.days[plan.days.length - 1].date}</span>
        </header>
        {#each plan.later as item (item.entry.key)}
          {@render event(item)}
        {/each}
      </section>
    {/if}
    {#if rest.length > 0}
      <section class="card agenda-day" data-testid="agenda-sources" data-count={rest.length}>
        <header class="agenda-dayhead">
          <h2>Calendars</h2>
          <span class="muted">Without an event to list</span>
        </header>
        {#each rest as entry (entry.key)}
          {@const reading = sheetReading(entry, now)}
          <div class="agenda-event" data-testid="detail-{entry.key}" data-tone={reading.tone}>
            <span class="agenda-title">{entry.label}</span>
            <span class="agenda-sub" class:muted={reading.tone !== 'na'}>
              {isEmptySource(entry) ? 'No events reported' : reading.value}
            </span>
            {#if reading.title !== entry.label}
              <span class="agenda-sub">{reading.title}</span>
            {/if}
            {#if reading.detail}
              <span class="agenda-sub muted">{reading.detail}</span>
            {/if}
            <dl class="facts agenda-facts">
              {#each attributeRows(entry, now) as [name, value] (name)}
                <dt class="muted">{name}</dt>
                <dd>{value}</dd>
              {/each}
            </dl>
          </div>
        {/each}
      </section>
    {/if}
  </div>
</div>
{/if}

<style>
  /* Shared with CalendarBrowser and CalendarEvent, which only this view mounts. */
  :global {
    /* Calendar detail: seven local days, then later events and calendars with nothing to list. */
    .agenda {
      display: flex;
      flex: 1;
      flex-direction: column;
      gap: 12px;
      min-height: 0;
    }

    .agenda-status {
      display: flex;
      flex: none;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 4px 24px;
      /* Room for all it can say, which is two lines where it is narrow. The keys below never move. */
      min-height: clamp(34px, (1740px - 100vw) * 9, 66px);
      font: var(--body);
    }

    .agenda-range {
      font: var(--title);
      letter-spacing: -0.01em;
    }

    .agenda-caution {
      padding: 4px 16px;
      background: var(--attention);
      border-radius: var(--pill);
      color: var(--on-attention);
      font: var(--label);
    }

    .agenda-day {
      display: flex;
      flex-direction: column;
      padding: 16px 20px 8px;
      overflow-wrap: anywhere;
    }

    .agenda-day.today {
      background: var(--selected);
      color: var(--on-selected);
      box-shadow: inset 0 0 0 2px var(--primary);
    }

    .agenda-dayhead {
      display: flex;
      align-items: baseline;
      justify-content: space-between;
      gap: 12px;
      padding-bottom: 8px;
      border-bottom: 2px solid var(--line);
      font: var(--detail);
    }

    .agenda-event,
    .agenda-none {
      display: flex;
      flex-direction: column;
      justify-content: center;
      gap: 2px;
      min-height: var(--tap);
      padding: 8px 0;
    }

    .agenda-event + .agenda-event {
      border-top: 1px solid var(--line);
    }

    .agenda-none {
      font: var(--detail);
      font-style: italic;
    }

    .agenda-when {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 4px 12px;
      color: var(--primary);
      font: var(--label);
    }

    .agenda-title {
      font: var(--body);
      font-weight: 500;
    }

    .agenda-sub {
      font: var(--detail);
    }

    .agenda-flag {
      padding: 2px 12px;
      background: var(--primary);
      border-radius: var(--pill);
      color: var(--on-primary);
      font: var(--detail);
      font-weight: 500;
    }

    .agenda-flag.quiet {
      background: var(--high);
      color: var(--muted);
    }

    .agenda-event[data-state='ended'] > .agenda-when,
    .agenda-event[data-state='ended'] > .agenda-title {
      color: var(--muted);
    }

    .agenda-event[data-tone='na'] > .agenda-sub {
      font-style: italic;
    }

    .agenda-day.today .muted,
    .agenda-day.today .agenda-when {
      color: inherit;
    }

    .agenda-day.today .agenda-dayhead,
    .agenda-day.today .agenda-event + .agenda-event {
      border-color: currentColor;
    }

    .agenda-facts {
      margin-top: 4px;
      font: var(--detail);
    }

    .agenda-facts:empty {
      display: none;
    }
  }

  .agenda-nav {
    display: flex;
    flex: none;
    flex-wrap: wrap;
    gap: 8px;
  }

  .agenda-nav > :disabled { opacity: 0.4; }

  /* A row is as tall as its longest day. Without this the shared grid squeezes them until the days overlap. */
  .agenda-days { grid-auto-rows: max-content; }

  .agenda-days.one { grid-template-columns: minmax(0, 1fr); }

  button.agenda-event { width: 100%; }

  /* A reported forecast takes its own line under the day and its date. A heading without one is laid out as before. */
  .agenda-dayhead:has(.agenda-weather) {
    flex-wrap: wrap;
    row-gap: 2px;
  }

  .agenda-weather {
    flex-basis: 100%;
  }
</style>
