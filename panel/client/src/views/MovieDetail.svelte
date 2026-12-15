<script lang="ts">
  import { movieMeta, movieShelves, type MovieEntry } from '../core/movie-view.ts'
  import FactCard from './FactCard.svelte'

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
      <FactCard {entry} {now} look="title" />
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
  .stack > :global(*) {
    flex: none;
  }
</style>
