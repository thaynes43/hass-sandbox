<script lang="ts">
  import type { movieGlance, MovieRow } from '../core/movie-view.ts'
  import { keyStep } from '../core/notice-view.ts'
  import Icon from '../shell/Icon.svelte'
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
        <button type="button" class="browse" aria-label="All movies and shows" onclick={() => show()}>Media &amp; Movies</button>
        {#if movies.pages > 1}
          <button type="button" class="page" aria-label="Previous titles" disabled={!movies.page} onclick={event => turn(-1, event)}><Icon name="back" /></button>
          <button type="button" class="page" aria-label="Next titles" disabled={movies.page === movies.pages - 1} onclick={event => turn(1, event)}><Icon name="next" /></button>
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
          <span class="caption"><span>{row.title}</span><small>{row.details?.subtitle}</small></span>
        </button>
      {/each}
    </div>
    {#if room > 2}
      <div class="tabs">
        {#each movies.shelves as shelf (shelf.id)}
          <button type="button" aria-label={shelf.label} aria-pressed={shelf.label === movies.label}
            onclick={() => select(shelf.label)}><Icon name={shelf.icon} />{shelf.tab}</button>
        {/each}
      </div>
    {/if}
  </div>
</div>

<style>
  .group.cinema { padding: 0 .85em clamp(4px, 2vh - 10px, 12px); }
  .reel {
    display: grid;
    height: 100%;
    min-height: 0;
    grid-template: clamp(30px, 5vh - 5px, 50px) minmax(0, 1fr) clamp(39px, 4.35vh, 48px) / minmax(0, 1fr);
  }
  .reel button { min-width: 0; min-height: 0; }
  .browsing, .browse, .tabs, .tabs button, .titles { display: flex; }
  .browse, .tabs button {
    flex: 1;
    align-items: center;
    gap: .35em;
    font-weight: 650;
    text-transform: uppercase;
  }
  .browse { font-size: max(11px, .75em); color: var(--muted); letter-spacing: .12em; }
  .page { display: grid; place-items: center; flex: none; width: 44px; }
  .page :global(svg) {
    width: clamp(23px, 2.7vh, 30px);
    height: auto;
    padding: 2px;
    border: 1px solid color-mix(in srgb, currentColor 15%, transparent);
    background: color-mix(in srgb, currentColor 8%, transparent);
    border-radius: 50%;
  }
  .page:disabled { visibility: hidden; }

  /* A short shelf keeps the same portrait proportions as a full one. */
  .titles { container-type: size; gap: .4em; align-items: center; justify-content: center; }
  .cinema .titles .reading {
    --caption: clamp(31px, 3.15vh, 38px);
    flex: 1;
    height: 100%;
    max-height: calc(50cqw + var(--caption));
    max-width: max(25%, (100cqh - var(--caption)) * .7);
    display: grid;
    grid-template: minmax(0, 1fr) var(--caption) / minmax(0, 1fr);
    gap: 0;
    overflow: hidden;
    color: white;
    background: #0a0a0ecc;
    border-radius: 8px;
    font-size: max(12px, .71em);
    font-weight: 600;
  }
  .cover {
    display: grid;
    grid-template: minmax(0, 1fr) / minmax(0, 1fr);
    place-items: center;
    height: 100%;
    background: var(--high);
    color: var(--primary);
    font-size: 2em;
  }
  .cover:empty::before { content: attr(data-letter); }
  .cover :global(img) { width: 100%; height: 100%; object-fit: cover; border-radius: 0; }
  .caption { line-height: 1.1; padding-inline: .38em; }
  .caption > * { display: block; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
  .caption small { font: 400 .86em/1.1 var(--font); color: #ccd2df; }
  @container (height >= 150px) {
    .titles:has(small:not(:empty)) small { min-height: 1.1em; }
    .titles:not(:has(small:not(:empty))) .caption span {
      display: -webkit-box;
      -webkit-line-clamp: 2;
      line-clamp: 2;
      -webkit-box-orient: vertical;
      white-space: normal;
      overflow-wrap: anywhere;
    }
  }
  @container (height < 150px) {
    .cinema .titles .reading { --caption: 20px; }
    .caption small { display: none; }
  }

  .tabs {
    gap: .25em;
    margin-top: clamp(2px, 2vh - 12px, 10px);
    border-top: 1px solid color-mix(in srgb, currentColor 10%, transparent);
  }
  .tabs button {
    justify-content: center;
    border-bottom: 2px solid transparent;
    font-size: max(11px, .7em);
    letter-spacing: .04em;
    color: var(--muted);
  }
  .tabs :global(svg) { width: 1.4em; height: auto; }
  .tabs [aria-pressed='true'] { color: var(--ink); border-color: var(--primary); }
  /* The same local Plex mark is used by the catalog. */
  :global(path[data-icon='plex']) { stroke: none; fill: currentColor; }
  @media (max-width: 1550px) {
    .tabs button { flex-direction: column; gap: 1px; }
  }

  /* The smallest places show a single title. Music fits the controls but no art. */
  .compact { grid-template-rows: minmax(0, 1fr); }
  :global([data-place='1']) .reel { grid-template-rows: repeat(3, minmax(0, 1fr)); }
  :global([data-place='1']) .tabs { margin: 0; }
  :global([data-place='1']) .cover { display: none; }
  .cinema .compact .reading, :global([data-place='1']) .cinema .titles .reading {
    grid-template-rows: 1fr;
    max-width: none;
    background: none;
    color: inherit;
  }
</style>
