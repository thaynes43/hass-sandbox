<script lang="ts">
  import { lunchMonth, lunchWeek, STATUS_LABEL, type LunchCell } from '../core/school-view.ts'
  import type { LunchDay, LunchMenus } from '../core/view-model.ts'

  // Read-only: every date shown is already in the entry. Browsing sends nothing.
  let { menus, key, label, now }: { menus: LunchMenus; key: string; label: string; now: number } = $props()

  // Local choices survive refreshes and go away with the sheet.
  let tab = $state.raw('')
  let pickedMonth = $state.raw<string>()
  let pickedDate = $state.raw<string>()

  const school = $derived(menus.schools.find((item) => item.title === tab))
  const week = $derived(lunchWeek(menus, now))
  const month = $derived(school && lunchMonth(menus, school, now, pickedMonth, pickedDate))
  const stale = $derived(menus.schools.filter((item) => item.status === 'stale').map((item) => item.title))
  const missing = $derived(menus.schools.filter((item) => item.status === 'unavailable').map((item) => item.title))

  function open(title: string) {
    tab = title
    pickedMonth = pickedDate = undefined
  }

  function browse(to: string | undefined) {
    if (!to) return
    pickedMonth = to
    pickedDate = undefined
  }

  function when(cell: LunchCell): string {
    return cell.today ? 'today' : cell.target ? 'target' : ''
  }
</script>

