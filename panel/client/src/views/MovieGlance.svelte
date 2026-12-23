<script lang="ts">
  import type { movieGlance, MovieRow } from '../core/movie-view.ts'
  import { keyStep } from '../core/notice-view.ts'
  import { detail } from '../shell/runtime.ts'
  import Photo from './Photo.svelte'

  let { movies, room, count, press, release, cancel, turn, select, 'data-testid': hook }: {
    movies: NonNullable<ReturnType<typeof movieGlance>>
    room: number
    count: number
    press: (event: globalThis.TouchEvent) => void
    release: (event: globalThis.TouchEvent) => void
    cancel: () => void
    turn: (step: number, event: { cancelable: boolean; preventDefault(): void }) => void
    select: (label: string) => void
    'data-testid': string
  } = $props()

  function show(movie?: MovieRow) {
    detail.set({ title: 'Movies', group: 'movies', movie })
  }
</script>

<div class="card group cinema" data-testid="group-movies" data-slot="home.movies" data-count={count}
  role="presentation" tabindex="-1" onkeydown={event => turn(keyStep(event), event)}
  ontouchstart={press} ontouchend={release} ontouchcancel={cancel}>
  <div class="reel" class:compact={room <= 2} data-testid={hook}>
    {#if room > 2}
      <div class="browsing">
        <button type="button" class="browse" aria-label="All movies and shows" onclick={() => show()}>
          <span class="ell">{movies.label}{movies.pages > 1 ? ` · ${movies.page + 1}/${movies.pages}` : ''}</span><span>All</span>
        </button>
        {#if movies.pages > 1}
          <button type="button" class="page" aria-label="Previous titles" disabled={!movies.page} onclick={event => turn(-1, event)}>‹</button>
          <button type="button" class="page" aria-label="Next titles" disabled={movies.page === movies.pages - 1} onclick={event => turn(1, event)}>›</button>
        {/if}
      </div>
    {/if}
    <div class="titles">
      {#each movies.rows as row, at (at)}
        <button type="button" class="reading" onclick={() => show(row)}>
          {#if room > 2}
            <span class="cover" aria-hidden="true" data-letter={row.title.slice(0, 1)}>
              {#if row.art}<Photo art revision={row.art} />{/if}
            </span>
          {/if}
          <span class="caption">{row.title}</span>
        </button>
      {/each}
    </div>
    {#if room > 2}
      <div class="tabs">
        {#each movies.shelves as shelf (shelf.id)}
          <button type="button" aria-label={shelf.label} aria-pressed={shelf.label === movies.label}
            onclick={() => select(shelf.label)}>{shelf.tab}</button>
        {/each}
      </div>
    {/if}
  </div>
</div>

<style>
  .group.cinema { padding: 0 .5em .4em; }
  .reel {
    display: grid;
    height: 100%;
    min-height: 0;
    grid-template-rows: clamp(34px, 3.9vh, 44px) minmax(0, 1fr) clamp(42px, 4.4vh, 48px);
    grid-template-columns: minmax(0, 1fr);
  }
  .browsing { display: flex; gap: 4px; min-width: 0; min-height: 0; }
  .browse { display: flex; flex: 1; gap: 4px; justify-content: space-between; align-items: center; min-width: 0; min-height: 0; font-weight: 600; }
  .cinema .browse .ell { min-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .browse :last-child { flex: none; color: var(--primary); }
  .page { display: grid; place-items: center; flex: none; width: 44px; min-width: 44px; min-height: 0; padding: 0; text-align: center; font-size: 1.5em; }
  .page:disabled { opacity: .3; }
  .titles, .tabs { display: grid; grid-auto-flow: column; grid-template-rows: minmax(0, 1fr); grid-auto-columns: minmax(0, 1fr); gap: 5px; }
  .tabs { gap: 0; background: var(--high); border-radius: 10px; }
  .tabs button { text-align: center; font-size: max(12px, .88em); min-height: 0; min-width: 0; border-radius: inherit; }
  .tabs [aria-pressed='true'] { color: var(--on-selected); background: var(--selected); font-weight: 650; }
  .cinema .titles .reading {
    min-width: 0;
    min-height: 0;
    display: grid;
    grid-template: minmax(0, 1fr) 2.6em / minmax(0, 1fr);
    gap: 0;
    text-align: center;
    font-size: max(12px, .91em);
    line-height: 1.15;
  }
  .cover {
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr);
    place-items: center;
    height: 100%;
    background: var(--high);
    border-radius: 8px;
    color: var(--primary);
    font-size: 2em;
    overflow: hidden;
  }
  .cover:empty::before { content: attr(data-letter); }
  .cover :global(img) { width: 100%; height: 100%; object-fit: contain; }
  .caption { line-height: 1.15; display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; overflow-wrap: anywhere; }
  .compact { grid-template-rows: minmax(0, 1fr); }
  .cinema .compact .reading { grid-template-rows: 1fr; }
  .compact .caption { -webkit-line-clamp: 1; line-clamp: 1; }
  /* Music has a much shorter place than other three-title cards. */
  :global([data-place='1']) .reel { grid-template-rows: 1fr 1fr 1fr; }
  :global([data-place='1']) .cover { display: none; }
  :global([data-place='1']) .cinema .titles .reading { grid-template-rows: 1fr; }
  :global([data-place='1']) .caption { -webkit-line-clamp: 1; line-clamp: 1; }
</style>
