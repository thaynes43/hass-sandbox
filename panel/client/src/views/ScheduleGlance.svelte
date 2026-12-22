<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import type { ScheduleRow } from '../core/school-view.ts'

  // Read-only rows inside the card's one button: text and local outlines, nothing to press.
  let { rows, partial = false }: { rows: readonly ScheduleRow[]; partial?: boolean } = $props()
</script>

<span class="rotation" data-testid="schedule-glance">
  {#each rows as row, at (row.date)}
    <span class="rotation-row" data-testid="schedule-row" data-date={row.date}>
      <span class="rotation-date">
        <span>{row.when}</span>
        {#if partial && at === 0}
          <span class="rotation-partial" data-testid="schedule-partial">Partial</span>
        {:else if row.when !== row.dateLabel}
          <span>{row.dateLabel}</span>
        {/if}
      </span>
      <span class="rotation-day"><span>Day</span><span>{row.day ?? '–'}</span></span>
      {#if row.icons.length}
        <span class="rotation-icons">
          {#each row.icons as icon, index (index)}
            <span><Icon name={icon} set="subject" /></span>
          {/each}
        </span>
      {:else}
        <span class="rotation-empty">{row.day ? 'No classes listed' : 'No school'}</span>
      {/if}
    </span>
  {/each}
</span>

<style>
  .rotation { flex: 1; min-height: 0; display: grid; grid-auto-rows: minmax(0, 1fr); gap: 5px; }
  .rotation-row { display: grid; grid-template-columns: 58px 34px minmax(0, 1fr); align-items: center; gap: 7px; padding: 0 7px; min-height: 0; border-radius: 9px; background: color-mix(in srgb, var(--primary) 5%, transparent); }
  .rotation-date { display: grid; gap: 2px; font-size: 12px; line-height: 1.1; white-space: nowrap; }
  .rotation-date > :last-child { color: var(--muted); }
  .rotation-date .rotation-partial { color: var(--primary); }
  .rotation-day { display: grid; place-items: center; padding: 3px 0; border-radius: 7px; line-height: 1; background: var(--selected); font-size: 19px; font-weight: 500; }
  .rotation-day > :first-child { font-size: 9px; margin-bottom: 2px; }
  .rotation-icons { display: grid; grid-auto-flow: column; grid-auto-columns: minmax(0, 1fr); align-items: center; gap: 3px; height: 100%; min-width: 0; }
  .rotation-icons > span { display: grid; place-items: center; min-width: 0; height: min(36px, 100%); border-radius: 6px; background: var(--surface); }
  .rotation-icons :global(svg) { width: min(30px, 100%); height: min(30px, 100%); }
  .rotation-empty { font-size: 14px; color: var(--muted); }
  @media (max-height: 850px) {
    .rotation { gap: 3px; }
    .rotation-row { grid-template-columns: 43px 27px minmax(0, 1fr); gap: 5px; padding: 0 4px; }
    .rotation-date { font-size: 10px; gap: 1px; }
    .rotation-day { font-size: 16px; padding: 2px 0; }
    .rotation-day > :first-child { font-size: 8px; margin-bottom: 1px; }
    .rotation-empty { font-size: 12px; }
  }
</style>
