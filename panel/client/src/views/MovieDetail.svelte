<script lang="ts">
  import { tick } from 'svelte'
  import { chosenTitle, isPicked, pickOf, titleFacts, type MoviePick } from '../core/movie-title.ts'
  import { movieMeta, movieShelves, type MovieEntry, type MovieRow } from '../core/movie-view.ts'
  import FactCard from './FactCard.svelte'
  import Poster from './Poster.svelte'
  import Icon from '../shell/Icon.svelte'

  let { entries, now }: { entries: readonly MovieEntry[]; now: number } = $props()
  const lists: Record<string, globalThis.HTMLDivElement> = {}
  const shelves = $derived(movieShelves(entries))
  const illustrated = $derived(shelves.some(shelf => shelf.rows?.some(row => row.art)))
  // Only which title is open is kept. Its facts are read from the live rows, so a
  // refresh updates them, and a title that leaves the list is no longer shown.
  let pick = $state.raw<MoviePick | null>(null)
  const chosen = $derived(pick && chosenTitle(entries, pick))
  const facts = $derived(chosen?.row ? titleFacts(chosen.row) : null)
  let sheet: globalThis.HTMLDivElement

  async function open(row: MovieRow) {
    pick = pickOf(row)
    await tick()
    sheet.scrollTop = 0
    sheet.querySelector<globalThis.HTMLButtonElement>('.back')?.focus({ preventScroll: true })
  }

  async function close() {
    // Return to the film that was open, wherever a refresh has moved it.
    const film = sheet.querySelector<globalThis.HTMLButtonElement>('.film[aria-pressed="true"]')
    pick = null
    await tick()
    const target = film?.isConnected ? film : document.getElementById('detail-back')
    target?.focus()
  }

  function onkeydown(event: globalThis.KeyboardEvent) {
    // App handles the next Escape, which closes the whole sheet.
    if (event.key !== 'Escape' || event.repeat || event.defaultPrevented || !pick) return
    event.preventDefault()
    void close()
  }
</script>

<div class="movies" class:illustrated class:open={!!chosen} data-testid="movie-detail" role="presentation" {onkeydown} bind:this={sheet}>
  {#if chosen}
    <section class="card chosen" aria-label="Title details" data-testid="movie-title">
      <button type="button" class="chip back" data-testid="movie-back" onclick={close}><Icon name="back" />Back to titles</button>
      {#if chosen.row && facts}
        <div class="about" class:pictured={!!chosen.row.art}>
          {#if chosen.row.art}<Poster revision={chosen.row.art} />{/if}
          <div class="words">
            <h2>{chosen.row.title}</h2>
            <p class="muted">{chosen.shelf}</p>
            {#if facts.ratings.length}
              <p class="ratings">
                {#each facts.ratings as rating (rating.label)}
                  <span>{rating.label} {rating.value}</span>
                {/each}
              </p>
            {/if}
            {#each facts.lines as line, index (index)}
              <p>{line}</p>
            {/each}
            {#if facts.tagline}<p class="muted">“{facts.tagline}”</p>{/if}
            {#if facts.showing}<p>A local theater lists showtimes. The times are not available on this display.</p>{/if}
          </div>
        </div>
      {:else}
        <p class="muted" role="status">
          {chosen.reported ? 'This title is no longer listed.' : 'This list is not reported right now.'}
        </p>
      {/if}
    </section>
  {/if}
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
            <button type="button" class="film" aria-pressed={isPicked(row, chosen)} onclick={() => open(row)}>
              {#if row.art}<Poster revision={row.art} />{/if}
              <span data-testid="movie-row">{row.title}</span>
              <span class="muted">{movieMeta(row)}</span>
            </button>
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
  .films, .illustrated, .open { overflow: auto; }
  .film {
    font: var(--label);
    padding-bottom: 12px;
    overflow-wrap: anywhere;
  }
  button.film { display: block; width: 100%; }
  .film[aria-pressed='true'] {
    background: var(--selected);
    color: var(--on-selected);
    border-radius: 10px;
  }
  .film[aria-pressed='true'] > .muted { color: inherit; }
  .film > span { display: block; }
  .film > .muted { font: var(--detail); }
  .stack > :global(*) { flex: none; }

  .shelfhead { display: flex; gap: var(--gap); align-items: center; }
  h2 { flex: 1; }
  h2 span { margin-left: 8px; font: var(--detail); padding: 2px 9px; border-radius: 18px; background: var(--high); }
  .shelfhead button { display: grid; place-items: center; width: 50px; height: 50px; background: var(--high); border-radius: 50%; }

  .chosen { margin-bottom: var(--gap); }
  .back { align-self: flex-start; background: var(--high); }
  .about { display: grid; gap: 20px; }
  .pictured { grid-template-columns: minmax(110px, 20%) minmax(0, 1fr); }
  .words { display: flex; flex-direction: column; gap: 10px; overflow-wrap: anywhere; }
  .words h2 { flex: none; }
  .ratings { display: flex; flex-wrap: wrap; gap: 8px; }
  .ratings span { padding: 4px 12px; border-radius: 18px; background: var(--high); }

  .illustrated, .open { display: block; }
  .illustrated .catalog { display: grid; grid-template: none / minmax(0, 1fr); }
  .illustrated .stack, .open .stack { margin-top: var(--gap); }
  .illustrated .films {
    display: grid;
    grid-auto-flow: column;
    gap: var(--gap);
    grid-auto-columns: calc((100% - 4 * var(--gap)) / 5);
    scroll-snap-type: x mandatory;
    overscroll-behavior-x: contain;
  }
  .illustrated .film { scroll-snap-align: start; align-self: start; }
  @media (max-height: 800px) {
    .illustrated .catalog section { padding: 8px 14px; gap: 6px; }
    .illustrated .film { font-size: 17px; line-height: 1.1; }
  }
</style>
