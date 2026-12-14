<script lang="ts">
  import { movieMeta, movieShelves, type MovieEntry } from '../core/movie-view.ts'
  import { attributeRows, describe } from '../core/view-model.ts'

  // Read-only: the entries are the live ones the detail sheet already holds.
  let { entries, now }: { entries: readonly MovieEntry[]; now: number } = $props()
</script>

<div class="movies" data-testid="movie-detail">
  {#each movieShelves(entries) as shelf (shelf.id)}
    <section class="card scroll" data-testid="movie-shelf-{shelf.id}" aria-label={shelf.label}>
      <h2>{shelf.label}</h2>
      {#each shelf.rows ?? [] as row, index (index)}
        <p class="film">
          <span data-testid="movie-row">{row.title}</span>
          <span class="muted">{movieMeta(row)}</span>
        </p>
      {:else}
        <p class="film muted">{shelf.rows ? 'Nothing listed' : 'Not reported'}</p>
      {/each}
    </section>
  {/each}
  <div class="stack scroll">
    {#each entries as entry (entry.key)}
      {@const reading = describe(entry, now)}
      <article class="card fact" data-testid="detail-{entry.key}" data-tone={reading.tone}>
        <h2>{entry.label}</h2>
        <p class="title">{reading.value}</p>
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
      <p class="card muted">This is no longer reported.</p>
    {/each}
  </div>
</div>

<style>
  /* Four shelves and the sensors' own readings share one fixed row. Each column scrolls by itself. */
  .movies {
    display: grid;
    flex: 1;
    grid-template: minmax(0, 1fr) / repeat(4, minmax(0, 1fr)) minmax(0, 400px);
    gap: var(--gap);
    min-height: 0;
  }

  /* A long title wraps instead of being cut: the shelf scrolls when it runs out of room. */
  .film {
    margin-top: 10px;
    padding-top: 10px;
    border-top: 1px solid var(--line);
    font: var(--label);
    overflow-wrap: anywhere;
  }

  .film > span {
    display: block;
  }

  .film > .muted {
    font: var(--detail);
  }

  /* A reading keeps its own height, so a long one scrolls the column instead of being squeezed. */
  .stack > * {
    flex: none;
  }
</style>
