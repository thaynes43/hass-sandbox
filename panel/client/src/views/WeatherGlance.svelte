<script lang="ts">
  import { describe, type Entry } from '../core/view-model.ts'
  import { type GlancePlan, weatherReading } from '../core/weather-view.ts'

  // Rendered inside a Home card's button, after its heading: text spans only.
  let { entries, now, plan }: { entries: readonly Entry[]; now: number; plan: GlancePlan } = $props()
</script>

{#if plan.primary}
  {@const reading = weatherReading(plan.primary, now)}
  {#if plan.hero}
    <span class="lead" data-sky={plan.primary.state} data-testid="entry-{reading.key}" data-tone={reading.tone}>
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
{#each plan.columns as column, index (index)}
  <span class="forecast" data-testid="forecast-days">
    {#each column as cell (cell.id)}
      {#if cell.day}
        <span class="reading day" data-testid="forecast-day-{cell.day.date}">
          <span>{cell.day.short}</span>
          <span class={plan.roomy || (!cell.day.high && !cell.day.low) ? 'muted ell' : 'sr'}>{cell.day.condition ?? ''}</span>
          <span class="rain muted">
            {#if cell.day.precipitation}
              <span class="sr">Precipitation </span>{cell.day.precipitation}
            {/if}
          </span>
          {#if cell.day.high || cell.day.low}
            <span class="muted"><span class="sr">Low </span>{cell.day.low ?? '–'}</span>
            <span class="range" data-from={cell.percentages?.[0]} data-to={cell.percentages?.[1]}></span>
            <span><span class="sr">High </span>{cell.day.high ?? '–'}</span>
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
{#if entries.length === 0}
  <span class="reading muted">Nothing reported</span>
{/if}
