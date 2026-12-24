<script lang="ts">
  import { onMount, tick, untrack } from 'svelte'
  import { cardRequest, link } from '../core/card-actions.ts'
  import { sheetKeys, within } from '../core/first-read.ts'
  import { ago, daysLeft, failure, listMark, movieRequests, showDay, titleOf, type MovieExtra, type MovieLists, type MovieTitle, type Write } from '../core/movie-actions.ts'
  import { chosenTitle, isPicked, movieMeta, pickOf, type MoviePick } from '../core/movie-title.ts'
  import { movieShelves, type MovieEntry, type MovieRow } from '../core/movie-view.ts'
  import { posters } from '../core/posters.ts'
  import FactCard from './FactCard.svelte'
  import FirstRead from './FirstRead.svelte'
  import Poster from './Poster.svelte'
  import Icon from '../shell/Icon.svelte'

  let { entries, now, initial }: { entries: readonly MovieEntry[]; now: number; initial?: MoviePick } = $props()
  const lists: Record<string, globalThis.HTMLDivElement> = {}
  // Which shelves have been moved from their start, or to their end. An arrow that leads nowhere is not shown,
  // but the one just used stays, pale, until the finger goes elsewhere: gone at once, its next tap would choose a film.
  let moved = $state.raw<Record<string, number>>({})
  function along(id: string, list: globalThis.HTMLElement) {
    const next = list.scrollLeft < 4 ? -1 : list.scrollLeft + list.clientWidth > list.scrollWidth - 4 ? 1 : 0
    if (next !== (moved[id] ?? -1)) moved = { ...moved, [id]: next }
  }
  const shelves = $derived(movieShelves(entries))
  const illustrated = $derived(shelves.some(shelf => shelf.rows?.some(row => row.art)))
  // Only which title is open is kept. Its facts are read from the live rows, so a
  // refresh updates them, and a title that leaves the list is no longer shown.
  let pick = $state.raw<MoviePick | null>(untrack(() => initial ?? null))
  const chosen = $derived(pick && chosenTitle(entries, pick))
  let sheet: globalThis.HTMLDivElement

  // A display without keys only looks. Everything below stays empty for it, as it
  // does when the first read fails, and the sheet is then the plain list it always was.
  const interactive = import.meta.env.VITE_PANEL_CONTROLS === '1'
  const keys = interactive ? sheetKeys(link) : undefined
  const requests = $derived(interactive && $keys
    ? movieRequests(cardRequest, $keys.epoch, () => new Promise(resolve => setTimeout(resolve, 1500))) : null)
  // What the gateway told this display, and what was asked, ends with the session: the next one may only look.
  // The open title and the place in the lists stay.
  const anew = <T,>(value: T) => (void requests, value)
  let held = $derived(anew<MovieLists | null>(null))
  let extra = $derived(anew<MovieExtra | null>(null))
  let loading = $derived(anew(false))
  let missing = $derived(anew(''))
  let pending = $derived(anew<Write | null>(null))
  let asking = $derived(anew(false))
  let note = $state.raw('')
  let showHidden = $state.raw('')
  let expanded = $state.raw<string[]>([])
  const mine = $derived(interactive ? titleOf(held, chosen?.row) : undefined)
  const more = $derived(extra && extra.key === mine?.key ? extra : null)
  const facts = $derived(chosen?.row ? { ...chosen.row.details, ...(interactive && more?.facts) } : null)
  const days = $derived(interactive ? daysLeft(more, now) : [])
  const can = (action: string) => !!held?.actions.includes(action)
  /** A clear no: this session gets no keys. */
  let refused = $derived(anew(false))
  /** Until the first answer, what comes with it has its place already. */
  const waiting = $derived(!!requests && !held && !refused)
  /** This display may ask for the details of a title, or it is not known yet whether it may. */
  const hoped = $derived(waiting || !!requests && can('detail'))

  // Home's titles changing is the sign that the keys, likes and hidden titles did too.
  if (interactive) {
    const mark = $derived(listMark(entries.find(entry => entry.movieRows)?.movieRows))
    $effect(() => {
      void mark
      untrack(() => held && void read().catch(() => {}))
    })
    $effect(() => requests?.close)
  }

  onMount(() => {
    if (pick && document.activeElement?.id === 'detail-back') focusBack()
  })

  // Only posters in view are asked for, the chosen title's first. Those Home holds are here already.
  const me = {}
  let inView = $state.raw<readonly string[]>([])
  $effect(() => posters.want(me, [chosen?.row?.art ?? [], inView].flat()))
  $effect(() => {
    void [shelves, held, showHidden]
    const here: { tile: globalThis.Element; art: string }[] = []
    const watch = new globalThis.IntersectionObserver(seen => {
      for (const { target: tile, isIntersecting } of seen) {
        const at = here.findIndex(each => each.tile === tile)
        if (at >= 0) here.splice(at, 1)
        if (isIntersecting) here.push({ tile, art: tile.getAttribute('data-art') ?? '' })
      }
      inView = here.map(({ art }) => art)
    })
    for (const tile of sheet.querySelectorAll('[data-art]')) watch.observe(tile)
    return () => watch.disconnect()
  })
  onMount(() => () => posters.want(me, []))

  function focusBack() {
    sheet.querySelector<globalThis.HTMLButtonElement>('.back')?.focus({ preventScroll: true })
  }

  // Until the lists are here the sheet only shows titles, and FirstRead asks for them.
  async function read() {
    try {
      held = await within($keys, requests!.read()) ?? held
    } catch (error) {
      held = null
      missing = failure(error, 'detail')
      throw error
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
    const own = requests
    if (!own || extra?.key === key) return
    const still = () => own === requests && wanted === key
    loading = true
    missing = ''
    try {
      const found = await own.detail(key, still)
      if (found && still()) {
        extra = found
        expanded = found.showtimes.days.slice(0, 1).map(day => day.date)
      }
    } catch (error) {
      if (still()) missing = failure(error, 'detail')
    }
    if (still() || !wanted) loading = false
  }

  async function confirm() {
    asking = true
    await tick()
    sheet.querySelector<globalThis.HTMLButtonElement>('[data-testid="movie-keep"]')?.focus({ preventScroll: true })
  }

  async function write(op: Write, key?: string, on?: boolean) {
    const own = requests
    if (!own || pending || !can(op)) return
    const was = pick
    pending = op
    asking = false
    note = ''
    try {
      const next = await own.write({ op, ...(key && { key }), ...(on !== undefined && { on }) })
      // It still waited its turn when the connection went, so it was never sent.
      if (!next) throw new Error('unconfirmed')
      if (own === requests) held = next
      if (op === 'dismiss') {
        note = 'Dismissed. Hidden titles can bring it back.'
        if (was && pick === was) void close()
      } else if (op === 'restore') note = 'Restored.'
      else if (op === 'refresh') note = 'Refresh requested. New titles appear here as they arrive.'
    } catch (error) {
      note = failure(error, op)
      // Whatever became of it, show what the publisher has now. A new session has read that already.
      if (own === requests) await read().catch(() => {})
    }
    if (own === requests) pending = null
  }

  async function open(row: MovieRow, dismissing = false) {
    pick = pickOf(row)
    asking = dismissing
    note = ''
    await tick()
    sheet.scrollTop = 0
    if (interactive && dismissing) await confirm()
    else focusBack()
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

<!-- The same commands are available beneath a poster and in its detail.
     Asking from a shelf opens that film, keeping the confirmation away from the first tap. -->
{#snippet actions(item: MovieTitle, row?: MovieRow)}
  {#if can('like')}
    <button type="button" data-testid={row ? 'movie-shelf-like' : 'movie-like'} aria-label={row && 'Like ' + item.title}
      aria-pressed={item.liked} disabled={!!pending} onclick={() => write('like', item.key, !item.liked)}>
      <span class="love"><Icon name="heart" /></span>
      {#if !row}{item.liked ? 'Liked' : 'Like'}{/if}
    </button>
  {/if}
  {#if can('dismiss')}
    <button type="button" data-testid={row ? 'movie-shelf-dismiss' : 'movie-dismiss'} aria-label={row && 'Dismiss ' + item.title}
      disabled={!!pending} onclick={() => row ? open(row, true) : confirm()}>
      <span class="dismiss"><Icon name="close" /></span>
      {#if !row}Dismiss{/if}
    </button>
  {/if}
{/snippet}

<div class="movies" class:illustrated data-testid="movie-detail" role="presentation" {onkeydown}>
  <div class="body" bind:this={sheet}>
    {#if chosen}
      <section class="chosen" aria-label="Title details" data-testid="movie-title">
        <div class="row">
          <button type="button" class="back" data-testid="movie-back" onclick={close}><Icon name="back" />Back to titles</button>
          <p class="muted">{chosen.shelf}</p>
        </div>
        {#if chosen.row && facts}
          <div class="about">
            {#if chosen.row.art}
              <div class="print"><Poster revision={chosen.row.art} /></div>
            {/if}
            <div class="words">
              <h2>{chosen.row.title}</h2>
              {#if facts.ratings}
                <p class="ratings">
                  {#each facts.ratings as [label, value, logo] (label)}
                    <span><img src="./assets/rating/{logo}" alt={label} />{value}</span>
                  {/each}
                </p>
              {/if}
              {#each facts.lines ?? [] as line, index (index)}
                <p class="muted">{line}</p>
              {/each}
              <!-- `interactive` stands alone, here and below: only then does the viewer's build leave out what it guards. -->
              {#if interactive}
                {#if waiting}<div class="actions none"></div>
                {:else if mine && (can('like') || can('dismiss'))}
                  <div class="actions">
                    {#if asking && can('dismiss')}
                      <span>Dismiss this title?</span>
                      <!-- Keep comes first so a double tap cannot confirm Dismiss. -->
                      <button type="button" data-testid="movie-keep" onclick={() => asking = false}>Keep</button>
                      <button type="button" class="fail" aria-label="Dismiss {mine.title}" data-testid="movie-dismiss-yes" disabled={!!pending} onclick={() => write('dismiss', mine.key)}>Dismiss</button>
                    {:else}
                      {@render actions(mine)}
                    {/if}
                  </div>
                {/if}
              {/if}
            </div>
          </div>
          {#if facts.tagline}<p class="muted tagline">“{facts.tagline}”</p>{/if}
          {#if interactive && facts.summary}<p class="summary" data-testid="movie-summary">{facts.summary}</p>{/if}
          {#if !more}
            <!-- Both lines have their place before it is known whether they are needed, and none on a display without them. -->
            {#if interactive && (hoped || loading || missing)}
              <p class="muted" class:wait={!missing} class:none={!missing && held && !loading} role="status">{missing || 'Loading details…'}</p>
            {/if}
            {#if facts.showing && (hoped || loading || !requests || missing || held && !mine)}
              <p class:none={loading || hoped && !missing && (!held || mine)}>A local theater lists showtimes. The times are not available on this display.</p>
            {/if}
          {/if}
          {#if interactive && more && (days.length || more.showtimes.note)}
            <div class="shows" data-testid="movie-showtimes">
              <h2>Showtimes</h2>
              {#if more.showtimes.note}<p class="muted">{more.showtimes.note}</p>{/if}
              {#each days as day (day.date)}
                {@const openDay = expanded.includes(day.date)}
                <button type="button" class="dayhead" aria-expanded={openDay}
                  onclick={() => expanded = openDay ? expanded.filter(d => d !== day.date) : [...expanded, day.date]}>
                  <span aria-hidden="true">{openDay ? '▾' : '▸'}</span>
                  {showDay(day.date, now)}
                  <span class="muted ell">{day.theaters.map(t => t.name + ' (' + t.times.length + ')').join(' · ')}</span>
                </button>
                {#if openDay}
                  {#each day.theaters as theater (theater.name)}
                    <p>{theater.name}</p>
                    <p class="ratings">{#each theater.times as time (time)}<span>{time}</span>{/each}</p>
                  {/each}
                {/if}
              {/each}
            </div>
          {/if}
        {:else}
          <p class="muted" role="status">
            {chosen.reported ? 'This is no longer reported.' : 'This list is not reported right now.'}
          </p>
        {/if}
      </section>
    {/if}

    <div class="catalog">
      {#each shelves as shelf (shelf.id)}
        <section aria-label={shelf.label}>
          <h2><Icon name={shelf.icon} />{shelf.id.startsWith('plex') ? 'Plex ' + shelf.tab : shelf.label}</h2>
          <div class="railwrap">
            {#if illustrated && (shelf.rows?.length ?? 0) > 2}
              {#each [-1, 1] as direction (direction)}
                <button type="button" class="arrow" aria-label={(direction < 0 ? 'Previous ' : 'Next ') + shelf.label} aria-disabled={direction === (moved[shelf.id] ?? -1)}
                  onclick={event => {
                    event.currentTarget.focus({ preventScroll: true }) // Safari gives none to a button that is tapped
                    lists[shelf.id].scrollBy({ left: direction * lists[shelf.id].clientWidth })
                  }}>
                  <Icon name={direction < 0 ? 'back' : 'next'} />
                </button>
              {/each}
            {/if}
            <div class="films" bind:this={lists[shelf.id]} onscroll={event => along(shelf.id, event.currentTarget)} data-testid="movie-shelf-{shelf.id}">
              {#each shelf.rows ?? [] as row, index (index)}
                {@const item = interactive ? titleOf(held, row) : undefined}
                <div class="tile" class:selected={isPicked(row, chosen)} data-art={row.art}>
                  <button type="button" class="film" aria-pressed={isPicked(row, chosen)} onclick={() => open(row)}>
                    {#if illustrated}<Poster revision={row.art} />{/if}
                    <span class="caption">
                      <span data-testid="movie-row" class:clamp2={illustrated}>{row.title}</span>
                      <span class="muted" class:ell={illustrated}>{row.art && row.details?.subtitle?.replace('· Added', '·') || movieMeta(row)}</span>
                    </span>
                    {#if interactive && item?.liked}<span class="liked" role="img" aria-label="Liked"><Icon name="heart" /></span>{/if}
                  </button>
                  {#if interactive && waiting}<div class="quick none"></div>
                  {:else if interactive && item}
                    <div class="quick">{@render actions(item, row)}</div>
                  {/if}
                </div>
              {:else}
                <p class="muted">{shelf.rows ? 'Nothing listed' : 'Not reported'}</p>
              {/each}
            </div>
          </div>
          {#if interactive}
            {@const hidden = held?.hidden.filter(title => title.category === shelf.id)}
            {#if hidden?.length}
              <button type="button" class="hidden" data-testid="movie-hidden" aria-expanded={showHidden === shelf.id}
                onclick={() => showHidden = showHidden === shelf.id ? '' : shelf.id}>Hidden titles {hidden.length}</button>
              {#if showHidden === shelf.id}
                <div class="films">
                  {#each hidden as title, index (index)}
                    <div class="tile" data-art={title.art}>
                      <div class="film away">
                        {#if illustrated}<Poster revision={title.art ?? ''} />{/if}
                        <span class="caption">
                          <span class:clamp2={illustrated}>{title.title}</span>
                          <span class="muted">{title.note}</span>
                        </span>
                      </div>
                      {#if can('restore')}
                        <div class="quick">
                          <button type="button" aria-label="Restore {title.title}" disabled={!!pending} onclick={() => write('restore', title.key)}><Icon name="undo" />Restore</button>
                        </div>
                      {/if}
                    </div>
                  {/each}
                </div>
              {/if}
            {/if}
          {/if}
        </section>
      {/each}
    </div>
    <div class="stack">
      {#each entries as entry (entry.key)}
        <FactCard {entry} {now} look="title" />
      {:else}
        <p class="muted">This is no longer reported.</p>
      {/each}
    </div>
  </div>

  <!-- A write result stays visible even when the lists cannot be read after it. -->
  {#if interactive && !held}<FirstRead what="movie buttons" {read} keys={$keys} refused={() => refused = true} />{/if}
  {#if interactive && (waiting || held || note)}
    <!-- Its place is kept until the answer comes. -->
    <div class="row footer" class:none={!held && !note} data-testid="movie-tools">
      <span class="grow muted" role="status">{pending ? 'Sending…' : note || ago(held?.updated, now)}</span>
      {#if can('refresh')}<button type="button" data-testid="movie-refresh" disabled={!!pending} onclick={() => write('refresh')}>↻ Refresh</button>{/if}
    </div>
  {/if}
</div>

<style>
  .movies {
    --tap: 44px;
    display: flex;
    flex-direction: column;
    flex: 1;
    min-height: 0;
    font: 400 clamp(13px, 1.4vh, 16px)/1.35 var(--font);
    overflow-wrap: anywhere;
  }
  .body, .films {
    overflow: auto;
    scrollbar-width: thin;
    scrollbar-color: color-mix(in srgb, var(--ink) 25%, transparent) transparent;
  }
  .body { flex: 1; padding: 4px; }
  button, h2, .actions, .ratings, .about, .quick { display: flex; align-items: center; gap: 6px; }
  button { font-weight: 600; }
  .movies :global(svg) { width: 1.4em; height: 1.4em; }
  h2 {
    font: 700 1em/1.3 var(--font);
    margin-bottom: 8px;
  }

  /* With no artwork, retain the four independently scrollable text lists. */
  .catalog {
    --gap: 10px;
    font: 400 clamp(12px, 1.2vh, 14px)/1.25 var(--font);
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: var(--gap);
  }
  .catalog h2 { font-size: clamp(14px, 1.5vh, 17px); }
  section { margin-bottom: 12px; }
  .railwrap { position: relative; }
  .films { max-height: 68vh; }
  .film {
    position: relative;
    display: block;
    width: 100%;
    padding: 6px;
  }
  .film > span { display: block; }
  .away :global(img) { opacity: .5; }
  .film .muted { display: block; font-size: .92em; font-weight: 400; }
  .dismiss { display: flex; border: 1px solid; border-radius: 50%; font-size: 11px; }
  .film .liked { position: absolute; left: 5px; top: 5px; color: #ff4d4f; }
  .film .liked :global(svg) { display: block; width: 22px; height: 22px; fill: currentColor; stroke: #0008; stroke-width: 1; }
  .film :global(.print) { border-radius: 0; }
  .movies:not(.illustrated) .liked { left: auto; right: 6px; color: var(--cue-media); }
  .movies:not(.illustrated) .film { padding-right: 26px; }
  .selected { outline: 2px solid var(--primary); outline-offset: -2px; }
  .quick { gap: 0; }
  .quick button { flex: 1; justify-content: center; border-top: 1px solid var(--line); }
  .love { display: flex; }
  [aria-pressed='true'] > .love { color: var(--cue-media); }
  [aria-pressed='true'] > .love :global(svg) { fill: currentColor; }

  /* Keep whole 2:3 prints between the arrows. A swipe and a page step
     land on the same snap points even when the scrollbar takes space. */
  .illustrated .catalog { display: block; }
  .illustrated .films {
    --columns: 14;
    display: grid;
    gap: var(--gap);
    grid-auto-flow: column;
    grid-auto-columns: calc((100% + var(--gap)) / var(--columns) - var(--gap));
    scroll-snap-type: x mandatory;
    overscroll-behavior-x: contain;
    max-height: none;
    padding-bottom: 5px;
  }
  .illustrated .tile {
    scroll-snap-align: start;
    overflow: hidden;
    border: 1px solid var(--line);
    border-radius: var(--inner);
    background: var(--surface);
  }
  .illustrated .film { padding: 0; }
  /* Two lines per poster. A longer title takes the subtitle's line. */
  .illustrated .caption {
    height: 2.5em;
    margin: 5px 6px;
    overflow: hidden;
  }
  .illustrated .caption .clamp2 { -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden; }
  .illustrated .caption .muted { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .illustrated .films > p { grid-column: span var(--columns); }
  .arrow {
    position: absolute;
    z-index: 1;
    top: calc(42% - 22px);
    left: -4px;
    border: 1px solid #fff3;
    border-radius: 50%;
    background: #1c1d21db;
    color: white;
    justify-content: center;
  }
  .arrow + .arrow { left: auto; right: -4px; }
  .arrow[aria-disabled='true'] { opacity: .4; }
  .arrow[aria-disabled='true']:not(:focus) { visibility: hidden; }
  @media (min-width: 1501px) {
    .railwrap:not(:has(.tile:nth-child(15))) .arrow { display: none; }
  }
  @media (min-width: 1101px) {
    .railwrap:not(:has(.tile:nth-child(11))) .arrow { display: none; }
  }
  @media (min-width: 901px) {
    .railwrap:not(:has(.tile:nth-child(8))) .arrow { display: none; }
  }
  @media (max-width: 1500px) {
    .illustrated .films { --columns: 10; }
  }
  @media (max-width: 1100px) {
    .illustrated .films { --columns: 7; }
  }
  @media (max-width: 900px) {
    .illustrated .films { --columns: 5; }
    .catalog { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (max-width: 680px) {
    .illustrated .films { --columns: 3; }
    .catalog { display: block; }
  }
  @media (max-width: 430px) {
    .illustrated .films { --columns: 2; }
  }

  .chosen {
    border: 1px solid var(--line);
    border-radius: 10px;
    background: var(--surface);
    padding: 0 14px 12px;
  }
  .back, .footer button, .away + .quick button { color: var(--primary); }
  .about { align-items: flex-start; gap: 14px; margin-bottom: 10px; }
  .print { flex: none; width: clamp(90px, 12vh, 130px); }
  .words { display: grid; gap: 6px; min-width: 0; }
  .words h2 {
    font-size: 1.3em;
    margin: 0;
  }
  .actions, .ratings { flex-wrap: wrap; }
  .actions button { padding: 0 12px; border: 1px solid var(--line); border-radius: 12px; }
  .ratings img { height: 20px; vertical-align: middle; margin-right: 6px; }
  .ratings span { border-radius: 6px; padding: 3px 8px; background: var(--high); font-weight: 600; }
  .tagline { font-style: italic; }
  .shows, .summary, .footer { border-top: 1px solid var(--line); margin-top: 8px; }
  .shows, .summary { line-height: 1.55; padding-top: 10px; }
  .footer { min-height: calc(var(--tap) + 1px); }
  .none { visibility: hidden; }
  .none:empty { min-height: var(--tap); }
  .shows .ratings { color: var(--primary); margin: 4px 0 8px; }
  .dayhead { width: 100%; white-space: nowrap; border-bottom: 1px solid var(--line); }
  .dayhead .muted { font-weight: 400; }
</style>
