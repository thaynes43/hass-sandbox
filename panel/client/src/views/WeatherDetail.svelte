<script lang="ts">
  import FactCard from './FactCard.svelte'
  import Icon from '../shell/Icon.svelte'
  import { type Entry } from '../core/view-model.ts'
  import { forecastSections, weatherIcon, weatherReading } from '../core/weather-view.ts'

  // Rendered inside the detail sheet, under its Back heading, in place of the sheets.
  let { entries, now }: { entries: readonly Entry[]; now: number } = $props()

  const forecasts = $derived(forecastSections(entries, now))
</script>

<div class="weather" data-testid="weather-detail">
  <div class="side">
    {#each entries as entry (entry.key)}
      {@const reading = weatherReading(entry, now)}
      {@const icon = entry.kind === 'weather' && weatherIcon(entry.state)}
      <div class="current">
        {#if icon}<Icon name={icon} />{/if}
        <FactCard {entry} {now} {reading} said={reading.condition} />
      </div>
    {:else}
      <p class="card muted">This is no longer reported.</p>
    {/each}
  </div>
  <div class="side">
    {#each forecasts as forecast (forecast.key)}
      <section class="card outlook" data-testid="weather-forecast-{forecast.key}" aria-label="Daily forecast for {forecast.label}">
        <div class="line">
          <h2 class="grow ell">Daily forecast{forecasts.length > 1 ? ` · ${forecast.label}` : ''}</h2>
          {#if forecast.unit}
            <span class="muted">Temperatures in {forecast.unit}</span>
          {/if}
        </div>
        <div role="table" aria-label="Daily forecast for {forecast.label}">
          <div class="frow heads muted" role="row">
            <span role="columnheader">Day</span>
            <span role="columnheader">Conditions</span>
            <span class="num" role="columnheader">Precipitation</span>
            <span class="num" role="columnheader">High</span>
            <span class="num" role="columnheader">Low</span>
          </div>
          {#each forecast.days as day (day.date)}
            <div class="frow" role="row" data-testid="forecast-day-{day.date}">
              <span class="when" role="rowheader">{day.name} <span class="dated muted">{day.monthDay}</span></span>
              {#if day.condition}
                <span class="sky said" role="cell">
                  {#if day.icon}<Icon name={day.icon} />{/if}
                  {day.condition}
                </span>
              {:else}
                <span class="said muted" role="cell">Not reported</span>
              {/if}
              <span class="num said" role="cell">
                {#if day.precipitation}{day.precipitation}{:else}<span class="muted">Not reported</span>{/if}
              </span>
              <span class="num temp" role="cell">
                {#if day.high}{day.high}{:else}<span class="muted">Not reported</span>{/if}
              </span>
              <span class="num temp low" role="cell">
                {#if day.low}{day.low}{:else}<span class="muted">Not reported</span>{/if}
              </span>
            </div>
          {/each}
        </div>
      </section>
    {:else}
      <p class="card muted">No daily forecast is reported.</p>
    {/each}
  </div>
</div>

<style>
  /* Current readings on the left, the days of the forecast on the right. */
  .weather {
    display: grid;
    flex: 1;
    grid-template-columns: minmax(0, 5fr) minmax(0, 8fr);
    gap: var(--gap);
    align-content: start;
    align-items: start;
    min-height: 0;
    overflow-y: auto;
    touch-action: pan-y;
  }

  .side {
    display: flex;
    flex-direction: column;
    gap: var(--gap);
    min-width: 0;
  }

  .current {
    display: flex;
    background: var(--surface);
    border-radius: var(--card);
  }

  .current > :global(svg) { margin: 20px 0 0 20px; color: var(--primary); }
  .current > :global(.fact) { flex: 1; min-width: 0; }
  .sky { display: flex; align-items: center; gap: 8px; }

  .outlook {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .frow {
    display: grid;
    grid-template-columns: minmax(0, 5fr) minmax(0, 6fr) minmax(0, 4fr) minmax(0, 3fr) minmax(0, 3fr);
    gap: 16px;
    align-items: center;
    min-height: 64px;
    overflow-wrap: anywhere;
  }

  .frow + .frow {
    border-top: 1px solid var(--line);
  }

  .heads {
    min-height: 40px;
    font: var(--label);
  }

  .when {
    font: var(--title);
    letter-spacing: -0.5px;
  }

  .dated,
  .said {
    font: var(--body);
    letter-spacing: 0;
  }

  .num {
    text-align: right;
  }

  .temp {
    font: var(--value);
    font-size: clamp(18px, 1.65vw, 32px);
    white-space: nowrap;
    letter-spacing: -1px;
  }

  .low {
    color: var(--muted);
  }

  /* A missing value is said in words at reading size, not as a large blank. */
  .num > .muted {
    font: var(--body);
    letter-spacing: 0;
    white-space: normal;
  }
</style>
