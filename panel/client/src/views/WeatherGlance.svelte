<script lang="ts">
  import { describe } from '../core/view-model.ts'
  import { type GlancePlan, weatherReading } from '../core/weather-view.ts'
  import Icon from '../shell/Icon.svelte'

  // The whole forecast belongs to the existing Home button, including its icons.
  let { now, plan }: { now: number; plan: GlancePlan } = $props()
</script>

{#if plan.primary}
  {@const reading = weatherReading(plan.primary, now)}
  {#if plan.hero}
    <span class="lead" data-testid="entry-{reading.key}" data-tone={reading.tone}>
      <span class="big ell">{reading.value}</span>
      <span class="ell">{reading.condition ?? ''}</span>
      {#if plan.primary.old || reading.detail}
        <span class="muted ell" class:old={plan.primary.old}>{plan.primary.old || reading.detail}</span>
      {/if}
    </span>
  {:else}
    <span class="reading" data-testid="entry-{reading.key}" data-tone={reading.tone}>
      <span class="val ell">{reading.value}</span>
      <span class="grow ell">{reading.condition ?? reading.label}</span>
    </span>
  {/if}
{/if}
{#if plan.cells.length}
  <span class="forecast" data-testid="forecast-days" data-min={plan.min} data-max={plan.max}>
    {#each plan.cells as cell (cell.id)}
      {#if cell.day}
        <span class="reading day" data-testid="forecast-day-{cell.day.date}">
          <span>{cell.day.short}</span>
          <span class="sky">
            {#if cell.day.icon}<Icon name={cell.day.icon} />{/if}
            <span class="{cell.day.icon ? 'sr' : 'ell'}">{cell.day.condition ?? ''}</span>
          </span>
          <span class="rain">
            {#if cell.day.precipitation}
              <span class="sr">Precipitation </span>{cell.day.precipitation}
            {/if}
          </span>
          {#if cell.day.high || cell.day.low}
            <span class="muted"><span class="sr">Low </span>{cell.day.low ?? '–'}</span>
            <span class="range" data-from={cell.day.range?.[0]} data-to={cell.day.range?.[1]} data-at={cell.day.at}></span>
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
{/if}
