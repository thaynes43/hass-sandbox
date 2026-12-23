<script lang="ts">
  import Icon from '../shell/Icon.svelte'
  import { forecastSections } from '../core/forecast-words.ts'
  import { type Entry } from '../core/view-model.ts'
  import { weatherMore } from '../core/weather-more.ts'
  import { weatherIcon, weatherReading } from '../core/weather-view.ts'
  import History from './History.svelte'

  // Rendered inside the detail sheet, under its Back heading, in place of the sheets.
  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  const forecasts = $derived(forecastSections(entries, now))
</script>

<div class="weather" data-testid="weather-detail">
  {#each entries as entry (entry.key)}
    {@const reading = weatherReading(entry, now)}
    {@const icon = entry.kind === 'weather' && weatherIcon(entry.state, entry.night)}
    {@const { hours, air, source } = weatherMore(entry, now)}
    <p class="card now" data-testid="detail-{entry.key}" data-tone={reading.tone}>
      {#if icon}<Icon name={icon} />{/if}
      <span class="temp">{reading.value}</span>
      <span class="said">
        <span>{reading.condition ?? (entry.kind === 'weather' ? '' : entry.label)}</span>
        <span class="muted">{reading.detail}{reading.detail && air && ' · '}{air}</span>
        {#if entry.old}<span class="old">{entry.old}</span>{/if}
      </span>
      {#if source}<span class="muted by">{source}</span>{/if}
    </p>
    {#if hours.length}
      <div class="card hours" role="list" aria-label="Next hours" data-testid="weather-hours">
        {#each hours as hour (hour.at)}
          {@const sky = weatherIcon(hour.condition)}
          <p role="listitem">
            <span class="muted">{hour.at > now ? hour.hour : 'Now'}</span>
            <span class="sky">{#if sky}<Icon name={sky} />{/if}</span>
            <span class="hot">{Math.round(hour.temperature) + 0}°</span>
            <span class="rain">{hour.precipitation ?? ''}</span>
          </p>
        {/each}
      </div>
    {/if}
  {/each}
  {#each forecasts as { key, label, days } (key)}
    {@const bounds = days.flatMap((day) => day.range ?? [])}
    <div class="card forecast" role="list" aria-label="Daily forecast for {label}" data-testid="weather-forecast-{key}"
      data-min={Math.min(...bounds)} data-max={Math.max(...bounds)}>
      {#each days as day (day.date)}
        <p class="day" role="listitem" data-testid="forecast-day-{day.date}">
          <span>{day.name} <span class="muted">{day.monthDay}</span></span>
          <span class="sky">{#if day.icon}<Icon name={day.icon} />{/if}{day.condition}</span>
          <span class="rain">{#if day.precipitation}<span class="sr">Precipitation </span>{day.precipitation}{/if}</span>
          <span class="muted"><span class="sr">Low </span>{day.low ?? '–'}</span>
          <span class="range" data-from={day.range?.[0]} data-to={day.range?.[1]} data-at={day.at}></span>
          <span><span class="sr">High </span>{day.high ?? '–'}</span>
        </p>
      {/each}
    </div>
  {:else}
    <p class="card muted">No daily forecast is reported.</p>
  {/each}
  {#each entries as entry (entry.key)}{#if entry.kind === 'weather'}<History {entry} hours={24} />{/if}{/each}
</div>

<style>
  /* Now, the hours ahead, then the days. */
  .weather {
    display: grid;
    flex: 1;
    grid-auto-rows: max-content;
    gap: var(--gap);
    align-content: start;
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
    font-size: clamp(16px, 2.2vh, 24px);
  }
  .now { display: flex; align-items: center; gap: 1em; }
  .now > :global(svg) { width: 5em; height: 5em; stroke-width: 1.3; }
  .said > span { display: block; }
  .temp { font-size: 4em; line-height: 1; }
  [data-tone='na'] .temp { font-size: 1.4em; }
  .hot { font-weight: 500; }
  .by { align-self: end; margin-left: auto; font-size: 0.75em; }
  /* Twelve hours and half of the next one, so it is plain that there are more. */
  .hours { display: flex; margin: 0; padding-inline: 0; overflow-x: auto; touch-action: pan-x pan-y; }
  .hours p { display: grid; flex: 0 0 8%; gap: 0.2em; align-content: start; justify-items: center; }
  .hours .rain { color: var(--primary); }
  .hours :global(svg) { width: 1.8em; height: 1.8em; }
  .day { display: grid; grid-column: 1 / -1; grid-template-columns: subgrid; align-items: center; min-height: max(2.15em, 7.6vh - 20px); }
  .day + .day { border-top: 1px solid var(--line); }
  .weather .forecast { column-gap: 1em; font-size: 1em; }
</style>
