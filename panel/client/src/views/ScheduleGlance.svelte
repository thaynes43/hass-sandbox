<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import type { ScheduleRow } from '../core/school-view.ts'

  // Read-only rows inside the card's one button: text and local outlines, nothing to press.
  let { rows, partial, off }: { rows: readonly ScheduleRow[]; partial?: boolean; off?: boolean } = $props()
</script>

<span class="rotation" data-testid="schedule-glance">
  {#each rows as row, at (row.date)}
    <span class="rotation-row" data-testid="schedule-row" data-date={row.date}>
      <span class="rotation-date">
        <span>{row.when}</span>
        {#if partial && at === 0}
          <span class="rotation-partial" data-testid="schedule-partial">Partial</span>
        {:else}
          <span>{row.dateLabel}</span>
        {/if}
      </span>
      {#if row.day || row.icons.length}
        <span class="rotation-day"><span>Day</span><span>{row.day ?? '–'}</span></span>
        <span class="rotation-icons">
          {#each row.icons as icon, index (index)}
            <span><Icon name={icon} set="subject" /></span>
          {:else}
            <span class="rotation-empty">{row.note || 'No classes listed'}</span>
          {/each}
          {#if row.note && row.icons.length}
            <span class="rotation-note" data-testid="schedule-note"><Icon name="clock-alert" /><span>{row.note}</span></span>
          {/if}
        </span>
      {:else}
        <span class="rotation-empty rotation-off">{row.note || 'No school'}</span>
      {/if}
    </span>
  {/each}
  {#if off && rows.length < 2}
    <span class="rotation-row rotation-empty">The next school day is not listed yet</span>
  {/if}
</span>

<style>
  .rotation { flex: 1; min-height: 0; display: grid; grid-auto-rows: minmax(0, 1fr); gap: 6px; }
  .rotation-row { display: grid; grid-template-columns: 68px 34px minmax(0, 1fr); align-items: center; gap: 8px; padding: 0 8px; min-height: 0; border-radius: 9px; background: color-mix(in srgb, var(--primary) 5%, transparent); }
  .rotation-date { display: grid; gap: 2px; font-size: 13px; line-height: 1.1; white-space: nowrap; }
  .rotation-date > :last-child { color: var(--muted); }
  .rotation-date .rotation-partial { color: var(--primary); }
  .rotation-day { display: grid; place-items: center; padding: 3px 0; border-radius: 7px; line-height: 1; background: var(--selected); font-size: 19px; font-weight: 500; }
  .rotation-day > :first-child { font-size: 9px; margin-bottom: 2px; }
  .rotation-icons { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); align-items: center; gap: 3px; height: 100%; min-width: 0; }
  .rotation-icons > span { display: grid; place-items: center; min-width: 0; height: min(36px, 100%); border-radius: 6px; background: var(--surface); }
  .rotation-icons :global(svg) { width: min(30px, 100%); height: min(30px, 100%); }
  /* An early release or a delay stands out from the classes. The words are for assistive technology and the detail. */
  .rotation-icons > .rotation-note { background: var(--attention); color: var(--on-attention); }
  .rotation-note > span { position: absolute; clip-path: inset(50%); }
  .rotation-empty { font-size: 14px; color: var(--muted); }
  .rotation-row.rotation-empty { display: flex; }
  .rotation-icons > .rotation-empty { justify-content: start; background: none; }
  .rotation-off { grid-column: 2 / -1; color: var(--ink); font-size: 16px; }
  @media (max-height: 850px) {
    .rotation { gap: 3px; }
    .rotation-row { grid-template-columns: 52px 27px minmax(0, 1fr); gap: 5px; padding: 0 5px; }
    .rotation-date { font-size: 11px; gap: 1px; }
    .rotation-day { font-size: 16px; padding: 2px 0; }
    .rotation-day > :first-child { font-size: 8px; margin-bottom: 1px; }
    .rotation-empty { font-size: 12px; }
    .rotation-off { font-size: 13px; }
  }
</style>
