<script lang="ts">
  import { untrack } from 'svelte'
  import { titlesShown, type movieGlance, type MovieRow, type Shelf } from '../core/movie-view.ts'
  import { arrowStep } from '../core/notice-view.ts'
  import { artOf, posters } from '../core/posters.ts'
  import Icon from '../shell/Icon.svelte'
  import { detail, foreground, homeActs, session, themeOpen } from '../shell/runtime.ts'
  import Poster from './Poster.svelte'

  let { movies, room, count, hold, 'data-testid': hook }: {
    movies: NonNullable<ReturnType<typeof movieGlance>>
    room: number
    count: number
    /** Keeps this shelf for a while. The shelves take turns again after it. */
    hold: (label: string) => void
    'data-testid': string
  } = $props()

  const live = session.state
  const { held } = posters
  const show = $derived(titlesShown(room))
  const first = (shelf: Shelf) => room > 2 ? artOf(shelf.rows ?? [], 0, show) : []

  // The clock names the next shelf. The one on screen stays until the next one's posters are here,
  // so a turn never shows an empty row. A shelf the reader chose shows at once. One known to have no
  // poster counts as here, and no answer is waited for longer than three seconds.
  let on = ''
  const due = $derived(movies.shelf.id)
  let late = $state.raw('')
  const shelf = $derived.by(() => {
    const next = movies.shelf
    const stay = movies.held || late === due || first(next).every(art => $held.has(art)) ? undefined : movies.shelves.find(({ id }) => id === on)
    on = (stay ?? next).id
    return stay ?? next
  })
  const rows = $derived(shelf.rows ?? [])

  // The row scrolls natively, so the posters follow the finger. `at` is the first title in view.
  let row = $state.raw<globalThis.HTMLDivElement>()
  let at = $state.raw(0)
  let aim = 0
  // Compared by value: the shelf itself is a new object at every tick of the clock.
  const id = $derived(shelf.id)
  $effect.pre(() => {
    void id
    at = aim = 0
  })
  $effect(() => {
    late = ''
    if (id === due) return
    const timer = setTimeout(() => late = due, 3000)
    return () => clearTimeout(timer)
  })
  // A liked title moves to the front. The browser stays with the poster it was on, which would leave
  // the new first one out of sight, so a row at its start, and not on its way from it, is put back there.
  const lead = $derived(rows[0]?.title)
  $effect(() => {
    void lead
    if (!aim && !untrack(() => at)) row?.scrollTo(0, 0)
  })
  function go(step: number, key?: globalThis.HTMLElement) {
    key?.focus({ preventScroll: true }) // Safari gives none to a button that is tapped
    hold(shelf.label)
    aim = Math.max(0, Math.min(rows.length - show, aim + step * show))
    // It comes to rest on the tile nearest to this.
    if (row) row.scrollTo({ left: aim / rows.length * row.scrollWidth, behavior: 'smooth' })
  }

  // This page and the next one first, then the first page of every other shelf, ready for its turn. Behind a room nothing:
  // the gateway has these pictures only for an open Home, and what it refuses would hold up the room's own for ten seconds.
  const me = {}
  $effect(() => posters.want(me, $foreground && !$themeOpen && $live.phase === 'live' && $live.viewId === 'home' && $live.requestedViewId === 'home' && $live.available && !$live.stale && room > 2
    ? [...artOf(rows, at, show * 2), ...movies.shelves.flatMap(first)] : []))
  $effect(() => () => posters.want(me, []))
  $effect(() => { if ($live.denied) posters.clear() })

  function open(movie?: MovieRow) {
    detail.set({ title: 'Media & Movies', group: 'movies', movie })
  }

  // The question names one title and takes the row's place. It closes when that title or its shelf goes.
  // A display without grants only looks.
  const may = $derived(room > 2 && $homeActs)
  const name = (movie: MovieRow) => shelf.id + movie.year + '/' + movie.title
  let asked = $state.raw('')
  const asking = $derived(rows.find(row => name(row) === asked))
  let Dismiss = $state.raw<typeof import('./MovieDismiss.svelte').default>()
  $effect(() => { if (!movies.held) asked = '' })
  function ask(movie: MovieRow) {
    hold(shelf.label)
    asked = name(movie)
    void import('./MovieDismiss.svelte').then(module => Dismiss = module.default, () => asked = '')
  }
