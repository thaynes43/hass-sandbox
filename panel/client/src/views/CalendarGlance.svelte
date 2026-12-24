<script lang="ts">
  import { calendarColor } from '../core/calendar-color.ts'
  import type { HomeAgenda } from '../core/agenda.ts'

  // Read-only rows inside the card's one button.
  let { agenda, visible, fitted }: { agenda: HomeAgenda; visible: number; fitted: (rows: number) => void } = $props()

  let list = $state.raw<globalThis.HTMLSpanElement>()
  const shape = $derived(agenda.days.map((day) => day.rows.length).join())

  // Large rows when they all fit, then smaller ones, then chores on one line, and
  // every title on one line only when fewer than four rows would show. Only whole
  // rows show. Measured again after a font change, a swap or a new title.
  $effect(() => {
    const box = list
    if (!box || !shape) return
    const rows = [...box.querySelectorAll('.cal-row')]
    const observer = new globalThis.ResizeObserver(() => {
      const bottom = box.getBoundingClientRect().bottom + 0.5
      const fits = (row: globalThis.Element) => row.getBoundingClientRect().bottom <= bottom
      let count = 0
      for (const fit of ['large', 'wrap', 'chores', 'line']) {
        box.dataset.fit = fit
        count = rows.filter(fits).length
        if (count === rows.length || (fit === 'chores' && count > 3)) break
      }
      fitted(count)
    })
    observer.observe(box)
    for (const row of rows) observer.observe(row)
    return () => observer.disconnect()
  })
</script>

<span class="cal-preview" bind:this={list} data-testid="calendar-preview">
  {#each agenda.days as day, index (index)}
    <span class="cal-day" data-day={day.iso} aria-hidden={day.rows[0].at >= visible}>
      <span class="cal-date" class:today={day.today}>{day.name}<span>{day.number}</span></span>
      {#each day.rows as row, index (index)}
        <span class="cal-row" data-testid="entry-{row.entry.key}" data-tone={row.tone}
          data-calendar-color={calendarColor(row.entry.label)} aria-hidden={row.at >= visible}>
          <span>{row.title}</span>
          <span class="cal-time"><span>{row.when}</span><span>{row.short}</span></span>
        </span>
      {/each}
    </span>
  {:else}
    {#if !agenda.down}<span class="muted">Nothing on the calendar this week</span>{/if}
  {/each}
  {#if agenda.down}<span class="muted">Cannot reach {agenda.down}</span>{/if}
</span>

<style>
  .cal-preview {
    display: flex; flex: 1; flex-direction: column; gap: 8px; min-height: 0; overflow: clip;
    container-type: inline-size;
  }
  .cal-day { display: grid; flex: none; grid-template-columns: 2.7em minmax(0, 1fr); column-gap: 12px; }
  .cal-day + .cal-day { padding-top: 8px; border-top: 1px solid var(--line); }
  .cal-date { grid-row: 1 / span 64; color: var(--muted); font-size: max(12px, 0.8em); line-height: 1.2; text-align: center; }
  .cal-date > span { display: block; margin-top: 2px; border-radius: var(--inner); color: var(--ink); font-size: 1.8em; font-weight: 600; }
  .today > span { background: var(--primary); color: var(--on-primary); }
  .cal-row {
    display: grid; grid-column: 2; grid-template-columns: minmax(0, 1fr) auto; align-items: baseline; gap: 12px;
    padding: 0.35em 0.6em; border-left: 4px solid var(--calendar-color); border-radius: 3px var(--inner) var(--inner) 3px;
    background: color-mix(in srgb, var(--calendar-color) 11%, transparent);
    font-size: max(13px, 0.94em); font-weight: 500; line-height: 1.2; overflow-wrap: anywhere;
  }
  .cal-row + .cal-row { margin-top: 4px; }
  .cal-row[data-tone='on'] { background: color-mix(in srgb, var(--calendar-color) 24%, transparent); }
  .cal-time { color: var(--muted); font-size: max(12px, 0.86em); font-weight: 400; white-space: nowrap; }
  /* Mostly ink, so the time of what is on now holds on any card, also on a shine or a colored place. */
  .cal-row[data-tone='on'] > .cal-time { color: color-mix(in srgb, var(--calendar-color) 30%, var(--ink)); font-weight: 600; }
  .cal-time > :last-child { display: none; }
  [aria-hidden='true'] { visibility: hidden; }

  :global([data-fit='large']) .cal-row { padding-block: 0.62em; font-size: 1.04em; }
  :global([data-fit='chores']) .cal-row[data-calendar-color='6'] > :first-child,
  :global([data-fit='line']) .cal-row > :first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  @container (max-width: 340px) {
    .cal-row { padding-block: 3px; }
    .cal-time > :first-child { display: none; }
    .cal-time > :last-child { display: inline; }
  }
</style>
