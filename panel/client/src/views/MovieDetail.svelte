<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import { cardEpoch, cardRequest } from '../core/card-actions.ts'
  import { ago, daysLeft, failure, listMark, movieRequests, showDay, titleOf, withExtra, type MovieExtra, type MovieLists, type Write } from '../core/movie-actions.ts'
  import { chosenTitle, isPicked, pickOf, titleFacts, type MoviePick } from '../core/movie-title.ts'
  import { movieMeta, movieShelves, type MovieEntry, type MovieRow } from '../core/movie-view.ts'
  import { moviePosters as queue } from '../core/movie-posters.ts'
  import FactCard from './FactCard.svelte'
  import Poster from './Poster.svelte'
  import Icon from '../shell/Icon.svelte'

  let { entries, now, initial }: { entries: readonly MovieEntry[]; now: number; initial?: MoviePick } = $props()
  const lists: Record<string, globalThis.HTMLDivElement> = {}
  const shelves = $derived(movieShelves(entries))
  const illustrated = $derived(shelves.some(shelf => shelf.rows?.some(row => row.art)))
  // Only which title is open is kept. Its facts are read from the live rows, so a
  // refresh updates them, and a title that leaves the list is no longer shown.
  let pick = $state.raw<MoviePick | null>(untrack(() => initial ?? null))
  const chosen = $derived(pick && chosenTitle(entries, pick))
  let sheet: globalThis.HTMLDivElement

  // A display without an epoch only looks. Everything below stays empty for it, as it
  // does when the first read fails, and the sheet is then the plain list it always was.
  const interactive = import.meta.env.VITE_PANEL_CONTROLS === '1'
  const epoch = interactive ? cardEpoch() : undefined
  const requests = !interactive || epoch === undefined ? null
    : movieRequests(cardRequest, epoch, () => new Promise(resolve => setTimeout(resolve, 1500)))
  let held = $state.raw<MovieLists | null>(null)
  let extra = $state.raw<MovieExtra | null>(null)
  let loading = $state.raw(false)
  let missing = $state.raw('')
  let pending = $state.raw<Write | null>(null)
  let note = $state.raw('')
  let asking = $state.raw(false)
  let showHidden = $state.raw(false)
  let day = $state.raw('')
  const mine = $derived(interactive ? titleOf(held, chosen?.row) : undefined)
  const more = $derived(extra && extra.key === mine?.key ? extra : null)
  const facts = $derived(chosen?.row ? titleFacts(interactive ? withExtra(chosen.row, more) : chosen.row) : null)
  const days = $derived(interactive ? daysLeft(more, now) : [])
  const can = (action: string) => !!held?.actions.includes(action)

  // Home's titles changing is the sign that the keys, likes and hidden titles did too.
  if (interactive) {
    const mark = $derived(listMark(entries.find(entry => entry.movieRows)?.movieRows))
    $effect(() => {
      void mark
      untrack(() => void read())
    })
    onMount(() => () => requests?.close())
  }

  onMount(() => {
    if (pick && document.activeElement?.id === 'detail-back') focusBack()
  })

  function focusBack() {
    sheet.querySelector<globalThis.HTMLButtonElement>('.back')?.focus({ preventScroll: true })
  }

  async function read() {
    if (!requests) return
    try {
      const next = await requests.read()
      if (next) held = next
    } catch {
      held = null
    }
  }

  // The chosen title's own request, sent once its key is known.
  const wanted = $derived(can('detail') ? mine?.key : undefined)
  if (interactive) {
    $effect(() => {
      const key = wanted
      if (key) untrack(() => void look(key))
    })
  }

  async function look(key: string) {
    if (!requests || extra?.key === key) return
    loading = true
    missing = ''
    try {
      const found = await requests.detail(key, () => wanted === key)
      if (found && wanted === key) {
        extra = found
        day = found.showtimes.days[0]?.date ?? ''
      }
    } catch (error) {
      if (wanted === key) missing = failure(error, 'detail')
    }
    if (wanted === key || !wanted) loading = false
  }

  async function ask() {
    asking = true
    await tick()
    sheet.querySelector<globalThis.HTMLButtonElement>('[data-testid="movie-keep"]')?.focus({ preventScroll: true })
  }

  async function write(op: Write, key?: string, on?: boolean) {
    if (!requests || pending || !can(op)) return
    const was = pick
    pending = op
    asking = false
    note = ''
    try {
      const next = await requests.write({ op, ...(key && { key }), ...(on !== undefined && { on }) })
      if (next) held = next
      if (op === 'dismiss') {
        note = 'Dismissed. Hidden titles can bring it back.'
        if (was && pick === was) void close()
      } else if (op === 'restore') note = 'Restored.'
      else if (op === 'refresh') note = 'Refresh requested. New titles appear here as they arrive.'
    } catch (error) {
      note = failure(error, op)
      // Whatever became of it, show what the publisher has now.
      await read()
    }
    pending = null
  }

  async function open(row: MovieRow) {
    pick = pickOf(row)
    asking = false
    note = ''
    await tick()
    sheet.scrollTop = 0
    focusBack()
  }

  async function close() {
    // Return to the film that was open, wherever a refresh has moved it.
    const film = sheet.querySelector<globalThis.HTMLButtonElement>('.film[aria-pressed="true"]')
    pick = null
    asking = false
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

<div class="movies" class:illustrated class:open={!!chosen || !!held || !!note} data-testid="movie-detail" role="presentation" {onkeydown} bind:this={sheet}>
  <!-- What became of a write stays on screen, even when the lists cannot be read after it. -->
  {#if interactive && (held || note)}
    <div class="tools" data-testid="movie-tools">
      {#if can('refresh')}<button type="button" class="chip" data-testid="movie-refresh" disabled={!!pending} onclick={() => write('refresh')}>Refresh</button>{/if}
      {#if held?.hidden.length}
        <button type="button" class="chip" data-testid="movie-hidden" aria-expanded={showHidden} onclick={() => showHidden = !showHidden}>Hidden titles {held.hidden.length}</button>
      {/if}
      <span class="muted" role="status">{pending ? 'Sending…' : note || ago(held?.updated, now)}</span>
    </div>
    {#if showHidden && held?.hidden.length}
      <section class="card hidden" aria-label="Hidden titles">
        {#each held.hidden as title, index (index)}
          <div class="gone">
            <span>{title.title}{#if title.year}<span class="muted"> · {title.year}</span>{/if}</span>
            {#if can('restore')}
              <button type="button" class="chip" aria-label="Restore {title.title}" disabled={!!pending} onclick={() => write('restore', title.key)}><Icon name="undo" />Restore</button>
            {/if}
          </div>
        {/each}
      </section>
    {/if}
  {/if}
  {#if chosen}
    <section class="card chosen" aria-label="Title details" data-testid="movie-title">
      <button type="button" class="chip back" data-testid="movie-back" onclick={close}><Icon name="back" />Back to titles</button>
      {#if chosen.row && facts}
        <div class="about" class:pictured={!!chosen.row.art}>
          {#if chosen.row.art}<Poster {queue} revision={chosen.row.art} title={chosen.row.title} />{/if}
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
            {#if interactive && more?.facts.summary}<p data-testid="movie-summary">{more.facts.summary}</p>{/if}
            {#if interactive && wanted && loading && !more}<p class="muted" role="status">Loading details…</p>
            {:else if interactive && missing && !more}<p class="muted" role="status">{missing}</p>{/if}
            {#if facts.showing && !more && !(wanted && loading)}<p>A local theater lists showtimes. The times are not available on this display.</p>{/if}
            {#if interactive && mine && (can('like') || can('dismiss'))}
              <div class="tools">
                {#if asking && can('dismiss')}
                  <span>Dismiss this title?</span>
                  <!-- Keep comes first: a double tap on Dismiss must not land on the second one. -->
                  <button type="button" class="chip" data-testid="movie-keep" onclick={() => asking = false}>Keep</button>
                  <button type="button" class="chip fail" data-testid="movie-dismiss-yes" disabled={!!pending} onclick={() => write('dismiss', mine.key)}>Dismiss</button>
                {:else}
                  {#if can('like')}
                    <button type="button" class="chip" data-testid="movie-like" aria-pressed={mine.liked} disabled={!!pending} onclick={() => write('like', mine.key, !mine.liked)}>{#if mine.liked}<Icon name="check" />Liked{:else}Like{/if}</button>
                  {/if}
                  {#if can('dismiss')}
                    <button type="button" class="chip" data-testid="movie-dismiss" disabled={!!pending} onclick={ask}>Dismiss</button>
                  {/if}
                {/if}
              </div>
            {/if}
          </div>
        </div>
        {#if interactive && more && (days.length || more.showtimes.note)}
          <div class="shows" data-testid="movie-showtimes">
            <h2>Showtimes</h2>
            {#if more.showtimes.note}<p class="muted">{more.showtimes.note}</p>{/if}
            {#each days as each (each.date)}
              <button type="button" class="chip dayhead" aria-expanded={day === each.date} onclick={() => day = day === each.date ? '' : each.date}>
                {showDay(each.date, now)}
              </button>
              {#if day === each.date}
                {#each each.theaters as theater (theater.name)}
                  <p>{theater.name}</p>
                  <p class="ratings">{#each theater.times as time (time)}<span>{time}</span>{/each}</p>
                {/each}
              {/if}
            {/each}
          </div>
        {/if}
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
          {#if illustrated && (shelf.rows?.length ?? 0) > 7}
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
              {#if illustrated}<Poster {queue} revision={row.art} title={row.title} />{/if}
              <span data-testid="movie-row">{row.title}</span>
              {#if interactive && titleOf(held, row)?.liked}
                <span class="liked" role="img" aria-label="Liked">♥</span>
              {/if}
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
    position: relative;
    font: 500 clamp(15px, 1.7vh, 19px)/1.18 var(--font);
    padding: 6px;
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
  .film > .muted { font-size: .89em; font-weight: 400; margin-top: 3px; }
  .film > .liked { position: absolute; top: 6px; right: 6px; color: var(--on-selected); background: var(--selected); padding: 4px 7px; border-radius: var(--pill); }
  .movies:not(.illustrated) .film { padding-right: 32px; }
  .movies:not(.illustrated) .catalog section { min-height: 0; }
  .movies:not(.illustrated).open .films { max-height: 52vh; }
  .stack > :global(*) { flex: none; }

  .shelfhead { display: flex; gap: var(--gap); align-items: center; }
  h2 { flex: 1; }
  h2 span { margin-left: 8px; font: var(--detail); padding: 2px 9px; border-radius: 18px; background: var(--high); }
  .shelfhead button { display: grid; place-items: center; width: 50px; height: 50px; background: var(--high); border-radius: 50%; }

  .chosen, .hidden { margin-bottom: var(--gap); }
  .tools { display: flex; flex-wrap: wrap; align-items: center; gap: 10px; }
  .movies > .tools { margin-bottom: var(--gap); font: 400 16px/1.3 var(--font); }
  .movies .chip { min-height: 48px; padding-inline: 16px; font: 500 16px/1.2 var(--font); }
  .movies .shelfhead h2 { font-size: clamp(18px, 2.1vh, 23px); }
  .words p, .shows { font: 400 clamp(16px, 1.7vh, 18px)/1.35 var(--font); }
  .words .ratings { font-size: 15px; }
  .card .chip:not(.fail) { background: var(--high); }
  .card .chip[aria-pressed='true'], .card .chip[aria-expanded='true'] { background: var(--selected); color: var(--on-selected); }
  .chip:disabled { opacity: 0.6; }
  .gone { display: flex; align-items: center; gap: var(--gap); }
  .gone > span { flex: 1; font: var(--label); overflow-wrap: anywhere; }
  .shows { display: flex; flex-direction: column; gap: 10px; }
  .dayhead { justify-content: flex-start; }
  .back { align-self: flex-start; background: var(--high); }
  .about { display: grid; gap: 20px; }
  .pictured { grid-template-columns: clamp(105px, 16vh, 185px) minmax(0, 1fr); --poster-height: clamp(157px, 24vh, 278px); }
  .words { display: flex; flex-direction: column; gap: 10px; overflow-wrap: anywhere; }
  .words h2 { flex: none; }
  .ratings { display: flex; flex-wrap: wrap; gap: 8px; }
  .ratings span { padding: 4px 12px; border-radius: 18px; background: var(--high); }

  .illustrated, .open { display: block; }
  .illustrated .catalog { display: grid; grid-template: none / minmax(0, 1fr); }
  .illustrated .stack, .open .stack { margin-top: var(--gap); }
  .illustrated .catalog section { padding: 7px 12px 10px; gap: 4px; }
  .illustrated .shelfhead button { width: 44px; height: 44px; min-width: 44px; min-height: 44px; }
  .illustrated .films {
    scrollbar-width: thin;
    display: grid;
    grid-auto-flow: column;
    gap: var(--gap);
    grid-auto-columns: calc((100% - 6 * var(--gap)) / 7);
    scroll-snap-type: x mandatory;
    overscroll-behavior-x: contain;
  }
  .illustrated .film { scroll-snap-align: start; text-align: center; border-radius: 10px; }
  .illustrated button.film { display: flex; flex-direction: column; align-items: stretch; }
  .illustrated [data-testid="movie-row"] {
    display: -webkit-box;
    -webkit-line-clamp: 2; line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .illustrated p.film { grid-column: 1 / span 7; min-height: 0; text-align: left; }
  @media (max-height: 800px) {
    .illustrated .catalog section { padding: 4px 8px 8px; gap: 0; }
    /* Two complete shelves fit the 720p display, including title and year. */
    .illustrated .catalog { --poster-height: clamp(100px, 15.2vh, 122px); gap: 6px; }
    .illustrated .film { padding: 2px; font-size: 14px; line-height: 1.12; }
    .illustrated [data-testid="movie-row"] { -webkit-line-clamp: 3; line-clamp: 3; }
    .movies > .tools { margin-bottom: 6px; }
    .movies .chosen { padding: 14px; }
    .words { gap: 6px; }
  }
</style>
