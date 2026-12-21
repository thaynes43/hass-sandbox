<script lang="ts">
  import { movieMeta, movieShelves, type MovieEntry } from '../core/movie-view.ts'
  import FactCard from './FactCard.svelte'
  import Poster from './Poster.svelte'
  import Icon from '../shell/Icon.svelte'

  let { entries, now }: { entries: readonly MovieEntry[]; now: number } = $props()
  const lists: Record<string, globalThis.HTMLDivElement> = {}
  const shelves = $derived(movieShelves(entries))
  const illustrated = $derived(shelves.some(shelf => shelf.rows?.some(row => row.art)))
</script>

<div class="movies" class:illustrated data-testid="movie-detail">
  <div class="catalog">
    {#each shelves as shelf (shelf.id)}
      <section class="card" aria-label={shelf.label}>
        <div class="shelfhead">
          <h2>{shelf.label}{#if shelf.rows?.length} <span class="muted">{shelf.rows.length}</span>{/if}</h2>
          {#if illustrated && (shelf.rows?.length ?? 0) > 5}
            {#each [-1, 1] as direction (direction)}
              <button type="button" aria-label={(direction < 0 ? 'Previous ' : 'Next ') + shelf.label}
                onclick={() => lists[shelf.id].scrollBy({ left: direction * lists[shelf.id].clientWidth })}>
                <Icon name={direction < 0 ? 'back' : 'next'} />
              </button>
            {/each}
          {/if}
        </div>
        <div class="films" bind:this={lists[shelf.id]} data-testid="movie-shelf-{shelf.id}">
          {#each shelf.rows ?? [] as row, index (index)}
            <p class="film">
              {#if row.art}<Poster revision={row.art} />{/if}
              <span data-testid="movie-row">{row.title}</span>
              <span class="muted">{movieMeta(row)}</span>
            </p>
          {:else}
            <p class="film muted">{shelf.rows ? 'Nothing listed' : 'Not reported'}</p>
          {/each}
        </div>
      </section>
    {/each}
  </div>
  <div class="stack scroll">
    {#each entries as entry (entry.key)}
      <FactCard {entry} {now} look="title" />
    {:else}
      <p class="card muted">This is no longer reported.</p>
    {/each}
  </div>
</div>

<style>
  .movies, .catalog {
    display: grid;
    flex: 1;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr) 24%;
    gap: var(--gap);
    min-height: 0;
  }
  .catalog { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  section { display: flex; flex-direction: column; gap: 12px; }
  .films, .illustrated { overflow: auto; }
  .film {
    font: var(--label);
    padding-bottom: 12px;
    overflow-wrap: anywhere;
  }
  .film > span { display: block; }
  .film > .muted { font: var(--detail); }
  .stack > :global(*) { flex: none; }

  .shelfhead { display: flex; gap: var(--gap); align-items: center; }
  h2 { flex: 1; }
  h2 span { margin-left: 8px; font: var(--detail); padding: 2px 9px; border-radius: 18px; background: var(--high); }
  button { display: grid; place-items: center; width: 50px; height: 50px; background: var(--high); border-radius: 50%; }
  .illustrated { display: block; }
  .illustrated .catalog { display: grid; grid-template: none / minmax(0, 1fr); }
  .illustrated .stack { margin-top: var(--gap); }
  .illustrated .films {
    display: grid;
    grid-auto-flow: column;
    gap: var(--gap);
    grid-auto-columns: calc((100% - 4 * var(--gap)) / 5);
    scroll-snap-type: x mandatory;
    overscroll-behavior-x: contain;
  }
  .illustrated .film { scroll-snap-align: start; }
  @media (max-height: 800px) {
    .illustrated section { padding: 8px 14px; gap: 6px; }
    .illustrated .film { font-size: 17px; line-height: 1.1; }
  }
</style>
