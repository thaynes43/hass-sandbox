<script lang="ts">
  import { countdownSheets } from '../core/countdown-view.ts'
  import { attributeRows, type Entry } from '../core/view-model.ts'

  interface Props {
    entries: readonly Entry[]
    now: number
  }

  // Read-only and a pure function of its props: the remaining time is the
  // publisher's text, so the page moves only when the live view or clock does.
  const { entries, now }: Props = $props()
  const sheets = $derived(countdownSheets(entries, now))
</script>

<div class="page scroll" data-testid="countdown-detail">
  {#each sheets as { entry, reading, rows, active, count, missed } (entry.key)}
    {#if rows.length === 0}
      <article class="card fact" data-testid="detail-{entry.key}" data-tone={reading.tone}>
        <h2>{entry.label}</h2>
        <p class={reading.note ? 'full' : 'big'}>{reading.value}</p>
        {#if reading.title !== entry.label}
          <p>{reading.title}</p>
        {/if}
        {#if reading.detail}
          <p class="muted">{reading.detail}</p>
        {/if}
        <dl class="facts">
          {#each attributeRows(entry, now) as [name, value] (name)}
            <dt class="muted">{name}</dt>
            <dd>{value}</dd>
          {/each}
        </dl>
      </article>
    {:else}
      <article class="sheet" class:split={active !== null} data-testid="detail-{entry.key}">
        {#if active}
          <div class="card hero feature" data-testid="countdown-active">
            <span class="tag">On Home now</span>
            <p class="name clamp2 l3">{active.title}</p>
            <p class="count clamp2" class:warn={active.now}>{active.text}</p>
            {#if active.when}
              <p class="title">{active.when}</p>
            {/if}
          </div>
        {/if}
        <div class="list">
          <div class="line all">
            <h2 class="grow ell">{entry.label}</h2>
            <span class="muted">{count}</span>
          </div>
          {#each rows as row (row.index)}
            <div class="card row" class:tint={row.active} data-testid="countdown-row">
              <div class="grow">
                <p class="title">{row.title}</p>
                {#if row.when}
                  <p class:muted={!row.active}>{row.when}</p>
                {/if}
              </div>
              {#if row.active}
                <span class="tag">On Home</span>
              {/if}
              <span class="left" class:warn={row.now}>{row.text}</span>
            </div>
          {/each}
          {#if missed}
            <p class="muted all">{missed}</p>
          {/if}
        </div>
      </article>
    {/if}
  {:else}
    <p class="card muted">This is no longer reported.</p>
  {/each}
</div>

<style>
  /* Takes the place of the detail sheets: one scrolling column under the Back header. */
  .page {
    display: flex;
    flex: 1;
    flex-direction: column;
    gap: var(--gap);
    min-height: 0;
  }

  .page > * {
    flex: none;
  }

  .page > .card {
    max-width: 920px;
  }

  .sheet {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: var(--gap);
    align-items: start;
  }

  .split {
    grid-template-columns: minmax(0, 5fr) minmax(0, 7fr);
  }

  /* The countdown on the Home card stays in view while the others scroll past it. */
  .feature {
    position: sticky;
    top: 0;
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    gap: 20px;
    overflow-wrap: anywhere;
  }

  .name {
    font: var(--headline);
    letter-spacing: -1.5px;
  }

  .count {
    font: 600 96px/104px var(--font);
    letter-spacing: -3px;
    border-radius: var(--card);
  }

  .count.warn {
    padding: 0 28px;
  }

  .list {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px var(--gap);
  }

  .split > .list {
    grid-template-columns: minmax(0, 1fr);
  }

  .all {
    grid-column: 1 / -1;
  }

  .row {
    display: flex;
    align-items: center;
    gap: 16px;
    min-height: 96px;
    padding: 16px 24px;
    overflow-wrap: anywhere;
  }

  .left {
    flex: none;
    max-width: 50%;
    border-radius: var(--control);
    font: var(--value);
    text-align: right;
  }

  .left.warn {
    padding: 4px 16px;
  }
</style>
