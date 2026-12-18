<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import { type GlancePlan, weatherReading } from '../core/weather-view.ts'

  // Rendered inside a Home card's button, after its heading: text spans only.
  let { entries, now, plan }: { entries: readonly Entry[]; now: number; plan: GlancePlan } = $props()

</script>

{#if plan.primary}
  {@const reading = weatherReading(plan.primary, now)}
  {#if plan.hero}
    <span class="lead" data-testid="entry-{reading.key}" data-tone={reading.tone}>
      <span class="big ell">{reading.value}</span>
      <span class="ell">{reading.condition ?? reading.label}</span>
      {#if reading.detail}
        <span class="muted ell">{reading.detail}</span>
      {/if}
    </span>
  {:else}
    <span class="reading" data-testid="entry-{reading.key}" data-tone={reading.tone}>
      <span class="val ell">{reading.value}</span>
      <span class="grow ell">{reading.condition ?? reading.label}</span>
    </span>
  {/if}
{/if}
{#if plan.columns.length > 0}
  <span class="cols" data-testid="forecast-days">
    {#each plan.columns as column, index (index)}
      <span class="col">
        {#each column as cell (cell.id)}
          {#if cell.day}
            <span class="reading day" data-testid="forecast-day-{cell.day.date}">
              <span class="name">{cell.day.short}</span>
              {#if plan.roomy || (!cell.day.high && !cell.day.low)}
                <span class="cond muted grow ell">{cell.day.condition ?? ''}</span>
              {:else}
                <span class="grow"></span>
              {/if}
              {#if cell.day.precipitation && (plan.roomy || cell.day.wet || (!cell.day.high && !cell.day.low))}
                <span class="rain muted"><span class="sr">Precipitation </span>{cell.day.precipitation}</span>
              {/if}
              {#if cell.day.high || cell.day.low}
                <span class="temp"><span class="sr">High </span>{cell.day.high ?? '–'}</span>
                <span class="temp muted"><span class="sr">Low </span>{cell.day.low ?? '–'}</span>
              {/if}
            </span>
          {:else}
            {@const other = describe(cell.entry, now)}
            <span class="reading" data-testid="entry-{cell.entry.key}" data-tone={other.tone}>
              <span class="grow ell">{other.title}</span>
              <span class="val ell">{other.glance ?? other.value}</span>
            </span>
          {/if}
        {/each}
      </span>
    {/each}
  </span>
{/if}
{#if entries.length === 0}
  <span class="reading muted">Nothing reported</span>
{/if}

<style>
  /* The leading weather card uses the first three days in a horizontal strip. */
  .cols {
    display: flex;
    flex: none;
    align-items: flex-start;
    gap: 24px;
  }

  .col {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }

  .day {
    gap: 6px;
  }

  .name {
    flex: none;
    min-width: 3em;
  }

  .cond,
  .rain {
    font-size: 0.83em;
    line-height: 1.15;
  }

  .rain {
    flex: none;
  }

  /* Highs and lows line up down the card. */
  .temp {
    flex: none;
    min-width: 2.1em;
    font-size: 0.93em;
    font-weight: 600;
    text-align: right;
  }

  :global(.group.hero) .cols {
    gap: 0;
    margin-top: auto;
  }

  :global(.group.hero) .col {
    flex-direction: row;
    gap: 0;
  }

  :global(.group.hero) .col > .reading:not(.day) {
    min-width: 0;
    flex: 1;
    flex-direction: column;
    align-items: start;
    gap: 0;
    height: auto;
    font-size: 0.82em;
  }
  :global(.group.hero) .col > .reading:not(.day) > span { max-width: 100%; flex: none; }
  :global(.group.hero) .day {
    flex: 1;
    display: grid;
    grid-template-columns: auto auto;
    justify-content: start;
    gap: 2px 9px;
    min-width: 0;
    height: auto;
    font-size: 0.86em;
  }

  :global(.group.hero) .day .name {
    min-width: 0;
    grid-column: 1;
    grid-row: 1;
  }

  :global(.group.hero) .day .rain {
    grid-column: 2;
    grid-row: 1;
  }

  :global(.group.hero) .day .cond {
    grid-column: 1 / -1;
    min-width: 0;
  }

  :global(.group.hero) .day .temp {
    grid-row: 2;
    font-size: 1.04em;
    line-height: 1.25;
    min-width: 0;
    text-align: left;
  }

  :global(.group.hero) .day :global(.grow:not(.cond)) {
    display: none;
  }

  :global(.group.hero) .day .cond {
    font-size: 0.95em;
    line-height: 1.15;
  }

  /* Read aloud with the card, not drawn. */
  .sr {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
</style>
