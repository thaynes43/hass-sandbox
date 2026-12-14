<script lang="ts">
  import { isEmptySource, weekAgenda, type AgendaItem } from '../core/agenda.ts'
  import { weekWeather } from '../core/agenda-weather.ts'
  import { attributeRows, describe, type Entry } from '../core/view-model.ts'

  // The Home calendar detail: seven local days from the readings already on Home.
  // The weather readings are optional: a day gets a forecast line only when one of them reported that date.
  let { entries, now, weather = [] }: { entries: readonly Entry[]; now: number; weather?: readonly Entry[] } = $props()

  const plan = $derived(weekAgenda(entries, now))
  const forecast = $derived(weekWeather(weather, now))
  const rest = $derived([...plan.empty, ...plan.others])

  function hook(item: AgendaItem): string {
    return `${item.first ? 'detail' : 'agenda-repeat'}-${item.entry.key}`
  }
</script>

{#snippet event(item: AgendaItem)}
  <div class="agenda-event" data-testid={hook(item)} data-tone={item.tone} data-state={item.state || undefined}>
    <span class="agenda-when">
      {item.when}
      {#if item.state === 'now'}
        <span class="agenda-flag">Now</span>
      {:else if item.state === 'ended'}
        <span class="agenda-flag quiet">Ended</span>
      {/if}
    </span>
    <span class="agenda-title">{item.title}</span>
    {#if item.source || item.span}
      <span class="agenda-sub muted">{[item.source, item.span].filter(Boolean).join(' · ')}</span>
    {/if}
  </div>
{/snippet}

<div class="agenda" data-testid="agenda" data-events={plan.events}>
  <p class="agenda-status" data-testid="agenda-status">
    <span class="agenda-range">{plan.range}</span>
    <span class="muted">{plan.summary}</span>
    {#if plan.caution}
      <span class="agenda-caution" data-testid="agenda-caution">{plan.caution}</span>
    {/if}
  </p>
  <div class="agenda-days">
    {#each plan.days as day (day.day)}
      <section class="card agenda-day" class:today={day.today} data-testid="agenda-day-{day.iso}" data-count={day.items.length}>
        <header class="agenda-dayhead">
          <h2>{day.name}</h2>
          <span class="muted">{day.date}</span>
          {#each forecast.get(day.iso) ?? [] as line (line.key)}
            <span class="agenda-weather muted" data-testid="agenda-weather-{day.iso}-{line.key}">{line.text}</span>
          {/each}
        </header>
        {#each day.items as item (item.entry.key)}
          {@render event(item)}
        {:else}
          <p class="agenda-none muted">Nothing reported</p>
        {/each}
      </section>
    {/each}
    {#if plan.later.length > 0}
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
          {@const reading = describe(entry, now)}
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

<style>
  /* A reported forecast takes its own line under the day and its date. A heading without one is laid out as before. */
  .agenda-dayhead:has(.agenda-weather) {
    flex-wrap: wrap;
    row-gap: 2px;
  }

  .agenda-weather {
    flex-basis: 100%;
  }
</style>