{#snippet menu(day: LunchDay | undefined, status: string)}
  {#if day?.unreadable}
    <p class="lunch-blank">Menu could not be read.</p>
  {:else if day}
    {#if day.notice}<p class="lunch-note">{day.notice}</p>{/if}
    {#each day.options ?? [] as option, index (index)}
      <p class="lunch-option"><span class="lunch-number">{index + 1}.</span> {option}</p>
    {/each}
    {#if day.includes}<p class="lunch-includes">Includes: {day.includes.join(' & ')}</p>{/if}
  {:else}
    <p class="lunch-blank">{status === 'unavailable' ? 'Menu unavailable' : 'No menu listed'}</p>
  {/if}
{/snippet}

{#if stale.length > 0}
  <p class="banner school-notice" data-status="stale" data-testid="lunch-notice-{key}-stale">
    Stale: menus for {stale.join(' and ')} may be out of date.
  </p>
{/if}
{#if missing.length > 0}
  <p class="banner school-notice" data-status="partial" data-testid="lunch-notice-{key}-unavailable">
    No menus are available for {missing.join(' and ')}.
  </p>
{/if}

<div class="lunch-tabs" role="group" aria-label="Views for {label}" data-testid="lunch-tabs-{key}">
  <button type="button" class="chip" class:tint={!school} aria-pressed={!school} onclick={() => open('')}>This Week</button>
  {#each menus.schools as item (item.title)}
    <button type="button" class="chip" class:tint={school === item} aria-pressed={school === item}
      onclick={() => open(item.title)}>{item.title}</button>
  {/each}
</div>

{#if !school}
  <div class="lunch-week" role="table" aria-label="{label}, Monday to Friday" data-testid="lunch-week-{key}" data-target={menus.target}>
    <div class="lunch-line lunch-head" role="row">
      <span role="columnheader"><span class="lunch-hidden">School</span></span>
      {#each week.days as day (day.date)}
        <span role="columnheader" data-when={when(day)} data-target={day.target || undefined}>{day.weekday} {day.monthDay}</span>
      {/each}
    </div>
    {#each week.schools as row (row.title)}
      <div class="lunch-line" role="row" data-status={row.status}>
        <div role="rowheader">
          {row.title}
          {#if row.status === 'stale'}<span class="school-flag" data-status="stale">{STATUS_LABEL.stale}</span>{/if}
        </div>
        {#each row.cells as cell (cell.date)}
          <div role="cell" data-date={cell.date} data-label="{cell.weekday} {cell.monthDay}" data-target={cell.target || undefined}>
            {@render menu(cell.day, row.status)}
          </div>
        {/each}
      </div>
    {/each}
  </div>
{:else if month}
  <div class="lunch-months">
    <button type="button" class="chip" data-testid="lunch-previous-{key}" aria-label="Previous month"
      disabled={!month.previous} onclick={() => browse(month.previous)}>‹</button>
    <p class="school-heading" aria-live="polite" data-testid="lunch-month-{key}" data-month={month.month}>{month.label}</p>
    <button type="button" class="chip" data-testid="lunch-next-{key}" aria-label="Next month"
      disabled={!month.next} onclick={() => browse(month.next)}>›</button>
  </div>
  <div class="lunch-month" class:weekend={month.weekdays.length === 7} role="group" aria-label="{month.label} for {school.title}">
    {#each month.weekdays as name (name)}
      <span class="lunch-weekday" aria-hidden="true">{name}</span>
    {/each}
    {#each month.weeks as row, at (at)}
      {#each row.cells as cell, column (column)}
        {#if cell}
          <button type="button" class="lunch-date" data-testid="school-day-{key}-{cell.date}" data-when={when(cell)}
            data-week={row.current ? 'current' : undefined} aria-pressed={cell.date === month.shown.date}
            aria-current={cell.today ? 'date' : undefined} onclick={() => (pickedDate = cell.date)}>
            <span class="lunch-hidden">{cell.heading}</span>
            <span class="lunch-day" aria-hidden="true">{cell.number}</span>
            {#if cell.day}
              <span class="lunch-brief">{cell.day.unreadable ? 'Could not be read' :
                [cell.day.notice, ...(cell.day.options ?? []).map((option, index) => `${index + 1}. ${option}`)].filter(Boolean).join('\n')}</span>
            {/if}
          </button>
        {:else}
          <span></span>
        {/if}
      {/each}
    {/each}
  </div>
  <section class="school-day" data-testid="school-rows-{key}" data-date={month.shown.date}
    data-when={month.shown.today ? 'today' : ''} aria-label={month.shown.heading}>
    <p class="school-heading">{month.shown.heading}</p>
    <div class="school-row" data-status={school.status}>
      <p class="school-title">
        <span>{school.title}</span>
        {#if school.status === 'stale'}<span class="school-flag" data-status="stale">{STATUS_LABEL.stale}</span>{/if}
      </p>
      <div class="school-text">{@render menu(month.shown.day, school.status)}</div>
    </div>
  </section>
{:else}
  <p class="school-none">No dated menus reported for {school.title}.</p>
{/if}

<style>
  .lunch-tabs, .lunch-months { display: flex; flex-wrap: wrap; align-items: center; gap: var(--gap); }
  .lunch-tabs .chip { min-width: 0; max-width: 100%; white-space: normal; overflow-wrap: anywhere; }
  .lunch-tabs .chip:not(.tint), .lunch-months .chip { background: var(--high); }
  .lunch-months .chip:disabled { opacity: 0.4; }
  .lunch-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .lunch-week { border: 1px solid var(--line); border-radius: var(--control); overflow: hidden; }
  .lunch-line { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); }
  .lunch-line + .lunch-line { border-top: 1px solid var(--line); }
  .lunch-line > * { padding: 12px; overflow-wrap: anywhere; }
  .lunch-head, .lunch-line > [role='rowheader'] { font: var(--label); }
  .lunch-week [data-target] { background: var(--selected); color: var(--on-selected); }
  .lunch-option, .lunch-note, .lunch-includes, .lunch-blank { margin: 0 0 8px; }
  .lunch-number, .lunch-note { font-weight: 700; }
  .lunch-blank { font-style: italic; }
  .lunch-month { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 8px; }
  .lunch-month.weekend { grid-template-columns: repeat(7, minmax(0, 1fr)); }
  .lunch-weekday { font: var(--label); }
  .lunch-date {
    display: flex; flex-direction: column; gap: 4px; min-height: 96px; padding: 8px 12px; text-align: start;
    border: 3px solid transparent; border-radius: var(--control); background: var(--high); color: var(--ink);
  }
  .lunch-date[data-week='current'] { border-color: var(--line); }
  .lunch-date[data-when='today'] { border-color: var(--primary); }
  .lunch-date[aria-pressed='true'] { background: var(--selected); color: var(--on-selected); }
  .lunch-day { font: var(--label); }
  .lunch-brief {
    display: -webkit-box; overflow: hidden; white-space: pre-line; overflow-wrap: anywhere;
    -webkit-box-orient: vertical; -webkit-line-clamp: 4; line-clamp: 4;
  }
  @media (max-width: 700px) {
    .lunch-head { display: none; }
    .lunch-line { grid-template-columns: minmax(0, 1fr); }
    .lunch-line > [role='cell']::before { content: attr(data-label); font: var(--label); }
    .lunch-date { min-height: 56px; padding: 4px 8px; }
    .lunch-brief { display: none; }
    .school-row { grid-template-columns: minmax(0, 1fr); }
  }
</style>