</script>

<div class="card group cinema" data-testid="group-movies" data-slot="home.movies" data-count={count}
  role="presentation" tabindex="-1" onpointerdown={() => hold(shelf.label)}
  onclick={event => { if (!(event.target as globalThis.Element).closest('button, .ask')) open() }}
  onkeydown={event => {
    const step = arrowStep(event)
    if (!step) return
    event.preventDefault()
    go(step)
  }}>
  <div class="reel" class:compact={room < 3} data-testid={hook}>
    {#if room > 2}
      <div class="browsing">
        <button type="button" class="browse head" aria-label="All movies and shows" onclick={() => open()}>
          <span class="badge tint"><Icon name="movies" /></span><span class="title">Media &amp; Movies</span>
        </button>
        {#if rows.length > show}
          <button type="button" class="page" aria-label="Previous titles" aria-disabled={!at} onclick={event => go(-1, event.currentTarget)}><Icon name="back" /></button>
          <button type="button" class="page" aria-label="Next titles" aria-disabled={at + show >= rows.length} onclick={event => go(1, event.currentTarget)}><Icon name="next" /></button>
        {/if}
      </div>
    {/if}
    {#key shelf.id}
      <div class="titles" class:three={show === 3} class:one={show === 1} bind:this={row}
        onscroll={() => { if (row) at = Math.round(row.scrollLeft / row.scrollWidth * rows.length) }}
        onscrollend={() => aim = at}>
        {#each rows as movie (movie.year + '/' + movie.title)}
          <div class="tile">
            <button type="button" class="reading" onclick={() => open(movie)}>
              {#if room > 2}<Poster revision={movie.art} />{/if}
              <span class="caption"><span>{movie.title}</span>{#if movie.details?.subtitle}<span>{movie.details.subtitle.replace('Added ', '')}</span>{/if}</span>
              {#if movie.details?.liked}<span class="heart" role="img" aria-label="Liked"><Icon name="heart" /></span>{/if}
            </button>
            {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && may}
              <button type="button" class="hide" aria-label="Dismiss {movie.title}" data-testid="movie-tile-dismiss" onclick={() => ask(movie)}><Icon name="close" /></button>
            {/if}
          </div>
        {/each}
      </div>
    {/key}
    {#if import.meta.env.VITE_PANEL_CONTROLS === '1' && may && Dismiss && asking}<Dismiss movie={asking} close={() => asked = ''} />{/if}
    {#if room > 2}
      <div class="tabs">
        {#each movies.shelves as each (each.id)}
          <button type="button" aria-label={each.label} aria-pressed={each.id === shelf.id}
            onclick={() => hold(each.label)}><Icon name={each.icon} />{each.tab}</button>
        {/each}
      </div>
    {/if}
  </div>
</div>

<style>
  .group.cinema { padding-block: 0 clamp(4px, 2vh - 10px, 12px); }
  .reel {
    display: grid;
    height: 100%;
    min-height: 0;
    grid-template: calc(var(--pad) + var(--badge) + 8px) minmax(0, 1fr) clamp(39px, 4.35vh, 48px) / minmax(0, 1fr);
  }
  .reel button { min-width: 0; min-height: 0; }
  .browsing, .tabs, .tabs button, .titles { display: flex; }
  /* The row reaches the top of the card for the touch, with its heading at the usual inset. */
  .browsing > button { padding: var(--pad) 0 8px; }
  .browse { flex: 1; gap: 8px; }
  .tabs button {
    flex: 1;
    align-items: center;
    gap: .35em;
    font-weight: 650;
    text-transform: uppercase;
  }
  .page { display: grid; place-items: center end; flex: none; width: 48px; }
  .page :global(svg) {
    width: clamp(23px, 2.7vh, 30px);
    height: auto;
    padding: 2px;
    border: 1px solid color-mix(in srgb, currentColor 15%, transparent);
    background: color-mix(in srgb, currentColor 8%, transparent);
    border-radius: 50%;
  }
  /* At the end of the row the arrow just used stays, pale, until the finger goes elsewhere: gone at once, its next tap would open the card. */
  .page[aria-disabled='true'] { opacity: .4; }
  .page[aria-disabled='true']:not(:focus) { visibility: hidden; }

  .titles, .reel > :global(.ask) { grid-area: 2 / 1; }
  .titles {
    --show: 4;
    --gap: 8px;
    --caption: clamp(16px, 3.3vh, 36px);
    /* As large as the row allows either way, and always a whole 2:3 poster. */
    --print: min((100cqw - (var(--show) - 1) * var(--gap)) / var(--show), (100cqh - var(--caption)) / 1.5);
    container-type: size;
    gap: var(--gap);
    /* A tile is as tall as its poster and words, so the cross sits on the poster in a tall place too. */
    align-items: center;
    justify-content: safe center;
    overflow: auto hidden;
    overscroll-behavior-x: contain;
    scroll-snap-type: x mandatory;
    scrollbar-width: none;
    touch-action: pan-x;
  }
  .titles.three { --show: 3; }
  .titles.one { --show: 1; }
  .tile {
    position: relative;
    min-width: 0;
    flex: 0 0 calc((100% - (var(--show) - 1) * var(--gap)) / var(--show));
    scroll-snap-align: start;
  }
  .cinema .tile .reading { position: relative; display: block; width: 100%; font-size: max(12px, .71em); }
  .reading > :global(.print) { width: var(--print); margin: auto; }
  /* Two whole lines: a title and its date or age, or a title alone on both. The sheet has the full text. */
  .caption { display: block; height: var(--caption); padding: 4px 2px 0; line-height: 1.2; overflow: hidden; text-align: center; }
  .caption span { display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .caption span:first-child { font-weight: 600; }
  .caption span + span { font-size: 12px; color: var(--muted); }
  .caption span + span::first-letter { text-transform: uppercase; }
  @media (min-width: 1551px) {
    .caption span:only-child { display: -webkit-box; -webkit-line-clamp: 2; line-clamp: 2; -webkit-box-orient: vertical; white-space: normal; }
  }
  .heart { position: absolute; top: 5px; left: calc((100% - var(--print)) / 2 + 5px); color: #ff4d4f; }
  .heart :global(svg) { display: block; width: 20px; height: 20px; fill: currentColor; stroke: #0008; stroke-width: 1; }
  /* The cross is small, its touch area is not. */
  .hide {
    position: absolute;
    top: 0;
    right: calc((100% - var(--print)) / 2);
    display: grid;
    place-items: start end;
    width: min(48px, var(--print) * .55);
    height: 48px;
    padding: 4px;
  }
  .hide :global(svg) { width: 24px; height: 24px; padding: 6px; border-radius: 50%; background: #000a; color: #fffd; stroke-width: 3; }
  .hide:active :global(svg) { background: var(--critical); }

  .compact { grid-template: minmax(0, 1fr) / minmax(0, 1fr); }
  /* The question stands in for the row, which nobody can reach meanwhile. */
  .titles:has(~ :global(.ask)) { visibility: hidden; }
  .compact .titles { grid-row: 1; --print: 100%; }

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
    /* Room for one line. */
    .caption span + span { display: none; }
    .hide { padding: 3px; }
    .hide :global(svg) { width: 20px; height: 20px; padding: 5px; }
  }

  /* Music's place fits the controls but no art. */
  :global([data-place='1']) .reel { grid-template-rows: repeat(3, minmax(0, 1fr)); }
  :global([data-place='1']) .tabs { margin: 0; }
  :global([data-place='1']) .titles { --print: 100%; }
  :global([data-place='1']) .tile :global(:is(.print, .heart, .hide)) { display: none; }
</style>
